from dataclasses import dataclass, field
from pathlib import Path
import threading

import cv2
import httpx
import numpy as np
from PIL import Image, ImageOps

from app.core.config import get_settings

# Verified commercial-friendly OpenCV Zoo models:
# - YuNet (face_detection_yunet_2023mar.onnx): MIT License
# - SFace (face_recognition_sface_2021dec.onnx): Apache-2.0 License
YUNET_MODEL_FILENAME = "face_detection_yunet_2023mar.onnx"
SFACE_MODEL_FILENAME = "face_recognition_sface_2021dec.onnx"
YUNET_MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
SFACE_MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_recognition_sface/face_recognition_sface_2021dec.onnx"
)

_MODEL_LOCK = threading.Lock()
_THREAD_LOCAL = threading.local()


def _get_thread_models(detector_path: Path, recognizer_path: Path, w: int, h: int):
    settings = get_settings()
    det = getattr(_THREAD_LOCAL, "detector", None)
    det_path = getattr(_THREAD_LOCAL, "detector_path", None)
    det_fn = getattr(_THREAD_LOCAL, "detector_create_fn", None)
    rec = getattr(_THREAD_LOCAL, "recognizer", None)
    rec_path = getattr(_THREAD_LOCAL, "recognizer_path", None)
    rec_fn = getattr(_THREAD_LOCAL, "recognizer_create_fn", None)

    if (
        det is None
        or det_path != str(detector_path)
        or det_fn is not cv2.FaceDetectorYN.create
    ):
        det = cv2.FaceDetectorYN.create(
            str(detector_path),
            "",
            (w, h),
            settings.face_detection_score_threshold,
            settings.face_detection_nms_threshold,
            5000,
        )
        _THREAD_LOCAL.detector = det
        _THREAD_LOCAL.detector_path = str(detector_path)
        _THREAD_LOCAL.detector_create_fn = cv2.FaceDetectorYN.create

    if (
        rec is None
        or rec_path != str(recognizer_path)
        or rec_fn is not cv2.FaceRecognizerSF.create
    ):
        rec = cv2.FaceRecognizerSF.create(str(recognizer_path), "")
        _THREAD_LOCAL.recognizer = rec
        _THREAD_LOCAL.recognizer_path = str(recognizer_path)
        _THREAD_LOCAL.recognizer_create_fn = cv2.FaceRecognizerSF.create

    return det, rec


class FaceModelError(RuntimeError):
    """Raised when face detection/recognition models cannot be loaded or are misconfigured."""


@dataclass
class DetectedFaceResult:
    bbox_x: int
    bbox_y: int
    bbox_w: int
    bbox_h: int
    confidence: float
    blur_score: float
    quality_passed: bool
    quality_reason: str
    orientation_deg: int
    model_name: str
    embedding: list[float]
    query_variants: list[list[float]] = field(default_factory=list)


def _download_model_if_needed(dest_path: Path, url: str) -> None:
    if dest_path.exists() and dest_path.stat().st_size > 0:
        return

    settings = get_settings()
    if not settings.face_auto_download_models:
        raise FaceModelError(
            f"Face model not found at {dest_path} and FACE_AUTO_DOWNLOAD_MODELS is disabled."
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(".tmp")
    try:
        with httpx.Client(follow_redirects=True, timeout=120.0) as client:
            with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    raise FaceModelError(
                        f"Failed to download model from {url} (HTTP {resp.status_code})"
                    )
                with tmp_path.open("wb") as handle:
                    for chunk in resp.iter_bytes(chunk_size=65_536):
                        if chunk:
                            handle.write(chunk)
        tmp_path.replace(dest_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def resolve_model_paths() -> tuple[Path, Path]:
    """Resolve configurable detector and recognizer ONNX model paths."""
    settings = get_settings()
    if settings.face_detector_backend.lower() != "yunet":
        raise FaceModelError(
            f"Unsupported FACE_DETECTOR_BACKEND: {settings.face_detector_backend}"
        )
    if settings.face_recognizer_backend.lower() != "sface":
        raise FaceModelError(
            f"Unsupported FACE_RECOGNIZER_BACKEND: {settings.face_recognizer_backend}"
        )

    models_dir = Path(settings.face_models_dir)
    detector_path = (
        Path(settings.face_detector_model_path)
        if settings.face_detector_model_path
        else models_dir / YUNET_MODEL_FILENAME
    )
    recognizer_path = (
        Path(settings.face_recognizer_model_path)
        if settings.face_recognizer_model_path
        else models_dir / SFACE_MODEL_FILENAME
    )

    with _MODEL_LOCK:
        _download_model_if_needed(detector_path, YUNET_MODEL_URL)
        _download_model_if_needed(recognizer_path, SFACE_MODEL_URL)

    return detector_path, recognizer_path


def load_and_preprocess_image(
    image_path: Path, max_dim: int = 1600, apply_clahe: bool = True
) -> tuple[np.ndarray, float]:
    """Load an image with EXIF orientation fix, resize for inference, and optionally normalize contrast."""
    try:
        with Image.open(image_path) as pil_img:
            transposed = ImageOps.exif_transpose(pil_img)
            rgb = transposed.convert("RGB")
            bgr = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
    except Exception:
        bgr = cv2.imread(str(image_path))

    if bgr is None or bgr.size == 0:
        raise ValueError(f"Could not decode image: {image_path}")

    height, width = bgr.shape[:2]
    scale = min(1.0, max_dim / float(max(height, width)))
    if scale < 1.0:
        new_w = max(1, int(round(width * scale)))
        new_h = max(1, int(round(height * scale)))
        bgr = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)

    if not apply_clahe:
        return bgr, scale

    # Mild CLAHE luminance normalization for low-light / low-contrast wedding photos
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    y_chan, cr_chan, cb_chan = cv2.split(ycrcb)
    clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
    y_norm = clahe.apply(y_chan)
    enhanced = cv2.cvtColor(cv2.merge((y_norm, cr_chan, cb_chan)), cv2.COLOR_YCrCb2BGR)
    return enhanced, scale


def compute_blur_score(bgr_crop: np.ndarray) -> float:
    """Compute Laplacian variance blur metric (higher = sharper)."""
    if bgr_crop is None or bgr_crop.size == 0:
        return 0.0
    gray = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _rotate_image(bgr: np.ndarray, angle_deg: int) -> np.ndarray:
    if angle_deg == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if angle_deg == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if angle_deg == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def _normalized_feature(recognizer, img_bgr: np.ndarray, face_row) -> list[float]:
    aligned = recognizer.alignCrop(img_bgr, face_row)
    feat = recognizer.feature(aligned).flatten().astype(np.float32)
    norm = float(np.linalg.norm(feat))
    if norm > 0.0:
        feat = feat / norm
    return feat.tolist()


def extract_faces_and_embeddings(
    image_path: Path, include_query_variants: bool = False
) -> list[DetectedFaceResult]:
    """Detect multiple faces, handle rotated/blurry photos, align, and generate embeddings."""
    settings = get_settings()
    detector_path, recognizer_path = resolve_model_paths()

    bgr, scale = load_and_preprocess_image(image_path, apply_clahe=True)
    raw_bgr = None
    if include_query_variants:
        raw_bgr, _ = load_and_preprocess_image(image_path, apply_clahe=False)

    detector, recognizer = _get_thread_models(
        detector_path, recognizer_path, bgr.shape[1], bgr.shape[0]
    )

    chosen_deg = 0
    oriented_bgr = bgr
    faces = None

    for deg in (0, 90, 180, 270):
        candidate = _rotate_image(bgr, deg)
        detector.setInputSize((candidate.shape[1], candidate.shape[0]))
        _, detected = detector.detect(candidate)
        if detected is not None and len(detected) > 0:
            faces = detected
            oriented_bgr = candidate
            chosen_deg = deg
            break

    if faces is None or len(faces) == 0:
        return []

    raw_oriented = _rotate_image(raw_bgr, chosen_deg) if raw_bgr is not None else None
    flipped_raw = cv2.flip(raw_oriented, 1) if raw_oriented is not None else None
    flipped_faces = None
    if flipped_raw is not None:
        detector.setInputSize((flipped_raw.shape[1], flipped_raw.shape[0]))
        _, flipped_faces = detector.detect(flipped_raw)

    model_label = f"{settings.face_detector_backend}+{settings.face_recognizer_backend}"
    results: list[DetectedFaceResult] = []

    for face_row in faces:
        x, y, w, h = [float(v) for v in face_row[:4]]
        confidence = float(face_row[14])

        # Align & crop using YuNet 5-point landmarks via SFace alignCrop
        aligned = recognizer.alignCrop(oriented_bgr, face_row)
        blur_score = compute_blur_score(aligned)

        orig_x = max(0, int(round(x / scale)))
        orig_y = max(0, int(round(y / scale)))
        orig_w = max(1, int(round(w / scale)))
        orig_h = max(1, int(round(h / scale)))

        if orig_w < settings.face_min_size_px or orig_h < settings.face_min_size_px:
            quality_passed = False
            quality_reason = "face_too_small"
        elif blur_score < settings.face_min_laplacian_var:
            quality_passed = False
            quality_reason = "blurry"
        else:
            quality_passed = True
            quality_reason = "ok"

        raw_feature = recognizer.feature(aligned).flatten().astype(np.float32)
        norm = float(np.linalg.norm(raw_feature))
        if norm > 0.0:
            raw_feature = raw_feature / norm

        variants: list[list[float]] = []
        if include_query_variants and raw_oriented is not None:
            variants.append(_normalized_feature(recognizer, raw_oriented, face_row))
            if flipped_raw is not None and flipped_faces is not None and len(flipped_faces) > 0:
                mirrored_cx = float(flipped_raw.shape[1]) - (x + w / 2.0)
                mirrored_cy = y + h / 2.0
                best_flip = min(
                    flipped_faces,
                    key=lambda fr: (float(fr[0]) + float(fr[2]) / 2.0 - mirrored_cx) ** 2
                    + (float(fr[1]) + float(fr[3]) / 2.0 - mirrored_cy) ** 2,
                )
                variants.append(_normalized_feature(recognizer, flipped_raw, best_flip))

        results.append(
            DetectedFaceResult(
                bbox_x=orig_x,
                bbox_y=orig_y,
                bbox_w=orig_w,
                bbox_h=orig_h,
                confidence=confidence,
                blur_score=blur_score,
                quality_passed=quality_passed,
                quality_reason=quality_reason,
                orientation_deg=chosen_deg,
                model_name=model_label,
                embedding=raw_feature.tolist(),
                query_variants=variants,
            )
        )

    return results


def _mean_vertical_edge(gray_roi: np.ndarray) -> float:
    """Compute mean absolute vertical-gradient edge strength (horizontal facial lines)."""
    if gray_roi.size == 0:
        return 0.0
    return float(np.mean(np.abs(cv2.Sobel(gray_roi, cv2.CV_32F, 0, 1, ksize=3))))


def check_face_alignment(image_bytes: bytes) -> dict[str, str | int | bool]:
    """Fast check on a small preview frame to verify an unobstructed face is aligned in the circle."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        return {"aligned": False, "faces_detected": 0, "reason": "invalid_frame"}

    h, w = bgr.shape[:2]
    detector_path, recognizer_path = resolve_model_paths()
    detector, recognizer = _get_thread_models(detector_path, recognizer_path, w, h)
    detector.setInputSize((w, h))
    _, faces = detector.detect(bgr)

    if faces is None or len(faces) == 0:
        return {"aligned": False, "faces_detected": 0, "reason": "no_face"}

    if len(faces) > 1:
        return {"aligned": False, "faces_detected": len(faces), "reason": "multiple_faces"}

    face_row = faces[0]
    fx, fy, fw, fh = [float(v) for v in face_row[:4]]
    re_x, re_y, le_x, le_y, nt_x, nt_y, rm_x, rm_y, lm_x, lm_y = [
        float(v) for v in face_row[4:14]
    ]
    confidence = float(face_row[14])

    cx = (fx + fw / 2.0) / float(w)
    cy = (fy + fh / 2.0) / float(h)
    width_ratio = fw / float(w)

    if width_ratio < 0.20:
        return {"aligned": False, "faces_detected": 1, "reason": "move_closer"}
    if width_ratio > 0.85:
        return {"aligned": False, "faces_detected": 1, "reason": "move_back"}
    if not (0.28 <= cx <= 0.72 and 0.22 <= cy <= 0.78):
        return {"aligned": False, "faces_detected": 1, "reason": "center_face"}

    # Ensure all 5 key facial landmarks stay inside the circular guide
    for lx, ly in ((re_x, re_y), (le_x, le_y), (nt_x, nt_y), (rm_x, rm_y), (lm_x, lm_y)):
        dx = lx / float(w) - 0.5
        dy = ly / float(h) - 0.5
        if dx * dx + dy * dy > 0.46 * 0.46:
            return {"aligned": False, "faces_detected": 1, "reason": "center_face"}

    # Occlusion & partial-face geometry checks (hand over half face, eye, or mouth)
    if confidence < 0.90:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}

    aspect_ratio = fh / max(1.0, fw)
    if not (0.90 <= aspect_ratio <= 1.50):
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}

    eye_dist = le_x - re_x
    if eye_dist < 0.22 * fw or not (re_x < nt_x < le_x):
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}

    eye_tilt = abs(re_y - le_y) / max(1.0, eye_dist)
    nose_offset = abs(nt_x - (re_x + le_x) / 2.0) / max(1.0, fw)
    mouth_mid_y = (rm_y + lm_y) / 2.0
    if eye_tilt > 0.22 or nose_offset > 0.16 or mouth_mid_y <= nt_y:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}

    # Check canonical 112x112 aligned crop for bilateral eye and mouth feature visibility
    aligned = recognizer.alignCrop(bgr, face_row)
    gray_aligned = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    re_edge = _mean_vertical_edge(gray_aligned[38:60, 22:50])
    le_edge = _mean_vertical_edge(gray_aligned[38:60, 62:90])
    mo_edge = _mean_vertical_edge(gray_aligned[80:102, 34:78])
    lm_edge = _mean_vertical_edge(gray_aligned[80:102, 34:56])
    rm_edge = _mean_vertical_edge(gray_aligned[80:102, 56:78])

    max_eye_edge = max(re_edge, le_edge)
    min_eye_edge = min(re_edge, le_edge)
    if max_eye_edge <= 0.0 or min_eye_edge < 14.0:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}
    if (min_eye_edge / max_eye_edge) < 0.42:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}
    if mo_edge < 14.0 or (mo_edge / max_eye_edge) < 0.30:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}
    if (min(lm_edge, rm_edge) / max(1e-3, max(lm_edge, rm_edge))) < 0.35:
        return {"aligned": False, "faces_detected": 1, "reason": "face_covered"}

    x1 = max(0, int(fx))
    y1 = max(0, int(fy))
    x2 = min(w, int(fx + fw))
    y2 = min(h, int(fy + fh))
    blur = compute_blur_score(bgr[y1:y2, x1:x2])
    if blur < 18.0:
        return {"aligned": False, "faces_detected": 1, "reason": "blurry"}

    return {"aligned": True, "faces_detected": 1, "reason": "ok"}
