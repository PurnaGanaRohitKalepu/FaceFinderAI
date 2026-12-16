from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.simple import router as simple_router
from app.core.config import get_settings
from app.core.logging import configure_logging, init_sentry, register_request_logging
from app.db.session import init_db

settings = get_settings()
configure_logging()
init_sentry()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        init_db()
    except Exception:
        # Allow app startup even when PostgreSQL is temporarily unavailable; /health reports status.
        pass
    try:
        import threading
        from sqlalchemy import select
        from app.core.auth import ensure_default_admin
        from app.db.session import SessionLocal
        from app.models.google_drive import SharedFolderConfig
        from app.services.shared_folder import sync_and_index_shared_folder

        with SessionLocal() as db:
            ensure_default_admin(db)
            indexing_cfgs = (
                db.execute(
                    select(SharedFolderConfig)
                    .where(SharedFolderConfig.status == "indexing")
                    .order_by(SharedFolderConfig.id.asc())
                )
                .scalars()
                .all()
            )
            for cfg in indexing_cfgs:
                threading.Thread(
                    target=_resume_folder_index,
                    args=(cfg.share_url,),
                    daemon=True,
                ).start()
    except Exception:
        pass
    yield


def _resume_folder_index(share_url: str) -> None:
    from app.db.session import SessionLocal
    from app.services.shared_folder import sync_and_index_shared_folder

    with SessionLocal() as bg_db:
        try:
            sync_and_index_shared_folder(db=bg_db, share_url=share_url)
        except Exception:
            pass


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="FaceFinder AI backend API",
    lifespan=lifespan,
)
register_request_logging(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(simple_router)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "status": "running",
        "health": "/health",
    }
