from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ENV = Path(__file__).resolve().parents[2] / ".env"
_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    app_name: str = "FaceFinder AI"
    app_env: str = "development"
    log_level: str = "info"
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.1

    database_url: str = "postgresql+psycopg://facefinder:facefinder_dev_password@localhost:5432/facefinder"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000"
    frontend_url: str = "http://localhost:3000"

    # Google OAuth 2.0 & API Key (Read-Only Drive scope)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"
    google_api_key: str = ""

    # Supabase Storage (optional; selfies also stored in Supabase Postgres selfie_uploads)
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "selfie-images"
    supabase_storage_folder: str = "selfie images"
    selfie_max_stored_images: int = 100
    selfie_prune_count: int = 10
    google_oauth_scopes: tuple[str, ...] = (
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/userinfo.email",
        "openid",
    )

    # Fernet symmetric encryption key for stored refresh tokens
    token_encryption_key: str = ""

    # Image Indexing Engine
    index_batch_size: int = 10
    max_image_size_bytes: int = 52_428_800  # 50 MB
    index_max_retries: int = 3

    # Face Detection & Recognition (YuNet MIT + SFace Apache-2.0)
    face_detector_backend: str = "yunet"
    face_recognizer_backend: str = "sface"
    face_models_dir: str = "./models_cache"
    face_detector_model_path: str = ""
    face_recognizer_model_path: str = ""
    face_embedding_dim: int = 128
    face_detection_score_threshold: float = 0.6
    face_detection_nms_threshold: float = 0.3
    face_min_size_px: int = 24
    face_min_laplacian_var: float = 35.0
    face_similarity_threshold: float = 0.363
    face_auto_download_models: bool = True
    face_extraction_enabled: bool = True

    # Selfie Search & Privacy Retention
    max_selfie_size_bytes: int = 15_728_640  # 15 MB
    selfie_retention_seconds: int = 0  # 0 = immediate deletion after processing
    selfie_selection_ttl_seconds: int = 300

    # Admin Authentication (seeded into admin_users only when no admin exists yet)
    default_admin_email: str = "admin@facefinder.local"
    default_admin_password: str = "Admin@12345"

    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV), str(_BACKEND_ENV), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        origins: list[str] = []
        seen: set[str] = set()
        candidates = [*self.cors_origins.split(","), self.frontend_url]
        for raw in candidates:
            cleaned = raw.strip().rstrip("/")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                origins.append(cleaned)
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
