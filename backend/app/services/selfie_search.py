import base64
from dataclasses import dataclass
from pathlib import Path
import secrets
import threading
import time

import cv2

from app.core.config import get_settings
from app.services.face_pipeline import DetectedFaceResult
from app.services.indexer import detect_image_mime_from_header


class SelfieValidationError(ValueError):
    """Raised when an uploaded/captured selfie fails format or size validation."""


@dataclass
class PendingSelfieSelection:
    selection_id: str
    connection_id: int
    source_type: str
    faces: list[DetectedFaceResult]
    expires_at: float


class SelfieSelectionStore:
    """Ephemeral TTL store for multi-face selfie disambiguation (never persisted to DB)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, PendingSelfieSelection] = {}

    def _purge_expired(self, now: float) -> None:
        expired = [key for key, val in self._items.items() if val.expires_at <= now]
        for key in expired:
            del self._items[key]

    def put(
        self,
        connection_id: int,
        source_type: str,
        faces: list[DetectedFaceResult],
        ttl_seconds: int,
    ) -> str:
        now = time.monotonic()
        selection_id = secrets.token_urlsafe(24)
        with self._lock:
            self._purge_expired(now)
            self._items[selection_id] = PendingSelfieSelection(
                selection_id=selection_id,
                connection_id=connection_id,
                source_type=source_type,
                faces=faces,
                expires_at=now + max(30, ttl_seconds),
            )
        return selection_id

    def pop(self, selection_id: str, connection_id: int) -> PendingSelfieSelection | None:
        now = time.monotonic()
        with self._lock:
            self._purge_expired(now)
            item = self._items.get(selection_id)
            if item is None or item.connection_id != connection_id:
                return None
            del self._items[selection_id]
            return item


selection_store = SelfieSelectionStore()


def validate_selfie_file(tmp_path: Path, max_bytes: int) -> str:
    """Validate selfie file size and magic-byte image signature."""
    size = tmp_path.stat().st_size
    if size <= 0:
        raise SelfieValidationError("Selfie image file is empty.")
    if size > max_bytes:
        raise SelfieValidationError(
            f"Selfie image exceeds maximum allowed size ({max_bytes} bytes)."
        )
    with tmp_path.open("rb") as handle:
        header = handle.read(32)
    detected_mime = detect_image_mime_from_header(header)
    if detected_mime is None:
        raise SelfieValidationError(
            "Unsupported selfie format. Upload a valid JPEG, PNG, WebP, GIF, BMP, TIFF, or HEIC image."
        )
    return detected_mime


def generate_face_crop_previews(
    image_path: Path,
    faces: list[DetectedFaceResult],
    preview_size: int = 96,
) -> list[str]:
    """Generate small JPEG data-URL thumbnails for multi-face selection UI."""
    bgr = cv2.imread(str(image_path))
    if bgr is None:
        return [""] * len(faces)

    h_img, w_img = bgr.shape[:2]
    previews: list[str] = []
    for face in faces:
        x1 = max(0, face.bbox_x)
        y1 = max(0, face.bbox_y)
        x2 = min(w_img, face.bbox_x + face.bbox_w)
        y2 = min(h_img, face.bbox_y + face.bbox_h)
        if x2 <= x1 or y2 <= y1:
            previews.append("")
            continue
        crop = bgr[y1:y2, x1:x2]
        resized = cv2.resize(crop, (preview_size, preview_size), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            previews.append("")
            continue
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        previews.append(f"data:image/jpeg;base64,{b64}")
    return previews


def cleanup_temp_selfie(tmp_path: Path) -> None:
    """Delete temporary selfie file immediately or enforce configured retention policy."""
    settings = get_settings()
    if settings.selfie_retention_seconds <= 0:
        tmp_path.unlink(missing_ok=True)
        return

    # If a positive retention window is configured, purge any expired temp selfies in parent dir
    cutoff = time.time() - settings.selfie_retention_seconds
    for candidate in tmp_path.parent.glob("selfie_*"):
        try:
            if candidate.stat().st_mtime <= cutoff:
                candidate.unlink(missing_ok=True)
        except OSError:
            pass
