"""Initial FaceFinder AI schema with pgvector HNSW index.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
import pgvector.sqlalchemy
import sqlalchemy as sa

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "google_connections",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("google_sub", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("scopes", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("drive_change_page_token", sa.String(length=512), nullable=True),
        sa.Column("selfie_retention_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("store_search_history", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_google_connections_google_sub", "google_connections", ["google_sub"], unique=True)
    op.create_index("ix_google_connections_email", "google_connections", ["email"], unique=False)
    op.create_index("ix_google_connections_status", "google_connections", ["status"], unique=False)

    op.create_table(
        "drive_images",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("drive_file_id", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("md5_checksum", sa.String(length=64), nullable=True),
        sa.Column("sha256_checksum", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("modified_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("drive_source", sa.String(length=32), nullable=False),
        sa.Column("shared_drive_id", sa.String(length=255), nullable=True),
        sa.Column("shared_drive_name", sa.String(length=255), nullable=True),
        sa.Column("indexing_status", sa.String(length=32), nullable=False),
        sa.Column("local_sha256", sa.String(length=128), nullable=True),
        sa.Column("validated_mime_type", sa.String(length=128), nullable=True),
        sa.Column("validated_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("indexing_error", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("face_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("face_scan_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["connection_id"], ["google_connections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("connection_id", "drive_file_id", name="uq_connection_drive_file"),
    )
    op.create_index("ix_drive_images_connection_id", "drive_images", ["connection_id"], unique=False)
    op.create_index("ix_drive_images_drive_file_id", "drive_images", ["drive_file_id"], unique=False)
    op.create_index(
        "ix_drive_images_conn_status",
        "drive_images",
        ["connection_id", "is_deleted", "indexing_status"],
        unique=False,
    )
    op.create_index(
        "ix_drive_images_conn_sha256",
        "drive_images",
        ["connection_id", "local_sha256"],
        unique=False,
    )

    op.create_table(
        "indexing_jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column("total_files", sa.Integer(), nullable=False),
        sa.Column("processed_files", sa.Integer(), nullable=False),
        sa.Column("skipped_files", sa.Integer(), nullable=False),
        sa.Column("failed_files", sa.Integer(), nullable=False),
        sa.Column("deleted_files", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["connection_id"], ["google_connections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_indexing_jobs_connection_id", "indexing_jobs", ["connection_id"], unique=False)
    op.create_index("ix_indexing_jobs_status", "indexing_jobs", ["status"], unique=False)

    op.create_table(
        "face_embeddings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("drive_image_id", sa.Integer(), nullable=False),
        sa.Column("bbox_x", sa.Integer(), nullable=False),
        sa.Column("bbox_y", sa.Integer(), nullable=False),
        sa.Column("bbox_w", sa.Integer(), nullable=False),
        sa.Column("bbox_h", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("blur_score", sa.Float(), nullable=False),
        sa.Column("quality_passed", sa.Boolean(), nullable=False),
        sa.Column("quality_reason", sa.String(length=128), nullable=True),
        sa.Column("orientation_deg", sa.Integer(), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(dim=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["connection_id"], ["google_connections.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["drive_image_id"], ["drive_images.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_face_embeddings_connection_id", "face_embeddings", ["connection_id"], unique=False)
    op.create_index("ix_face_embeddings_drive_image_id", "face_embeddings", ["drive_image_id"], unique=False)
    op.create_index(
        "ix_face_embeddings_embedding_hnsw",
        "face_embeddings",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "search_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("connection_id", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("faces_detected", sa.Integer(), nullable=False),
        sa.Column("selected_face_index", sa.Integer(), nullable=False),
        sa.Column("similarity_threshold", sa.Float(), nullable=False),
        sa.Column("matched_photos_count", sa.Integer(), nullable=False),
        sa.Column("matched_faces_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["connection_id"], ["google_connections.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_search_history_connection_id", "search_history", ["connection_id"], unique=False)


def downgrade() -> None:
    op.drop_table("search_history")
    op.drop_table("face_embeddings")
    op.drop_table("indexing_jobs")
    op.drop_table("drive_images")
    op.drop_table("google_connections")
