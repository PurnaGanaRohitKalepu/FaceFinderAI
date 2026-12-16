"""Add shared_folder_configs and selfie_uploads for Supabase + Drive share link flow.

Revision ID: 0002_shared_folder_and_selfie_uploads
Revises: 0001_initial_schema
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_shared_folder_selfie"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "shared_folder_configs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("share_url", sa.Text(), nullable=False),
        sa.Column("folder_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_images", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("indexed_images", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_shared_folder_configs_folder_id", "shared_folder_configs", ["folder_id"])
    op.create_index("ix_shared_folder_configs_status", "shared_folder_configs", ["status"])

    op.create_table(
        "selfie_uploads",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("folder_config_id", sa.Integer(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=True),
        sa.Column("image_bytes", sa.LargeBinary(), nullable=True),
        sa.Column("matched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["folder_config_id"], ["shared_folder_configs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_selfie_uploads_folder_config_id", "selfie_uploads", ["folder_config_id"])

    op.alter_column("drive_images", "connection_id", existing_type=sa.Integer(), nullable=True)
    op.add_column("drive_images", sa.Column("folder_config_id", sa.Integer(), nullable=True))
    op.create_index("ix_drive_images_folder_config_id", "drive_images", ["folder_config_id"])
    op.create_foreign_key(
        "fk_drive_images_folder_config",
        "drive_images",
        "shared_folder_configs",
        ["folder_config_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.alter_column("face_embeddings", "connection_id", existing_type=sa.Integer(), nullable=True)
    op.add_column("face_embeddings", sa.Column("folder_config_id", sa.Integer(), nullable=True))
    op.create_index("ix_face_embeddings_folder_config_id", "face_embeddings", ["folder_config_id"])
    op.create_foreign_key(
        "fk_face_embeddings_folder_config",
        "face_embeddings",
        "shared_folder_configs",
        ["folder_config_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_face_embeddings_folder_config", "face_embeddings", type_="foreignkey")
    op.drop_index("ix_face_embeddings_folder_config_id", table_name="face_embeddings")
    op.drop_column("face_embeddings", "folder_config_id")
    op.alter_column("face_embeddings", "connection_id", existing_type=sa.Integer(), nullable=False)

    op.drop_constraint("fk_drive_images_folder_config", "drive_images", type_="foreignkey")
    op.drop_index("ix_drive_images_folder_config_id", table_name="drive_images")
    op.drop_column("drive_images", "folder_config_id")
    op.alter_column("drive_images", "connection_id", existing_type=sa.Integer(), nullable=False)

    op.drop_table("selfie_uploads")
    op.drop_table("shared_folder_configs")
