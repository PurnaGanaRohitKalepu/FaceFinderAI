from collections import deque
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import quote
import uuid

import httpx
import numpy as np
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.google_drive import (
    DriveImage,
    DriveSource,
    FaceEmbedding,
    IndexingStatus,
    SelfieUpload,
    SharedFolderConfig,
)
from app.services.face_pipeline import extract_faces_and_embeddings
from app.services.face_search import group_matches_by_photo
from app.services.google_drive import DRIVE_API_V3_BASE, DRIVE_FILE_FIELDS, DriveAPIError
from app.services.indexer import compute_file_sha256

SHARED_FOLDER_FILE_FIELDS = (
    "nextPageToken, "
    "files(id, name, mimeType, md5Checksum, sha256Checksum, size, modifiedTime, driveId, trashed, thumbnailLink)"
)

_FOLDER_PATTERNS = (
    re.compile(r"/folders/([a-zA-Z0-9_-]+)"),
    re.compile(r"[?&]id=([a-zA-Z0-9_-]+)"),
    re.compile(r"^([a-zA-Z0-9_-]{10,})$"),
)

_SYNC_CHECK_LOCK = threading.Lock()
_LAST_AUTO_SYNC_BY_FOLDER: dict[int, float] = {}


def extract_folder_id(share_url: str) -> str:
    """Extract a Google Drive folder ID from a share URL or raw folder ID."""
    cleaned = share_url.strip()
    for pattern in _FOLDER_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return match.group(1)
    raise ValueError("Invalid Google Drive folder share link.")


def list_shared_folder_images(
    folder_id: str,
    access_token: str | None = None,
) -> list[dict]:
    """Recursively list all non-trashed image files across a shared folder and all subfolders."""
    settings = get_settings()
    if not access_token and not settings.google_api_key:
        raise DriveAPIError(
            "Configure GOOGLE_API_KEY (for public Drive links) or connect Google OAuth."
        )

    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
    files: list[dict] = []
    visited_folders: set[str] = {folder_id}
    pending_folders: deque[str] = deque([folder_id])

    with httpx.Client(timeout=20.0) as client:
        while pending_folders:
            current_folder = pending_folders.popleft()
            page_token: str | None = None

            while True:
                params: dict[str, str | int] = {
                    "q": (
                        f"'{current_folder}' in parents and trashed = false "
                        "and (mimeType contains 'image/' or mimeType = 'application/vnd.google-apps.folder')"
                    ),
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                    "pageSize": 1000,
                    "fields": SHARED_FOLDER_FILE_FIELDS,
                }
                if not access_token:
                    params["key"] = settings.google_api_key
                if page_token:
                    params["pageToken"] = page_token

                resp = client.get(f"{DRIVE_API_V3_BASE}/files", headers=headers, params=params)
                if resp.status_code != 200:
                    raise DriveAPIError(
                        f"Google Drive API error ({resp.status_code}): {resp.text}"
                    )
                data = resp.json()
                for item in data.get("files", []):
                    if item.get("trashed", False):
                        continue
                    mime = item.get("mimeType", "")
                    if mime == "application/vnd.google-apps.folder":
                        sub_id = item.get("id")
                        if sub_id and sub_id not in visited_folders:
                            visited_folders.add(sub_id)
                            pending_folders.append(sub_id)
                    elif mime.startswith("image/"):
                        if item.get("name", "").startswith("._"):
                            continue
                        files.append(item)

                page_token = data.get("nextPageToken")
                if not page_token:
                    break

    return files


def stream_shared_file(
    file_id: str,
    dest_path: Path,
    max_bytes: int,
    access_token: str | None = None,
    thumbnail_link: str | None = None,
) -> int:
    """Stream an image (or high-res 1600px Drive thumbnail) to disk without loading into RAM."""
    settings = get_settings()
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}

    if thumbnail_link:
        high_res_url = re.sub(r"=s\d+$", "=s1600", thumbnail_link)
        try:
            with httpx.Client(timeout=30.0, follow_redirects=True) as client:
                with client.stream("GET", high_res_url, headers=headers) as resp:
                    if resp.status_code == 200:
                        total = 0
                        with dest_path.open("wb") as handle:
                            for chunk in resp.iter_bytes(chunk_size=65_536):
                                if not chunk:
                                    continue
                                total += len(chunk)
                                if total > max_bytes:
                                    raise ValueError("Image exceeds max size limit.")
                                handle.write(chunk)
                        if total > 0:
                            return total
        except Exception:
            pass

    params: dict[str, str] = {"alt": "media", "supportsAllDrives": "true"}
    if not access_token:
        params["key"] = settings.google_api_key

    total = 0
    with httpx.Client(timeout=60.0) as client:
        with client.stream(
            "GET", f"{DRIVE_API_V3_BASE}/files/{file_id}", headers=headers, params=params
        ) as resp:
            if resp.status_code != 200:
                raise DriveAPIError(f"Failed to download Drive file {file_id} ({resp.status_code})")
            with dest_path.open("wb") as handle:
                for chunk in resp.iter_bytes(chunk_size=65_536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("Image exceeds max size limit.")
                    handle.write(chunk)
    return total


def _process_drive_item_worker(
    item: dict,
    max_bytes: int,
    access_token: str | None,
    extract_faces: bool,
) -> dict:
    """Download one Drive image to a temp file, compute SHA-256 + faces, and delete temp file."""
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".img")
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        size_bytes = stream_shared_file(
            file_id=item["id"],
            dest_path=tmp_path,
            max_bytes=max_bytes,
            access_token=access_token,
            thumbnail_link=item.get("thumbnailLink"),
        )
        sha256 = compute_file_sha256(tmp_path)
        faces = extract_faces_and_embeddings(tmp_path) if extract_faces else []
        return {
            "ok": True,
            "item": item,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "faces": faces,
        }
    except Exception as exc:
        return {"ok": False, "item": item, "error": str(exc)}
    finally:
        tmp_path.unlink(missing_ok=True)


def _index_drive_items(
    db: Session,
    config: SharedFolderConfig,
    items: list[dict],
    existing_by_id: dict[str, DriveImage],
    access_token: str | None,
    initial_indexed_count: int,
    extract_faces: bool,
    max_image_size_bytes: int,
) -> int:
    """Download, fingerprint, and extract face embeddings for a batch of Drive items."""
    indexed_count = initial_indexed_count
    batch_pending_commit = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [
            pool.submit(
                _process_drive_item_worker,
                item,
                max_image_size_bytes,
                access_token,
                extract_faces,
            )
            for item in items
        ]
        for fut in as_completed(futures):
            res = fut.result()
            item = res["item"]
            file_id = item["id"]
            existing = existing_by_id.get(file_id)
            if existing is None:
                existing = DriveImage(
                    folder_config_id=config.id,
                    drive_file_id=file_id,
                    name=item["name"],
                    mime_type=item["mimeType"],
                    md5_checksum=item.get("md5Checksum"),
                    size_bytes=int(item["size"]) if item.get("size") else None,
                    drive_source=DriveSource.MY_DRIVE.value,
                    indexing_status=IndexingStatus.PENDING.value,
                )
                db.add(existing)
                db.flush()
                existing_by_id[file_id] = existing
            else:
                existing.name = item["name"]
                existing.mime_type = item["mimeType"]
                existing.md5_checksum = item.get("md5Checksum")
                existing.size_bytes = int(item["size"]) if item.get("size") else existing.size_bytes
                existing.is_deleted = False

            if not res["ok"]:
                existing.indexing_status = IndexingStatus.FAILED.value
                existing.indexing_error = res["error"]
            else:
                existing.local_sha256 = res["sha256"]
                existing.validated_size_bytes = res["size_bytes"]
                existing.indexing_status = IndexingStatus.INDEXED.value
                existing.indexing_error = None
                existing.last_indexed_at = datetime.now(timezone.utc)
                faces = res["faces"]
                if extract_faces:
                    db.execute(
                        delete(FaceEmbedding).where(FaceEmbedding.drive_image_id == existing.id)
                    )
                    for face in faces:
                        db.add(
                            FaceEmbedding(
                                folder_config_id=config.id,
                                drive_image_id=existing.id,
                                bbox_x=face.bbox_x,
                                bbox_y=face.bbox_y,
                                bbox_w=face.bbox_w,
                                bbox_h=face.bbox_h,
                                confidence=face.confidence,
                                blur_score=face.blur_score,
                                quality_passed=face.quality_passed,
                                quality_reason=face.quality_reason,
                                orientation_deg=face.orientation_deg,
                                model_name=face.model_name,
                                embedding=face.embedding,
                            )
                        )
                    existing.face_count = len(faces)
                    existing.face_scan_status = "scanned" if faces else "no_faces"
                indexed_count += 1

            batch_pending_commit += 1
            if batch_pending_commit >= 10:
                config.indexed_images = indexed_count
                db.commit()
                batch_pending_commit = 0

    return indexed_count


def _diff_folder_items(
    db: Session,
    config: SharedFolderConfig,
    items: list[dict],
) -> tuple[dict[str, DriveImage], list[dict], int]:
    """Compute new/modified Drive items and soft-delete any files removed from Drive."""
    existing_rows = db.execute(
        select(DriveImage).where(DriveImage.folder_config_id == config.id)
    ).scalars()
    existing_by_id = {row.drive_file_id: row for row in existing_rows}

    live_ids = {item["id"] for item in items}
    for file_id, existing in existing_by_id.items():
        if file_id not in live_ids and not existing.is_deleted:
            existing.is_deleted = True
            db.execute(delete(FaceEmbedding).where(FaceEmbedding.drive_image_id == existing.id))

    to_process: list[dict] = []
    indexed_count = 0
    for item in items:
        existing = existing_by_id.get(item["id"])
        if (
            existing is not None
            and not existing.is_deleted
            and existing.indexing_status == IndexingStatus.INDEXED.value
            and existing.md5_checksum == item.get("md5Checksum")
        ):
            indexed_count += 1
        else:
            if existing is not None and existing.is_deleted:
                existing.is_deleted = False
                if existing.indexing_status == IndexingStatus.INDEXED.value and existing.md5_checksum == item.get("md5Checksum"):
                    # Need embeddings re-extracted since embeddings were purged on soft-delete
                    existing.indexing_status = IndexingStatus.PENDING.value
            to_process.append(item)

    return existing_by_id, to_process, indexed_count


def sync_incremental_folder_updates(
    db: Session,
    config: SharedFolderConfig,
    access_token: str | None = None,
    max_inline: int = 15,
    min_interval_seconds: float = 0.0,
) -> tuple[SharedFolderConfig, list[dict], bool]:
    """Incrementally sync newly added/changed/deleted Google Drive images without re-indexing unchanged ones.

    Returns ``(config, remaining_all_items_for_background, needs_background)``.
    """
    import time

    if min_interval_seconds > 0:
        now = time.monotonic()
        with _SYNC_CHECK_LOCK:
            last = _LAST_AUTO_SYNC_BY_FOLDER.get(config.id, 0.0)
            if now - last < min_interval_seconds:
                return config, [], False
            _LAST_AUTO_SYNC_BY_FOLDER[config.id] = now

    settings = get_settings()
    items = list_shared_folder_images(config.folder_id, access_token=access_token)
    with _SYNC_CHECK_LOCK:
        _LAST_AUTO_SYNC_BY_FOLDER[config.id] = time.monotonic()

    existing_by_id, to_process, indexed_count = _diff_folder_items(db, config, items)
    config.total_images = len(items)
    config.last_error = None

    if not to_process:
        config.indexed_images = indexed_count
        if config.status != "error":
            config.status = "ready"
        db.commit()
        db.refresh(config)
        return config, [], False

    inline_batch = to_process[:max_inline]
    remaining_count = len(to_process) - len(inline_batch)

    config.status = "indexing" if remaining_count > 0 else "ready"
    config.indexed_images = indexed_count
    db.commit()

    indexed_count = _index_drive_items(
        db=db,
        config=config,
        items=inline_batch,
        existing_by_id=existing_by_id,
        access_token=access_token,
        initial_indexed_count=indexed_count,
        extract_faces=settings.face_extraction_enabled,
        max_image_size_bytes=settings.max_image_size_bytes,
    )

    config.indexed_images = indexed_count
    config.status = "indexing" if remaining_count > 0 else "ready"
    db.commit()
    db.refresh(config)
    return config, items, remaining_count > 0


def sync_and_index_shared_folder(
    db: Session,
    share_url: str,
    access_token: str | None = None,
    prefetched_items: list[dict] | None = None,
) -> SharedFolderConfig:
    """Connect an admin-provided Google Drive share link and index its face embeddings."""
    settings = get_settings()
    folder_id = extract_folder_id(share_url)

    config = db.execute(
        select(SharedFolderConfig)
        .where(SharedFolderConfig.folder_id == folder_id)
        .order_by(SharedFolderConfig.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if config is None:
        config = SharedFolderConfig(share_url=share_url.strip(), folder_id=folder_id, status="indexing")
        db.add(config)
        db.commit()
        db.refresh(config)
    else:
        config.share_url = share_url.strip()
        config.status = "indexing"
        config.last_error = None
        db.commit()

    try:
        items = (
            prefetched_items
            if prefetched_items is not None
            else list_shared_folder_images(folder_id, access_token=access_token)
        )
        config.total_images = len(items)
        existing_by_id, to_process, indexed_count = _diff_folder_items(db, config, items)
        config.indexed_images = indexed_count
        db.commit()

        indexed_count = _index_drive_items(
            db=db,
            config=config,
            items=to_process,
            existing_by_id=existing_by_id,
            access_token=access_token,
            initial_indexed_count=indexed_count,
            extract_faces=settings.face_extraction_enabled,
            max_image_size_bytes=settings.max_image_size_bytes,
        )

        config.indexed_images = indexed_count
        config.status = "ready"
        db.commit()
        db.refresh(config)
        return config
    except Exception as exc:
        config.status = "error"
        config.last_error = str(exc)
        db.commit()
        raise


def _ensure_supabase_bucket(client: httpx.Client, base_url: str, key: str, bucket: str) -> None:
    """Create the Supabase Storage bucket if it does not already exist."""
    client.post(
        f"{base_url}/storage/v1/bucket",
        headers={
            "Authorization": f"Bearer {key}",
            "apikey": key,
            "Content-Type": "application/json",
        },
        json={"id": bucket, "name": bucket, "public": False},
    )


def delete_supabase_storage_object(storage_path: str | None) -> None:
    """Best-effort delete of an object from Supabase Storage."""
    if not storage_path:
        return
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return
    encoded_path = "/".join(quote(p, safe="") for p in storage_path.split("/"))
    obj_url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/{encoded_path}"
    try:
        with httpx.Client(timeout=15.0) as client:
            client.delete(
                obj_url,
                headers={
                    "Authorization": f"Bearer {settings.supabase_service_role_key}",
                    "apikey": settings.supabase_service_role_key,
                },
            )
    except Exception:
        pass


def enforce_selfie_storage_limit(db: Session) -> int:
    """When stored selfies reach SELFIE_MAX_STORED_IMAGES (100), delete the oldest 10."""
    settings = get_settings()
    max_images = settings.selfie_max_stored_images
    prune_count = settings.selfie_prune_count
    if max_images <= 0 or prune_count <= 0:
        return 0

    total = db.execute(select(func.count(SelfieUpload.id))).scalar() or 0
    if total < max_images:
        return 0

    oldest_rows = (
        db.execute(
            select(SelfieUpload)
            .order_by(SelfieUpload.created_at.asc(), SelfieUpload.id.asc())
            .limit(prune_count)
        )
        .scalars()
        .all()
    )
    if not oldest_rows:
        return 0

    for row in oldest_rows:
        delete_supabase_storage_object(row.storage_path)
        db.delete(row)

    db.commit()
    return len(oldest_rows)


def save_selfie_to_supabase(
    db: Session,
    folder_config_id: int | None,
    filename: str,
    mime_type: str,
    raw_bytes: bytes,
) -> SelfieUpload:
    """Store user selfie in Supabase Storage ('selfie images' folder) and Supabase PostgreSQL."""
    settings = get_settings()
    storage_path: str | None = None

    if settings.supabase_url and settings.supabase_service_role_key:
        base_url = settings.supabase_url.rstrip("/")
        bucket = settings.supabase_storage_bucket
        folder = settings.supabase_storage_folder.strip("/")
        safe_name = f"{uuid.uuid4().hex}_{Path(filename).name}"
        object_path = f"{folder}/{safe_name}" if folder else safe_name
        encoded_path = "/".join(quote(part, safe="") for part in object_path.split("/"))
        upload_url = f"{base_url}/storage/v1/object/{bucket}/{encoded_path}"
        try:
            with httpx.Client(timeout=15.0) as client:
                _ensure_supabase_bucket(client, base_url, settings.supabase_service_role_key, bucket)
                resp = client.post(
                    upload_url,
                    headers={
                        "Authorization": f"Bearer {settings.supabase_service_role_key}",
                        "apikey": settings.supabase_service_role_key,
                        "Content-Type": mime_type,
                    },
                    content=raw_bytes,
                )
            if resp.status_code in {200, 201}:
                storage_path = f"{bucket}/{object_path}"
        except Exception:
            storage_path = None

    record = SelfieUpload(
        folder_config_id=folder_config_id,
        filename=Path(filename).name[:255],
        mime_type=mime_type,
        size_bytes=len(raw_bytes),
        storage_path=storage_path,
        image_bytes=None if storage_path else raw_bytes,
        matched_count=0,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    enforce_selfie_storage_limit(db)
    return record


def _normalize_vec(vec: list[float] | np.ndarray) -> np.ndarray | None:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm <= 0.0:
        return None
    return arr / norm


def _format_folder_match(face: FaceEmbedding, img: DriveImage, sim: float) -> dict:
    return {
        "face_id": face.id,
        "similarity": round(float(sim), 4),
        "drive_image_id": img.id,
        "drive_file_id": img.drive_file_id,
        "image_name": img.name,
        "mime_type": img.mime_type,
        "size_bytes": img.size_bytes,
        "modified_time": img.modified_time.isoformat() if img.modified_time else None,
        "drive_source": img.drive_source,
        "shared_drive_id": img.shared_drive_id,
        "shared_drive_name": img.shared_drive_name,
        "bbox": {
            "x": face.bbox_x,
            "y": face.bbox_y,
            "w": face.bbox_w,
            "h": face.bbox_h,
        },
        "confidence": round(face.confidence, 4),
        "blur_score": round(face.blur_score, 2),
        "quality_passed": face.quality_passed,
        "orientation_deg": face.orientation_deg,
    }


def search_folder_faces(
    db: Session,
    folder_config_id: int | Sequence[int],
    query_embedding: list[float],
    threshold: float | None = None,
    limit: int = 500,
    query_embeddings: list[list[float]] | None = None,
) -> list[dict]:
    """Search pgvector embeddings scoped to the admin-connected Google Drive folder(s)."""
    folder_ids = (
        [folder_config_id]
        if isinstance(folder_config_id, int)
        else [int(fid) for fid in folder_config_id]
    )
    if not folder_ids:
        return []

    settings = get_settings()
    min_sim = threshold if threshold is not None else settings.face_similarity_threshold
    extra_vecs = query_embeddings or []
    # Keep unflipped views ([query_embedding, raw_unflipped]) separate from mirror fallback
    # so flipped selfies never admit a lookalike stranger on their own.
    unflipped_raw = [query_embedding, *extra_vecs[:1]]
    mirror_raw = extra_vecs[1:2]
    unflipped_variants = [v for v in (_normalize_vec(vec) for vec in unflipped_raw) if v is not None]
    mirror_variants = [v for v in (_normalize_vec(vec) for vec in mirror_raw) if v is not None]
    all_variants = [*unflipped_variants, *mirror_variants]
    if not unflipped_variants:
        return []

    filters = [
        FaceEmbedding.folder_config_id.in_(folder_ids),
        DriveImage.folder_config_id.in_(folder_ids),
        DriveImage.is_deleted.is_(False),
        FaceEmbedding.quality_passed.is_(True),
        FaceEmbedding.confidence >= 0.70,
    ]

    expand_floor = min(min_sim, max(0.38, min_sim - 0.10))

    dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"
    if dialect_name == "postgresql":
        dist_exprs = [FaceEmbedding.embedding.cosine_distance(v.tolist()) for v in all_variants]
        best_dist_expr = func.least(*dist_exprs) if len(dist_exprs) > 1 else dist_exprs[0]
        rows = db.execute(
            select(FaceEmbedding, DriveImage)
            .join(DriveImage, FaceEmbedding.drive_image_id == DriveImage.id)
            .where(*filters, best_dist_expr <= (1.0 - expand_floor))
        ).all()
    else:
        rows = db.execute(
            select(FaceEmbedding, DriveImage)
            .join(DriveImage, FaceEmbedding.drive_image_id == DriveImage.id)
            .where(*filters)
        ).all()

    candidates: list[tuple[FaceEmbedding, DriveImage, np.ndarray, float, float]] = []
    for face, img in rows:
        emb = _normalize_vec(face.embedding)
        if emb is None:
            continue
        d_unflipped = max(float(np.dot(v, emb)) for v in unflipped_variants)
        d_any = (
            max([d_unflipped, *(float(np.dot(v, emb)) for v in mirror_variants)])
            if mirror_variants
            else d_unflipped
        )
        if d_any >= expand_floor:
            candidates.append((face, img, emb, d_unflipped, d_any))

    if not candidates:
        return []

    # Select up to 3 crisp gallery faces as identity anchors (preferring unflipped matches)
    anchor_min_sim = max(min_sim, 0.50)
    anchors: list[np.ndarray] = []
    for face, _img, emb, d_unflipped, _d_any in sorted(
        candidates, key=lambda item: item[3], reverse=True
    ):
        if d_unflipped < anchor_min_sim:
            break
        if face.confidence >= 0.88 and face.blur_score >= 40.0:
            anchors.append(emb)
            if len(anchors) >= 3:
                break

    if not anchors and mirror_variants:
        mirror_anchor_min = max(min_sim, 0.52)
        for face, _img, emb, _d_unflipped, d_any in sorted(
            candidates, key=lambda item: item[4], reverse=True
        ):
            if d_any < mirror_anchor_min:
                break
            if face.confidence >= 0.88 and face.blur_score >= 40.0:
                anchors.append(emb)
                if len(anchors) >= 3:
                    break

    strong_direct_floor = max(min_sim + 0.07, 0.55)
    raw_matches = []
    for face, img, emb, d_unflipped, d_any in candidates:
        anchor_sim = max(float(np.dot(a, emb)) for a in anchors) if anchors else d_unflipped
        # Reject borderline unflipped matches (< 0.55) if they disagree with crisp DSLR anchors
        direct_ok = (d_unflipped >= min_sim) and (
            not anchors or d_unflipped >= strong_direct_floor or anchor_sim >= 0.55
        )
        # Allow angled/mirrored poses only when strongly corroborated by DSLR anchors
        expand_ok = bool(anchors) and (
            (anchor_sim >= 0.56 and d_unflipped >= expand_floor)
            or (anchor_sim >= 0.62 and d_any >= expand_floor)
        )
        if direct_ok or expand_ok:
            final_sim = max(d_unflipped, anchor_sim) if anchors else d_unflipped
            raw_matches.append(_format_folder_match(face, img, final_sim))

    raw_matches.sort(key=lambda item: item["similarity"], reverse=True)
    return group_matches_by_photo(raw_matches)[:limit]
