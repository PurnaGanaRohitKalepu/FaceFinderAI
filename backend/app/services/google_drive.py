from datetime import datetime, timezone
from pathlib import Path
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import TokenEncryptionError, decrypt_token
from app.models.google_drive import (
    ConnectionStatus,
    DriveImage,
    DriveSource,
    GoogleConnection,
    IndexingStatus,
)
from app.services.google_oauth import GoogleCredentialsError, refresh_access_token

DRIVE_API_V3_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_IMAGE_QUERY = "mimeType contains 'image/' and trashed = false"
DRIVE_FILE_FIELDS = (
    "nextPageToken, "
    "files(id, name, mimeType, md5Checksum, sha256Checksum, size, modifiedTime, driveId, trashed)"
)


class DriveAPIError(RuntimeError):
    """Raised when Google Drive v3 API returns an unexpected error."""


class FileTooLargeError(ValueError):
    """Raised when a streamed Drive file exceeds MAX_IMAGE_SIZE_BYTES."""


def _parse_drive_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _drive_get(client: httpx.Client, path: str, access_token: str, params: dict) -> dict:
    response = client.get(
        f"{DRIVE_API_V3_BASE}{path}",
        headers={"Authorization": f"Bearer {access_token}"},
        params=params,
    )
    if response.status_code == 401:
        raise GoogleCredentialsError(
            ConnectionStatus.EXPIRED,
            "Google Drive access token expired or was rejected.",
        )
    if response.status_code == 403:
        try:
            err_payload = response.json().get("error", {})
            reasons = [e.get("reason", "") for e in err_payload.get("errors", [])]
            message = err_payload.get("message", response.text)
        except Exception:
            reasons = []
            message = response.text
        if any(r in {"insufficientPermissions", "authError"} for r in reasons):
            raise GoogleCredentialsError(
                ConnectionStatus.REVOKED,
                f"Google Drive permissions insufficient or revoked: {message}",
            )
        raise DriveAPIError(f"Google Drive API forbidden (403): {message}")
    if response.status_code != 200:
        raise DriveAPIError(
            f"Google Drive API error ({response.status_code}): {response.text}"
        )
    return response.json()


def list_my_drive_images(access_token: str) -> list[dict]:
    """List all non-trashed image files in the user's My Drive using nextPageToken pagination."""
    files: list[dict] = []
    page_token: str | None = None

    with httpx.Client(timeout=20.0) as client:
        while True:
            params: dict[str, str | int] = {
                "q": DRIVE_IMAGE_QUERY,
                "corpora": "user",
                "supportsAllDrives": "false",
                "includeItemsFromAllDrives": "false",
                "pageSize": 1000,
                "fields": DRIVE_FILE_FIELDS,
            }
            if page_token:
                params["pageToken"] = page_token

            data = _drive_get(client, "/files", access_token, params)
            for item in data.get("files", []):
                if not item.get("trashed", False):
                    files.append(item)

            page_token = data.get("nextPageToken")
            if not page_token:
                break

    return files


def list_shared_drives(access_token: str) -> list[dict]:
    """List all Shared Drives accessible to the authenticated user."""
    drives: list[dict] = []
    page_token: str | None = None

    with httpx.Client(timeout=20.0) as client:
        while True:
            params: dict[str, str | int] = {
                "pageSize": 100,
                "fields": "nextPageToken, drives(id, name)",
            }
            if page_token:
                params["pageToken"] = page_token

            data = _drive_get(client, "/drives", access_token, params)
            drives.extend(data.get("drives", []))

            page_token = data.get("nextPageToken")
            if not page_token:
                break

    return drives


def list_shared_drive_images(access_token: str, drive_id: str) -> list[dict]:
    """List all non-trashed image files inside a specific Shared Drive."""
    files: list[dict] = []
    page_token: str | None = None

    with httpx.Client(timeout=20.0) as client:
        while True:
            params: dict[str, str | int] = {
                "q": DRIVE_IMAGE_QUERY,
                "corpora": "drive",
                "driveId": drive_id,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
                "pageSize": 1000,
                "fields": DRIVE_FILE_FIELDS,
            }
            if page_token:
                params["pageToken"] = page_token

            data = _drive_get(client, "/files", access_token, params)
            for item in data.get("files", []):
                if not item.get("trashed", False):
                    files.append(item)

            page_token = data.get("nextPageToken")
            if not page_token:
                break

    return files


def _normalize_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _upsert_drive_images(
    db: Session,
    connection_id: int,
    items: list[dict],
    drive_source: DriveSource,
    shared_drive_id: str | None = None,
    shared_drive_name: str | None = None,
) -> int:
    if not items:
        return 0

    file_ids = [item["id"] for item in items]
    existing_rows = db.execute(
        select(DriveImage).where(
            DriveImage.connection_id == connection_id,
            DriveImage.drive_file_id.in_(file_ids),
        )
    ).scalars()
    existing_by_id = {row.drive_file_id: row for row in existing_rows}

    for item in items:
        file_id = item["id"]
        size_raw = item.get("size")
        size_bytes = int(size_raw) if size_raw is not None else None
        modified_time = _parse_drive_timestamp(item.get("modifiedTime"))
        new_md5 = item.get("md5Checksum")

        record = existing_by_id.get(file_id)
        if record is None:
            record = DriveImage(
                connection_id=connection_id,
                drive_file_id=file_id,
                name=item["name"],
                mime_type=item["mimeType"],
                md5_checksum=new_md5,
                sha256_checksum=item.get("sha256Checksum"),
                size_bytes=size_bytes,
                modified_time=modified_time,
                drive_source=drive_source.value,
                shared_drive_id=shared_drive_id,
                shared_drive_name=shared_drive_name,
                indexing_status=IndexingStatus.PENDING.value,
                is_deleted=False,
            )
            db.add(record)
        else:
            changed = (
                record.is_deleted
                or record.md5_checksum != new_md5
                or _normalize_dt(record.modified_time) != _normalize_dt(modified_time)
            )
            record.name = item["name"]
            record.mime_type = item["mimeType"]
            record.md5_checksum = new_md5
            record.sha256_checksum = item.get("sha256Checksum")
            record.size_bytes = size_bytes
            record.modified_time = modified_time
            record.drive_source = drive_source.value
            record.shared_drive_id = shared_drive_id
            record.shared_drive_name = shared_drive_name
            record.is_deleted = False
            if changed:
                record.indexing_status = IndexingStatus.PENDING.value
                record.indexing_error = None

    return len(items)


def get_changes_start_page_token(access_token: str) -> str:
    """Fetch the initial Drive API v3 changes startPageToken."""
    with httpx.Client(timeout=20.0) as client:
        data = _drive_get(
            client,
            "/changes/startPageToken",
            access_token,
            {"supportsAllDrives": "true"},
        )
    token = data.get("startPageToken")
    if not token:
        raise DriveAPIError("Drive API did not return startPageToken.")
    return token


def list_drive_changes(access_token: str, page_token: str) -> tuple[list[dict], str]:
    """Fetch all Drive changes since page_token and return (changes, new_start_page_token)."""
    changes: list[dict] = []
    current_token: str | None = page_token
    new_start_token: str | None = None

    with httpx.Client(timeout=20.0) as client:
        while current_token:
            data = _drive_get(
                client,
                "/changes",
                access_token,
                {
                    "pageToken": current_token,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                    "includeRemoved": "true",
                    "spaces": "drive",
                    "pageSize": 1000,
                    "fields": (
                        "nextPageToken, newStartPageToken, "
                        "changes(fileId, removed, driveId, "
                        "file(id, name, mimeType, md5Checksum, sha256Checksum, size, modifiedTime, driveId, trashed))"
                    ),
                },
            )
            changes.extend(data.get("changes", []))
            if data.get("newStartPageToken"):
                new_start_token = data["newStartPageToken"]
            current_token = data.get("nextPageToken")

    return changes, (new_start_token or page_token)


def stream_download_drive_file(
    access_token: str,
    file_id: str,
    dest_path: Path,
    max_bytes: int,
    chunk_size: int = 65_536,
) -> int:
    """Stream a Drive file to a temporary path on disk without loading it into RAM."""
    total_bytes = 0
    url = f"{DRIVE_API_V3_BASE}/files/{file_id}"
    with httpx.Client(timeout=60.0) as client:
        with client.stream(
            "GET",
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            params={"alt": "media", "supportsAllDrives": "true"},
        ) as response:
            if response.status_code == 401:
                raise GoogleCredentialsError(
                    ConnectionStatus.EXPIRED,
                    "Google Drive access token expired during download.",
                )
            if response.status_code == 403:
                raise GoogleCredentialsError(
                    ConnectionStatus.REVOKED,
                    "Google Drive permission denied during download.",
                )
            if response.status_code != 200:
                raise DriveAPIError(
                    f"Failed to download Drive file {file_id} ({response.status_code})"
                )

            with dest_path.open("wb") as handle:
                for chunk in response.iter_bytes(chunk_size=chunk_size):
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise FileTooLargeError(
                            f"File exceeds maximum allowed size ({max_bytes} bytes)."
                        )
                    handle.write(chunk)

    return total_bytes


def sync_incremental_changes(
    db: Session,
    connection: GoogleConnection,
    access_token: str,
) -> dict[str, int]:
    """Apply incremental Drive changes (new, modified, deleted) using changes.list."""
    if not connection.drive_change_page_token:
        start_token = get_changes_start_page_token(access_token)
        my_files = list_my_drive_images(access_token)
        seen_ids: set[str] = {item["id"] for item in my_files}

        my_count = _upsert_drive_images(
            db=db,
            connection_id=connection.id,
            items=my_files,
            drive_source=DriveSource.MY_DRIVE,
        )

        shared_count = 0
        drives = list_shared_drives(access_token)
        for drive in drives:
            drive_id = drive["id"]
            drive_name = drive.get("name", "Shared Drive")
            shared_files = list_shared_drive_images(access_token, drive_id)
            seen_ids.update(item["id"] for item in shared_files)
            shared_count += _upsert_drive_images(
                db=db,
                connection_id=connection.id,
                items=shared_files,
                drive_source=DriveSource.SHARED_DRIVE,
                shared_drive_id=drive_id,
                shared_drive_name=drive_name,
            )

        deleted_count = 0
        existing_all = db.execute(
            select(DriveImage).where(
                DriveImage.connection_id == connection.id,
                DriveImage.is_deleted.is_(False),
            )
        ).scalars()
        for row in existing_all:
            if row.drive_file_id not in seen_ids:
                row.is_deleted = True
                row.indexing_status = IndexingStatus.DELETED.value
                deleted_count += 1

        connection.drive_change_page_token = start_token
        connection.last_synced_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "mode": 0,  # full baseline
            "upserted": my_count + shared_count,
            "deleted": deleted_count,
        }

    changes, new_token = list_drive_changes(access_token, connection.drive_change_page_token)
    upserted = 0
    deleted = 0

    for change in changes:
        file_id = change.get("fileId")
        file_obj = change.get("file") or {}
        if not file_id:
            continue

        is_removed = bool(change.get("removed")) or bool(file_obj.get("trashed"))
        if is_removed:
            existing = db.execute(
                select(DriveImage).where(
                    DriveImage.connection_id == connection.id,
                    DriveImage.drive_file_id == file_id,
                )
            ).scalar_one_or_none()
            if existing is not None and not existing.is_deleted:
                existing.is_deleted = True
                existing.indexing_status = IndexingStatus.DELETED.value
                deleted += 1
            continue

        mime_type = file_obj.get("mimeType", "")
        if not mime_type.startswith("image/"):
            continue

        drive_id = file_obj.get("driveId") or change.get("driveId")
        source = DriveSource.SHARED_DRIVE if drive_id else DriveSource.MY_DRIVE
        upserted += _upsert_drive_images(
            db=db,
            connection_id=connection.id,
            items=[file_obj],
            drive_source=source,
            shared_drive_id=drive_id,
        )

    connection.drive_change_page_token = new_token
    connection.last_synced_at = datetime.now(timezone.utc)
    db.commit()
    return {"mode": 1, "upserted": upserted, "deleted": deleted}


def sync_drive_images(
    db: Session,
    connection: GoogleConnection,
    include_my_drive: bool = True,
    include_shared_drives: bool = True,
) -> dict[str, int]:
    """Sync image metadata from My Drive and/or Shared Drives into PostgreSQL."""
    if not connection.encrypted_refresh_token:
        raise GoogleCredentialsError(
            ConnectionStatus.DISCONNECTED,
            "Google account is not connected. Please connect or reconnect.",
        )

    try:
        refresh_token = decrypt_token(connection.encrypted_refresh_token)
        access_token = refresh_access_token(refresh_token)

        my_drive_count = 0
        shared_drive_count = 0
        shared_drives_scanned = 0

        if include_my_drive:
            my_files = list_my_drive_images(access_token)
            my_drive_count = _upsert_drive_images(
                db=db,
                connection_id=connection.id,
                items=my_files,
                drive_source=DriveSource.MY_DRIVE,
            )

        if include_shared_drives:
            drives = list_shared_drives(access_token)
            shared_drives_scanned = len(drives)
            for drive in drives:
                drive_id = drive["id"]
                drive_name = drive.get("name", "Shared Drive")
                shared_files = list_shared_drive_images(access_token, drive_id)
                shared_drive_count += _upsert_drive_images(
                    db=db,
                    connection_id=connection.id,
                    items=shared_files,
                    drive_source=DriveSource.SHARED_DRIVE,
                    shared_drive_id=drive_id,
                    shared_drive_name=drive_name,
                )

        connection.status = ConnectionStatus.CONNECTED.value
        connection.last_error = None
        connection.last_synced_at = datetime.now(timezone.utc)
        db.commit()

        return {
            "my_drive_count": my_drive_count,
            "shared_drive_count": shared_drive_count,
            "shared_drives_scanned": shared_drives_scanned,
            "total_synced": my_drive_count + shared_drive_count,
        }
    except GoogleCredentialsError as exc:
        connection.status = exc.status.value
        connection.last_error = exc.message
        db.commit()
        raise
    except TokenEncryptionError as exc:
        connection.status = ConnectionStatus.REVOKED.value
        connection.last_error = str(exc)
        db.commit()
        raise GoogleCredentialsError(ConnectionStatus.REVOKED, str(exc)) from exc
