from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ConnectionStatus(str, Enum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    REVOKED = "revoked"
    EXPIRED = "expired"


class DriveSource(str, Enum):
    MY_DRIVE = "my_drive"
    SHARED_DRIVE = "shared_drive"


class IndexingStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    SKIPPED = "skipped"
    FAILED = "failed"
    DELETED = "deleted"


class IndexingJobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class GoogleConnection(Base):
    """Stores an authorized Google account and its encrypted refresh token."""

    __tablename__ = "google_connections"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    google_sub: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(
        String(32), default=ConnectionStatus.CONNECTED.value, index=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    drive_change_page_token: Mapped[str | None] = mapped_column(String(512), nullable=True)
    selfie_retention_seconds: Mapped[int] = mapped_column(Integer, default=0)
    store_search_history: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    images: Mapped[list["DriveImage"]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )
    indexing_jobs: Mapped[list["IndexingJob"]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )


class DriveImage(Base):
    """Metadata and indexing state for a user-authorized image file in Google Drive."""

    __tablename__ = "drive_images"
    __table_args__ = (
        UniqueConstraint("connection_id", "drive_file_id", name="uq_connection_drive_file"),
        Index(
            "ix_drive_images_conn_status",
            "connection_id",
            "is_deleted",
            "indexing_status",
        ),
        Index("ix_drive_images_conn_sha256", "connection_id", "local_sha256"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("google_connections.id", ondelete="CASCADE"), nullable=True, index=True
    )
    folder_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("shared_folder_configs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    drive_file_id: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(512))
    mime_type: Mapped[str] = mapped_column(String(128), index=True)
    md5_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256_checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    modified_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    drive_source: Mapped[str] = mapped_column(String(32), index=True)
    shared_drive_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    shared_drive_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Indexing engine tracking fields
    indexing_status: Mapped[str] = mapped_column(
        String(32), default=IndexingStatus.PENDING.value, index=True
    )
    local_sha256: Mapped[str | None] = mapped_column(String(128), nullable=True)
    validated_mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    validated_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    indexing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Face detection summary
    face_count: Mapped[int] = mapped_column(Integer, default=0)
    face_scan_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    connection: Mapped["GoogleConnection"] = relationship(back_populates="images")
    faces: Mapped[list["FaceEmbedding"]] = relationship(
        back_populates="drive_image", cascade="all, delete-orphan"
    )


class FaceEmbedding(Base):
    """Stores detected face bounding box, quality metrics, and pgvector embedding."""

    __tablename__ = "face_embeddings"
    __table_args__ = (
        Index(
            "ix_face_embeddings_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("google_connections.id", ondelete="CASCADE"), nullable=True, index=True
    )
    folder_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("shared_folder_configs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    drive_image_id: Mapped[int] = mapped_column(
        ForeignKey("drive_images.id", ondelete="CASCADE"), index=True
    )
    bbox_x: Mapped[int] = mapped_column(Integer)
    bbox_y: Mapped[int] = mapped_column(Integer)
    bbox_w: Mapped[int] = mapped_column(Integer)
    bbox_h: Mapped[int] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float)
    blur_score: Mapped[float] = mapped_column(Float)
    quality_passed: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    quality_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    orientation_deg: Mapped[int] = mapped_column(Integer, default=0)
    model_name: Mapped[str] = mapped_column(String(64), default="yunet+sface")
    embedding: Mapped[list[float]] = mapped_column(Vector(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    drive_image: Mapped["DriveImage"] = relationship(back_populates="faces")


class SearchHistory(Base):
    """Stores selfie search audit history without retaining biometric embeddings or images."""

    __tablename__ = "search_history"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("google_connections.id", ondelete="CASCADE"), index=True
    )
    source_type: Mapped[str] = mapped_column(String(32), default="upload")  # upload | camera
    faces_detected: Mapped[int] = mapped_column(Integer, default=0)
    selected_face_index: Mapped[int] = mapped_column(Integer, default=0)
    similarity_threshold: Mapped[float] = mapped_column(Float)
    matched_photos_count: Mapped[int] = mapped_column(Integer, default=0)
    matched_faces_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="completed", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class SharedFolderConfig(Base):
    """Admin-configured Google Drive share link and folder indexing status."""

    __tablename__ = "shared_folder_configs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    share_url: Mapped[str] = mapped_column(Text)
    folder_id: Mapped[str] = mapped_column(String(255), index=True)
    status: Mapped[str] = mapped_column(String(32), default="ready", index=True)
    total_images: Mapped[int] = mapped_column(Integer, default=0)
    indexed_images: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class SelfieUpload(Base):
    """Stores user selfie image in Supabase (PostgreSQL + optional Storage bucket)."""

    __tablename__ = "selfie_uploads"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    folder_config_id: Mapped[int | None] = mapped_column(
        ForeignKey("shared_folder_configs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(128))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    image_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    matched_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IndexingJob(Base):
    """Tracks batch indexing runs, progress counters, and pause/resume state."""

    __tablename__ = "indexing_jobs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    connection_id: Mapped[int] = mapped_column(
        ForeignKey("google_connections.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(32), default="incremental")  # incremental | full
    status: Mapped[str] = mapped_column(
        String(32), default=IndexingJobStatus.PENDING.value, index=True
    )
    batch_size: Mapped[int] = mapped_column(Integer, default=10)
    total_files: Mapped[int] = mapped_column(Integer, default=0)
    processed_files: Mapped[int] = mapped_column(Integer, default=0)
    skipped_files: Mapped[int] = mapped_column(Integer, default=0)
    failed_files: Mapped[int] = mapped_column(Integer, default=0)
    deleted_files: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )

    connection: Mapped["GoogleConnection"] = relationship(back_populates="indexing_jobs")


class AdminUser(Base):
    """Database-backed admin credentials for managing Drive links and selfies."""

    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
