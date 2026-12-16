from collections.abc import Generator
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create database tables if they do not exist."""
    from app.db.base import Base
    import app.models.google_drive  # noqa: F401

    Base.metadata.create_all(bind=engine)


def check_postgres_health() -> tuple[bool, bool, str | None]:
    """Check PostgreSQL connectivity and whether pgvector extension is installed."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            ext_row = conn.execute(
                text("SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            ).scalar()
            return True, bool(ext_row), None
    except Exception as exc:
        return False, False, str(exc)
