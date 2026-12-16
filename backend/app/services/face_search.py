import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.google_drive import DriveImage, FaceEmbedding


def _format_match_row(face: FaceEmbedding, img: DriveImage, similarity: float) -> dict:
    return {
        "face_id": face.id,
        "similarity": round(float(similarity), 4),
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


def search_similar_faces(
    db: Session,
    connection_id: int,
    query_embedding: list[float],
    threshold: float | None = None,
    limit: int = 50,
    include_low_quality: bool = False,
) -> list[dict]:
    """Search pgvector embeddings restricted strictly to the authenticated user's connection_id."""
    settings = get_settings()
    min_similarity = threshold if threshold is not None else settings.face_similarity_threshold

    filters = [
        FaceEmbedding.connection_id == connection_id,
        DriveImage.connection_id == connection_id,
        DriveImage.is_deleted.is_(False),
    ]
    if not include_low_quality:
        filters.append(FaceEmbedding.quality_passed.is_(True))

    dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"

    if dialect_name == "postgresql":
        distance_expr = FaceEmbedding.embedding.cosine_distance(query_embedding)
        max_distance = 1.0 - min_similarity
        rows = db.execute(
            select(FaceEmbedding, DriveImage, (1.0 - distance_expr).label("similarity"))
            .join(DriveImage, FaceEmbedding.drive_image_id == DriveImage.id)
            .where(*filters, distance_expr <= max_distance)
            .order_by(distance_expr.asc())
            .limit(limit)
        ).all()
        return [_format_match_row(face, img, similarity) for face, img, similarity in rows]

    # Fallback for SQLite unit tests (still strictly scoped to connection_id)
    q_vec = np.asarray(query_embedding, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_vec))
    if q_norm > 0.0:
        q_vec = q_vec / q_norm

    rows = db.execute(
        select(FaceEmbedding, DriveImage)
        .join(DriveImage, FaceEmbedding.drive_image_id == DriveImage.id)
        .where(*filters)
    ).all()

    scored: list[tuple[float, FaceEmbedding, DriveImage]] = []
    for face, img in rows:
        emb = np.asarray(face.embedding, dtype=np.float32)
        emb_norm = float(np.linalg.norm(emb))
        if emb_norm == 0.0:
            continue
        sim = float(np.dot(q_vec, emb / emb_norm))
        if sim >= min_similarity:
            scored.append((sim, face, img))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [_format_match_row(face, img, sim) for sim, face, img in scored[:limit]]


def group_matches_by_photo(matches: list[dict]) -> list[dict]:
    """Group multiple matching faces from the same photograph and rank by best_similarity."""
    grouped: dict[int, dict] = {}

    for match in matches:
        img_id = match["drive_image_id"]
        face_entry = {
            "face_id": match["face_id"],
            "similarity": match["similarity"],
            "bbox": match["bbox"],
            "confidence": match["confidence"],
            "blur_score": match["blur_score"],
            "quality_passed": match["quality_passed"],
            "orientation_deg": match["orientation_deg"],
        }

        existing = grouped.get(img_id)
        if existing is None:
            grouped[img_id] = {
                "drive_image_id": img_id,
                "drive_file_id": match["drive_file_id"],
                "image_name": match["image_name"],
                "mime_type": match["mime_type"],
                "size_bytes": match["size_bytes"],
                "modified_time": match["modified_time"],
                "drive_source": match["drive_source"],
                "shared_drive_id": match["shared_drive_id"],
                "shared_drive_name": match["shared_drive_name"],
                "best_similarity": match["similarity"],
                "matching_faces": [face_entry],
            }
        else:
            existing["matching_faces"].append(face_entry)
            if match["similarity"] > existing["best_similarity"]:
                existing["best_similarity"] = match["similarity"]

    results = list(grouped.values())
    for item in results:
        item["matching_faces"].sort(key=lambda f: f["similarity"], reverse=True)
    results.sort(key=lambda item: item["best_similarity"], reverse=True)
    return results
