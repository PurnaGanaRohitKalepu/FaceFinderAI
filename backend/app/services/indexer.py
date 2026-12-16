from datetime import datetime, timezone
import hashlib
from pathlib import Path
import tempfile

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import TokenEncryptionError, decrypt_token
from app.models.google_drive import (
    ConnectionStatus,
    DriveImage,
    FaceEmbedding,
    GoogleConnection,
    IndexingJob,
    IndexingJobStatus,
    IndexingStatus,
)
from app.services.face_pipeline import extract_faces_and_embeddings
from app.services.google_drive import (
    DriveAPIError,
    FileTooLargeError,
    stream_download_drive_file,
    sync_incremental_changes,
)
from app.services.google_oauth import GoogleCredentialsError, refresh_access_token


class ImageValidationError(ValueError):
    """Raised when a downloaded file fails size or image-type validation."""


def detect_image_mime_from_header(header: bytes) -> str | None:
    """Detect common image MIME types from leading magic bytes."""
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header.startswith(b"BM"):
        return "image/bmp"
    if header.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] in {
        b"heic",
        b"heix",
        b"mif1",
        b"msf1",
        b"avif",
    }:
        return "image/heic"
    return None


def compute_file_sha256(file_path: Path, chunk_size: int = 65_536) -> str:
    """Compute SHA-256 hex digest of a file by streaming chunks from disk."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def prepare_indexing_job(
    db: Session,
    connection: GoogleConnection,
    mode: str = "incremental",
    batch_size: int | None = None,
) -> tuple[IndexingJob, list[list[int]]]:
    """Sync Drive changes, create an IndexingJob, and partition pending image IDs into batches."""
    settings = get_settings()
    effective_batch_size = batch_size or settings.index_batch_size

    if not connection.encrypted_refresh_token:
        raise GoogleCredentialsError(
            ConnectionStatus.DISCONNECTED,
            "Google account is not connected.",
        )

    if mode == "full":
        connection.drive_change_page_token = None
        db.commit()

    refresh_token = decrypt_token(connection.encrypted_refresh_token)
    access_token = refresh_access_token(refresh_token)
    sync_result = sync_incremental_changes(db=db, connection=connection, access_token=access_token)

    pending_ids = list(
        db.execute(
            select(DriveImage.id)
            .where(
                DriveImage.connection_id == connection.id,
                DriveImage.is_deleted.is_(False),
                DriveImage.indexing_status == IndexingStatus.PENDING.value,
            )
            .order_by(DriveImage.id.asc())
        ).scalars()
    )
    unchanged_count = (
        db.execute(
            select(func.count(DriveImage.id)).where(
                DriveImage.connection_id == connection.id,
                DriveImage.is_deleted.is_(False),
                DriveImage.indexing_status == IndexingStatus.INDEXED.value,
            )
        ).scalar()
        or 0
    )

    total_files = len(pending_ids) + unchanged_count
    job = IndexingJob(
        connection_id=connection.id,
        mode=mode,
        status=(
            IndexingJobStatus.RUNNING.value
            if pending_ids
            else IndexingJobStatus.COMPLETED.value
        ),
        batch_size=effective_batch_size,
        total_files=total_files,
        processed_files=unchanged_count,
        skipped_files=unchanged_count,
        failed_files=0,
        deleted_files=sync_result.get("deleted", 0),
        started_at=datetime.now(timezone.utc),
        completed_at=None if pending_ids else datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    batches = [
        pending_ids[i : i + effective_batch_size]
        for i in range(0, len(pending_ids), effective_batch_size)
    ]
    return job, batches


def process_single_image(
    db: Session,
    image: DriveImage,
    access_token: str,
) -> str:
    """Download an image to a temporary file, validate type/size, compute SHA-256, and clean up."""
    settings = get_settings()

    if image.is_deleted:
        image.indexing_status = IndexingStatus.DELETED.value
        return IndexingStatus.DELETED.value

    if (
        image.indexing_status == IndexingStatus.INDEXED.value
        and image.local_sha256 is not None
    ):
        return IndexingStatus.SKIPPED.value

    if not image.mime_type.startswith("image/"):
        raise ImageValidationError(f"Unsupported MIME type: {image.mime_type}")

    if image.size_bytes is not None and image.size_bytes > settings.max_image_size_bytes:
        raise FileTooLargeError(
            f"Declared size {image.size_bytes} exceeds limit {settings.max_image_size_bytes}"
        )

    tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".img")
    tmp_path = Path(tmp_file.name)
    tmp_file.close()

    try:
        downloaded_bytes = stream_download_drive_file(
            access_token=access_token,
            file_id=image.drive_file_id,
            dest_path=tmp_path,
            max_bytes=settings.max_image_size_bytes,
        )
        if downloaded_bytes <= 0:
            raise ImageValidationError("Downloaded image file is empty.")

        with tmp_path.open("rb") as handle:
            header = handle.read(32)

        detected_mime = detect_image_mime_from_header(header)
        if detected_mime is None:
            raise ImageValidationError(
                f"File content does not match a supported image signature (declared {image.mime_type})."
            )

        sha256_hex = compute_file_sha256(tmp_path)

        if settings.face_extraction_enabled:
            detected_faces = extract_faces_and_embeddings(tmp_path)
            db.execute(delete(FaceEmbedding).where(FaceEmbedding.drive_image_id == image.id))
            for face in detected_faces:
                db.add(
                    FaceEmbedding(
                        connection_id=image.connection_id,
                        drive_image_id=image.id,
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
            image.face_count = len(detected_faces)
            image.face_scan_status = "scanned" if detected_faces else "no_faces"

        image.local_sha256 = sha256_hex
        image.validated_mime_type = detected_mime
        image.validated_size_bytes = downloaded_bytes
        image.indexing_status = IndexingStatus.INDEXED.value
        image.indexing_error = None
        image.last_indexed_at = datetime.now(timezone.utc)
        return IndexingStatus.INDEXED.value
    finally:
        tmp_path.unlink(missing_ok=True)


def process_image_batch(
    db: Session,
    job_id: int,
    image_ids: list[int],
) -> dict[str, int | str]:
    """Process a batch of DriveImage IDs while honoring pause state and retry limits."""
    settings = get_settings()
    job = db.execute(select(IndexingJob).where(IndexingJob.id == job_id)).scalar_one_or_none()
    if job is None:
        raise ValueError(f"IndexingJob {job_id} not found")

    if job.status == IndexingJobStatus.PAUSED.value:
        return {"status": IndexingJobStatus.PAUSED.value, "processed": 0, "failed": 0}

    connection = db.execute(
        select(GoogleConnection).where(GoogleConnection.id == job.connection_id)
    ).scalar_one()

    try:
        refresh_token = decrypt_token(connection.encrypted_refresh_token or "")
        access_token = refresh_access_token(refresh_token)
    except (TokenEncryptionError, GoogleCredentialsError) as exc:
        job.status = IndexingJobStatus.FAILED.value
        job.error_message = str(exc)
        connection.status = (
            exc.status.value if isinstance(exc, GoogleCredentialsError) else ConnectionStatus.REVOKED.value
        )
        connection.last_error = str(exc)
        db.commit()
        raise

    batch_processed = 0
    batch_failed = 0

    for image_id in image_ids:
        db.refresh(job)
        if job.status == IndexingJobStatus.PAUSED.value:
            break

        image = db.execute(select(DriveImage).where(DriveImage.id == image_id)).scalar_one_or_none()
        if image is None:
            continue

        try:
            outcome = process_single_image(db=db, image=image, access_token=access_token)
            if outcome == IndexingStatus.SKIPPED.value:
                job.skipped_files += 1
            job.processed_files += 1
            batch_processed += 1
            db.commit()
        except (ImageValidationError, FileTooLargeError) as exc:
            # Non-retryable validation errors
            image.indexing_status = IndexingStatus.FAILED.value
            image.indexing_error = str(exc)
            image.retry_count += 1
            job.failed_files += 1
            job.processed_files += 1
            batch_failed += 1
            db.commit()
        except (DriveAPIError, GoogleCredentialsError, OSError) as exc:
            image.retry_count += 1
            image.indexing_error = str(exc)
            if image.retry_count >= settings.index_max_retries:
                image.indexing_status = IndexingStatus.FAILED.value
                job.failed_files += 1
                job.processed_files += 1
                batch_failed += 1
                db.commit()
            else:
                image.indexing_status = IndexingStatus.PENDING.value
                db.commit()
                raise

    db.refresh(job)
    if job.status == IndexingJobStatus.RUNNING.value:
        remaining = (
            db.execute(
                select(func.count(DriveImage.id)).where(
                    DriveImage.connection_id == job.connection_id,
                    DriveImage.is_deleted.is_(False),
                    DriveImage.indexing_status == IndexingStatus.PENDING.value,
                )
            ).scalar()
            or 0
        )
        if remaining == 0:
            job.status = IndexingJobStatus.COMPLETED.value
            job.completed_at = datetime.now(timezone.utc)
            db.commit()

    return {
        "status": job.status,
        "processed": batch_processed,
        "failed": batch_failed,
    }
