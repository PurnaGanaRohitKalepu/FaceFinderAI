from pathlib import Path
import tempfile
import threading
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse
import httpx
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.auth import (
    ADMIN_SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_admin_session_token,
    ensure_default_admin,
    get_optional_admin,
    get_optional_connection,
    hash_password,
    require_admin_session,
    verify_csrf_origin,
    verify_password,
)
from app.core.config import get_settings
from app.core.rate_limit import rate_limit
from app.core.security import decrypt_token
from app.db.session import SessionLocal, get_db
from app.models.google_drive import (
    AdminUser,
    DriveImage,
    FaceEmbedding,
    GoogleConnection,
    SelfieUpload,
    SharedFolderConfig,
)
from app.services.face_pipeline import (
    FaceModelError,
    check_face_alignment,
    extract_faces_and_embeddings,
)
from app.services.google_drive import DRIVE_API_V3_BASE, DriveAPIError
from app.services.google_oauth import refresh_access_token
from app.services.selfie_search import (
    SelfieValidationError,
    cleanup_temp_selfie,
    generate_face_crop_previews,
    selection_store,
    validate_selfie_file,
)
from app.services import shared_folder as sf_service
from app.services.shared_folder import (
    save_selfie_to_supabase,
    search_folder_faces,
)

router = APIRouter(prefix="/api/v1", tags=["simple-drive-search"])


class DriveShareLinkRequest(BaseModel):
    share_url: str


class DriveShareLinkItem(BaseModel):
    id: int
    folder_id: str
    share_url: str
    status: str
    total_images: int = 0
    indexed_images: int = 0
    last_error: str | None = None


class DriveShareLinkResponse(BaseModel):
    connected: bool
    folder_id: str | None = None
    share_url: str | None = None
    status: str
    total_images: int = 0
    indexed_images: int = 0
    last_error: str | None = None
    links: list[DriveShareLinkItem] = []


class PublicSelectFaceRequest(BaseModel):
    selection_id: str
    face_index: int


class AdminLoginRequest(BaseModel):
    email: str
    password: str


class AdminCredentialsUpdateRequest(BaseModel):
    current_password: str
    new_email: str
    new_password: str | None = None


class AdminSessionResponse(BaseModel):
    authenticated: bool
    email: str | None = None
    access_token: str | None = None


def _set_admin_cookie(response: Response, admin: AdminUser) -> str:
    settings = get_settings()
    is_prod = settings.app_env == "production"
    token = create_admin_session_token(admin.id, admin.email)
    response.set_cookie(
        key=ADMIN_SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="none" if is_prod else "lax",
        secure=is_prod,
        path="/",
    )
    return token


def _clear_admin_cookie(response: Response) -> None:
    settings = get_settings()
    is_prod = settings.app_env == "production"
    response.delete_cookie(
        key=ADMIN_SESSION_COOKIE_NAME,
        httponly=True,
        samesite="none" if is_prod else "lax",
        secure=is_prod,
        path="/",
    )


@router.get("/admin/auth/me", response_model=AdminSessionResponse)
def admin_auth_me(
    admin: AdminUser | None = Depends(get_optional_admin),
    db: Session = Depends(get_db),
) -> AdminSessionResponse:
    """Return current admin session status (and seed default admin in DB if none exists)."""
    try:
        ensure_default_admin(db)
    except SQLAlchemyError:
        pass
    if admin is None:
        return AdminSessionResponse(authenticated=False, email=None)
    return AdminSessionResponse(authenticated=True, email=admin.email)


@router.post(
    "/admin/auth/login",
    response_model=AdminSessionResponse,
    dependencies=[Depends(verify_csrf_origin), Depends(rate_limit("admin_login", 15, 60))],
)
def admin_auth_login(
    payload: AdminLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AdminSessionResponse:
    """Authenticate admin using email + password stored in database."""
    try:
        ensure_default_admin(db)
        normalized_email = payload.email.strip().lower()
        admin = db.execute(
            select(AdminUser).where(AdminUser.email == normalized_email)
        ).scalar_one_or_none()
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error during login: {exc.__class__.__name__}",
        )

    if admin is None or not verify_password(payload.password, admin.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    token = _set_admin_cookie(response, admin)
    return AdminSessionResponse(authenticated=True, email=admin.email, access_token=token)


@router.post(
    "/admin/auth/logout",
    response_model=AdminSessionResponse,
    dependencies=[Depends(verify_csrf_origin)],
)
def admin_auth_logout(response: Response) -> AdminSessionResponse:
    """Clear the admin session cookie."""
    _clear_admin_cookie(response)
    return AdminSessionResponse(authenticated=False, email=None)


@router.put(
    "/admin/auth/credentials",
    response_model=AdminSessionResponse,
    dependencies=[Depends(verify_csrf_origin)],
)
def admin_update_credentials(
    payload: AdminCredentialsUpdateRequest,
    response: Response,
    admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
) -> AdminSessionResponse:
    """Update the admin email and/or password in PostgreSQL."""
    if not verify_password(payload.current_password, admin.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )

    new_email = payload.new_email.strip().lower()
    if "@" not in new_email or len(new_email) < 5 or len(new_email) > 320:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    new_password = (payload.new_password or "").strip()
    if new_password and len(new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 6 characters.",
        )

    conflict = db.execute(
        select(AdminUser).where(AdminUser.email == new_email, AdminUser.id != admin.id)
    ).scalar_one_or_none()
    if conflict is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another admin user already uses that email.",
        )

    admin.email = new_email
    if new_password:
        admin.password_hash = hash_password(new_password)
    db.commit()
    db.refresh(admin)

    token = _set_admin_cookie(response, admin)
    return AdminSessionResponse(authenticated=True, email=admin.email, access_token=token)


def _get_active_folders(db: Session) -> list[SharedFolderConfig]:
    return list(
        db.execute(select(SharedFolderConfig).order_by(SharedFolderConfig.id.asc()))
        .scalars()
        .all()
    )


def _get_folder_by_folder_id(db: Session, folder_id: str) -> SharedFolderConfig | None:
    return db.execute(
        select(SharedFolderConfig)
        .where(SharedFolderConfig.folder_id == folder_id)
        .order_by(SharedFolderConfig.id.desc())
        .limit(1)
    ).scalar_one_or_none()


def _build_drive_links_response(
    db: Session,
    primary: SharedFolderConfig | None = None,
) -> DriveShareLinkResponse:
    cfgs = _get_active_folders(db)
    if not cfgs:
        return DriveShareLinkResponse(connected=False, status="not_configured", links=[])

    focus = primary or cfgs[-1]
    any_ready = any(c.status == "ready" for c in cfgs)
    any_indexing = any(c.status == "indexing" for c in cfgs)
    overall_status = (
        focus.status
        if primary is not None
        else ("indexing" if any_indexing else ("ready" if any_ready else focus.status))
    )
    last_err = (
        focus.last_error
        if primary is not None
        else next((c.last_error for c in reversed(cfgs) if c.last_error), None)
    )
    return DriveShareLinkResponse(
        connected=any_ready,
        folder_id=focus.folder_id,
        share_url=focus.share_url,
        status=overall_status,
        total_images=sum(c.total_images for c in cfgs),
        indexed_images=sum(c.indexed_images for c in cfgs),
        last_error=last_err,
        links=[
            DriveShareLinkItem(
                id=c.id,
                folder_id=c.folder_id,
                share_url=c.share_url,
                status=c.status,
                total_images=c.total_images,
                indexed_images=c.indexed_images,
                last_error=c.last_error,
            )
            for c in cfgs
        ],
    )


def _get_optional_access_token(connection: GoogleConnection | None) -> str | None:
    if connection and connection.encrypted_refresh_token:
        try:
            rt = decrypt_token(connection.encrypted_refresh_token)
            return refresh_access_token(rt)
        except Exception:
            return None
    return None


@router.get("/admin/drive-link", response_model=DriveShareLinkResponse)
def get_admin_drive_link(
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
) -> DriveShareLinkResponse:
    """Return all connected Google Drive share links and aggregate indexing status."""
    try:
        return _build_drive_links_response(db)
    except SQLAlchemyError as exc:
        return DriveShareLinkResponse(
            connected=False,
            status="error",
            last_error=f"Database error: {exc.__class__.__name__}. Ensure PostgreSQL is running and migrations are applied.",
        )


@router.get("/admin/drive-images")
def get_admin_drive_images(
    limit: int = Query(default=48, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    link_id: int | None = Query(default=None),
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
):
    """Return images stored across all connected Google Drive share links (or a specific link)."""
    try:
        cfgs = _get_active_folders(db)
        if not cfgs:
            return {"total": 0, "items": []}
        folder_ids = [link_id] if link_id is not None else [c.id for c in cfgs]

        total = (
            db.execute(
                select(func.count(DriveImage.id)).where(
                    DriveImage.folder_config_id.in_(folder_ids),
                    DriveImage.is_deleted.is_(False),
                )
            ).scalar()
            or 0
        )
        rows = (
            db.execute(
                select(DriveImage)
                .where(
                    DriveImage.folder_config_id.in_(folder_ids),
                    DriveImage.is_deleted.is_(False),
                )
                .order_by(DriveImage.id.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return {
            "total": total,
            "items": [
                {
                    "id": r.id,
                    "folder_config_id": r.folder_config_id,
                    "drive_file_id": r.drive_file_id,
                    "name": r.name,
                    "mime_type": r.mime_type,
                    "indexing_status": r.indexing_status,
                    "face_count": r.face_count,
                }
                for r in rows
            ],
        }
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error: {exc.__class__.__name__}",
        )


@router.get("/admin/selfies")
def get_admin_selfies(
    limit: int = Query(default=48, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
):
    """Return user selfie images stored in Supabase."""
    try:
        total = db.execute(select(func.count(SelfieUpload.id))).scalar() or 0
        rows = (
            db.execute(
                select(SelfieUpload)
                .order_by(SelfieUpload.id.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return {
            "total": total,
            "items": [
                {
                    "id": r.id,
                    "filename": r.filename,
                    "mime_type": r.mime_type,
                    "size_bytes": r.size_bytes,
                    "matched_count": r.matched_count,
                    "storage_path": r.storage_path,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error: {exc.__class__.__name__}",
        )


@router.get("/admin/selfies/{selfie_id}/content")
def get_admin_selfie_content(
    selfie_id: int,
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
):
    """Stream or serve a stored selfie image from Supabase Storage or PostgreSQL."""
    selfie = db.execute(
        select(SelfieUpload).where(SelfieUpload.id == selfie_id)
    ).scalar_one_or_none()
    if selfie is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selfie not found")

    if selfie.image_bytes:
        return Response(content=selfie.image_bytes, media_type=selfie.mime_type)

    settings = get_settings()
    if selfie.storage_path and settings.supabase_url and settings.supabase_service_role_key:
        encoded_path = "/".join(quote(p, safe="") for p in selfie.storage_path.split("/"))
        obj_url = f"{settings.supabase_url.rstrip('/')}/storage/v1/object/{encoded_path}"
        with httpx.Client(timeout=20.0) as client:
            resp = client.get(
                obj_url,
                headers={
                    "Authorization": f"Bearer {settings.supabase_service_role_key}",
                    "apikey": settings.supabase_service_role_key,
                },
            )
        if resp.status_code == 200:
            return Response(content=resp.content, media_type=selfie.mime_type)

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selfie image data missing")


@router.delete("/admin/selfies/{selfie_id}", dependencies=[Depends(verify_csrf_origin)])
def delete_admin_selfie(
    selfie_id: int,
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
) -> dict[str, int | bool]:
    """Delete a selfie from Supabase Storage (if present) and the selfie_uploads DB table."""
    selfie = db.execute(
        select(SelfieUpload).where(SelfieUpload.id == selfie_id)
    ).scalar_one_or_none()
    if selfie is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selfie not found")

    sf_service.delete_supabase_storage_object(selfie.storage_path)

    db.delete(selfie)
    db.commit()
    return {"deleted": True, "id": selfie_id}


def _run_background_folder_index(
    share_url: str,
    access_token: str | None,
    prefetched_items: list[dict],
) -> None:
    with SessionLocal() as bg_db:
        try:
            sf_service.sync_and_index_shared_folder(
                db=bg_db,
                share_url=share_url,
                access_token=access_token,
                prefetched_items=prefetched_items,
            )
        except Exception:
            pass


@router.post(
    "/admin/drive-link",
    response_model=DriveShareLinkResponse,
    dependencies=[Depends(verify_csrf_origin), Depends(rate_limit("admin_link", 10, 60))],
)
def connect_admin_drive_link(
    payload: DriveShareLinkRequest,
    _admin: AdminUser = Depends(require_admin_session),
    connection: GoogleConnection | None = Depends(get_optional_connection),
    db: Session = Depends(get_db),
) -> DriveShareLinkResponse:
    """Admin endpoint: connect a Google Drive share link and start indexing its images."""
    access_token = _get_optional_access_token(connection)
    try:
        folder_id = sf_service.extract_folder_id(payload.share_url)
        items = sf_service.list_shared_folder_images(folder_id, access_token=access_token)

        # For small folders (<= 10 images), index synchronously so tests/small galleries finish immediately
        if len(items) <= 10:
            cfg = sf_service.sync_and_index_shared_folder(
                db=db,
                share_url=payload.share_url,
                access_token=access_token,
                prefetched_items=items,
            )
            return _build_drive_links_response(db, primary=cfg)

        cfg = _get_folder_by_folder_id(db, folder_id)
        if cfg is None:
            cfg = SharedFolderConfig(
                share_url=payload.share_url.strip(),
                folder_id=folder_id,
                status="indexing",
                total_images=len(items),
                indexed_images=0,
            )
            db.add(cfg)
        else:
            cfg.share_url = payload.share_url.strip()
            cfg.status = "indexing"
            cfg.total_images = len(items)
            cfg.indexed_images = min(cfg.indexed_images, len(items))
            cfg.last_error = None
        db.commit()
        db.refresh(cfg)

        threading.Thread(
            target=_run_background_folder_index,
            args=(payload.share_url, access_token, items),
            daemon=True,
        ).start()

        return _build_drive_links_response(db, primary=cfg)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except DriveAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Database is not connected ({exc.__class__.__name__}). "
                "Set DATABASE_URL in .env to your Supabase PostgreSQL URI and run 'alembic upgrade head'."
            ),
        )


def _run_background_refresh(access_token: str | None, folder_config_id: int) -> None:
    with SessionLocal() as bg_db:
        try:
            bg_cfg = bg_db.execute(
                select(SharedFolderConfig).where(SharedFolderConfig.id == folder_config_id)
            ).scalar_one_or_none()
            if bg_cfg is None:
                return
            updated_cfg, all_items, needs_bg = sf_service.sync_incremental_folder_updates(
                db=bg_db,
                config=bg_cfg,
                access_token=access_token,
                max_inline=15,
                min_interval_seconds=0.0,
            )
            if needs_bg and all_items:
                sf_service.sync_and_index_shared_folder(
                    db=bg_db,
                    share_url=updated_cfg.share_url,
                    access_token=access_token,
                    prefetched_items=all_items,
                )
        except Exception:
            pass


def _folder_existing_count(db: Session, folder_config_id: int) -> int:
    return (
        db.execute(
            select(func.count(DriveImage.id)).where(DriveImage.folder_config_id == folder_config_id)
        ).scalar()
        or 0
    )


def _auto_sync_before_search(
    db: Session,
    cfg: SharedFolderConfig,
    access_token: str | None = None,
) -> SharedFolderConfig:
    """Best-effort incremental Drive sync before running a selfie search so new uploads appear."""
    if cfg.status == "indexing":
        return cfg
    try:
        # Large galleries (> 50 existing photos) sync asynchronously so selfie search never hits 30s proxy timeouts.
        if _folder_existing_count(db, cfg.id) > 50:
            import time

            now = time.monotonic()
            with sf_service._SYNC_CHECK_LOCK:
                last = sf_service._LAST_AUTO_SYNC_BY_FOLDER.get(cfg.id, 0.0)
                if now - last >= 30.0:
                    sf_service._LAST_AUTO_SYNC_BY_FOLDER[cfg.id] = now
                    threading.Thread(
                        target=_run_background_refresh,
                        args=(access_token, cfg.id),
                        daemon=True,
                    ).start()
            return cfg

        updated_cfg, all_items, needs_bg = sf_service.sync_incremental_folder_updates(
            db=db,
            config=cfg,
            access_token=access_token,
            max_inline=15,
            min_interval_seconds=10.0,
        )
        if needs_bg and all_items:
            threading.Thread(
                target=_run_background_folder_index,
                args=(updated_cfg.share_url, access_token, all_items),
                daemon=True,
            ).start()
        return updated_cfg
    except Exception:
        return cfg


def _auto_sync_before_search_all(
    db: Session,
    cfgs: list[SharedFolderConfig],
    access_token: str | None = None,
) -> list[SharedFolderConfig]:
    return [_auto_sync_before_search(db, cfg, access_token=access_token) for cfg in cfgs]


@router.post(
    "/admin/drive-link/refresh",
    response_model=DriveShareLinkResponse,
    dependencies=[Depends(verify_csrf_origin), Depends(rate_limit("admin_link", 15, 60))],
)
def refresh_admin_drive_link(
    link_id: int | None = Query(default=None),
    _admin: AdminUser = Depends(require_admin_session),
    connection: GoogleConnection | None = Depends(get_optional_connection),
    db: Session = Depends(get_db),
) -> DriveShareLinkResponse:
    """Admin endpoint: re-scan one or all connected Drive folders for newly added or modified images."""
    if link_id is not None:
        single = db.execute(
            select(SharedFolderConfig).where(SharedFolderConfig.id == link_id)
        ).scalar_one_or_none()
        if single is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Drive share link not found.",
            )
        targets = [single]
    else:
        targets = _get_active_folders(db)
        if not targets:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No Google Drive share link is connected yet.",
            )

    access_token = _get_optional_access_token(connection)
    primary: SharedFolderConfig | None = targets[0] if link_id is not None else None
    try:
        for cfg in targets:
            if cfg.status == "indexing":
                continue
            # Large folders (> 50 images) run Drive scan + indexing in background so proxies never time out.
            if _folder_existing_count(db, cfg.id) > 50:
                cfg.status = "indexing"
                cfg.last_error = None
                db.commit()
                db.refresh(cfg)
                threading.Thread(
                    target=_run_background_refresh,
                    args=(access_token, cfg.id),
                    daemon=True,
                ).start()
                continue

            updated_cfg, all_items, needs_bg = sf_service.sync_incremental_folder_updates(
                db=db,
                config=cfg,
                access_token=access_token,
                max_inline=15,
                min_interval_seconds=0.0,
            )
            if primary is not None:
                primary = updated_cfg
            if needs_bg and all_items:
                threading.Thread(
                    target=_run_background_folder_index,
                    args=(updated_cfg.share_url, access_token, all_items),
                    daemon=True,
                ).start()
        return _build_drive_links_response(db, primary=primary)
    except DriveAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error while refreshing Drive folder: {exc.__class__.__name__}",
        )


@router.delete(
    "/admin/drive-link",
    response_model=DriveShareLinkResponse,
    dependencies=[Depends(verify_csrf_origin)],
)
def delete_admin_drive_link(
    link_id: int | None = Query(default=None),
    _admin: AdminUser = Depends(require_admin_session),
    db: Session = Depends(get_db),
) -> DriveShareLinkResponse:
    """Delete one connected Google Drive share link (by link_id) or all links."""
    try:
        if link_id is not None:
            cfg = db.execute(
                select(SharedFolderConfig).where(SharedFolderConfig.id == link_id)
            ).scalar_one_or_none()
            if cfg is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Drive share link not found.",
                )
            db.execute(delete(FaceEmbedding).where(FaceEmbedding.folder_config_id == link_id))
            db.execute(delete(DriveImage).where(DriveImage.folder_config_id == link_id))
            db.execute(
                update(SelfieUpload)
                .where(SelfieUpload.folder_config_id == link_id)
                .values(folder_config_id=None)
            )
            db.delete(cfg)
        else:
            db.execute(delete(FaceEmbedding))
            db.execute(delete(DriveImage))
            db.execute(update(SelfieUpload).values(folder_config_id=None))
            db.execute(delete(SharedFolderConfig))
        db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error while deleting Drive link: {exc.__class__.__name__}",
        )
    return _build_drive_links_response(db)


@router.post(
    "/public/selfie-search",
    dependencies=[Depends(verify_csrf_origin), Depends(rate_limit("public_selfie", 20, 60))],
)
async def public_selfie_search(
    file: UploadFile = File(...),
    connection: GoogleConnection | None = Depends(get_optional_connection),
    db: Session = Depends(get_db),
):
    """User endpoint: store selfie in Supabase, match against all connected Drive folders, return photos."""
    try:
        cfgs = [c for c in _get_active_folders(db) if c.status != "error"]
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error checking Drive folder: {exc.__class__.__name__}",
        )
    if not cfgs:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No Google Drive share link is connected yet. Ask the admin to connect a folder.",
        )
    if all(c.status == "indexing" for c in cfgs) and sum(c.indexed_images for c in cfgs) == 0:
        total_found = sum(c.total_images for c in cfgs)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Gallery is starting to index ({total_found} images found). Please try again in a few seconds.",
        )

    settings = get_settings()
    tmp = tempfile.NamedTemporaryFile(delete=False, prefix="selfie_", suffix=".img")
    tmp_path = Path(tmp.name)
    tmp.close()

    try:
        chunks: list[bytes] = []
        total_bytes = 0
        with tmp_path.open("wb") as handle:
            while True:
                chunk = await file.read(65_536)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > settings.max_selfie_size_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="Selfie exceeds maximum allowed size.",
                    )
                handle.write(chunk)
                chunks.append(chunk)

        detected_mime = validate_selfie_file(tmp_path, settings.max_selfie_size_bytes)
        raw_bytes = b"".join(chunks)

        # Store selfie in Supabase (Storage bucket if configured + Postgres selfie_uploads)
        selfie_record = save_selfie_to_supabase(
            db=db,
            folder_config_id=cfgs[0].id,
            filename=file.filename or "selfie.jpg",
            mime_type=detected_mime,
            raw_bytes=raw_bytes,
        )

        try:
            detected = extract_faces_and_embeddings(tmp_path, include_query_variants=True)
        except TypeError:
            detected = extract_faces_and_embeddings(tmp_path)
        if not detected:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="No face detected in your selfie. Please take a clearer photo.",
            )

        if len(detected) > 1:
            previews = generate_face_crop_previews(tmp_path, detected)
            selection_id = selection_store.put(
                connection_id=0,  # public folder scope
                source_type=f"selfie:{selfie_record.id}",
                faces=detected,
                ttl_seconds=settings.selfie_selection_ttl_seconds,
            )
            return {
                "status": "select_face",
                "faces_detected": len(detected),
                "selection_id": selection_id,
                "selectable_faces": [
                    {
                        "index": i,
                        "confidence": round(f.confidence, 4),
                        "quality_reason": f.quality_reason,
                        "crop_data_url": previews[i],
                    }
                    for i, f in enumerate(detected)
                ],
                "results": [],
            }

        cfgs = _auto_sync_before_search_all(
            db, cfgs, access_token=_get_optional_access_token(connection)
        )
        results = search_folder_faces(
            db=db,
            folder_config_id=[c.id for c in cfgs],
            query_embedding=detected[0].embedding,
            query_embeddings=detected[0].query_variants,
        )
        selfie_record.matched_count = len(results)
        db.commit()

        return {
            "status": "completed",
            "faces_detected": 1,
            "selfie_id": selfie_record.id,
            "folder_status": "indexing" if any(c.status == "indexing" for c in cfgs) else "ready",
            "indexed_images": sum(c.indexed_images for c in cfgs),
            "total_images": sum(c.total_images for c in cfgs),
            "results": results,
        }
    except SelfieValidationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FaceModelError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error during selfie search: {exc.__class__.__name__}",
        )
    finally:
        cleanup_temp_selfie(tmp_path)


@router.post("/public/selfie-search/select", dependencies=[Depends(verify_csrf_origin)])
def public_selfie_select(
    payload: PublicSelectFaceRequest,
    connection: GoogleConnection | None = Depends(get_optional_connection),
    db: Session = Depends(get_db),
):
    """Complete multi-face selfie search across all connected Google Drive folders."""
    try:
        cfgs = [c for c in _get_active_folders(db) if c.status != "error"]
        if not cfgs:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No Drive folder configured.")

        pending = selection_store.pop(payload.selection_id, connection_id=0)
        if pending is None or not (0 <= payload.face_index < len(pending.faces)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selection expired.")

        cfgs = _auto_sync_before_search_all(
            db, cfgs, access_token=_get_optional_access_token(connection)
        )
        chosen = pending.faces[payload.face_index]
        results = search_folder_faces(
            db=db,
            folder_config_id=[c.id for c in cfgs],
            query_embedding=chosen.embedding,
            query_embeddings=chosen.query_variants,
        )
        if pending.source_type.startswith("selfie:"):
            sid = int(pending.source_type.split(":", 1)[1])
            rec = db.execute(select(SelfieUpload).where(SelfieUpload.id == sid)).scalar_one_or_none()
            if rec is not None:
                rec.matched_count = len(results)
                db.commit()

        return {
            "status": "completed",
            "faces_detected": len(pending.faces),
            "results": results,
        }
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database error during face selection: {exc.__class__.__name__}",
        )


@router.post("/public/face-position")
async def public_check_face_position(file: UploadFile = File(...)):
    """Check whether the user's face is aligned inside the circular selfie frame."""
    raw = await file.read(1_048_577)
    if not raw or len(raw) > 1_048_576:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid frame size.")
    try:
        return check_face_alignment(raw)
    except FaceModelError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


@router.get("/public/images/{drive_image_id}/content")
def stream_public_folder_image(
    drive_image_id: int,
    download: bool = Query(default=False),
    connection: GoogleConnection | None = Depends(get_optional_connection),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Stream an image belonging to any admin-connected Drive share folder."""
    folder_ids = [c.id for c in _get_active_folders(db)]
    if not folder_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Drive folder configured.")

    image = db.execute(
        select(DriveImage).where(
            DriveImage.id == drive_image_id,
            DriveImage.folder_config_id.in_(folder_ids),
            DriveImage.is_deleted.is_(False),
        )
    ).scalar_one_or_none()
    if image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")

    settings = get_settings()
    access_token = _get_optional_access_token(connection)
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
    params: dict[str, str] = {"alt": "media", "supportsAllDrives": "true"}
    if not access_token:
        params["key"] = settings.google_api_key

    def _iter():
        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            if not download:
                meta = client.get(
                    f"{DRIVE_API_V3_BASE}/files/{image.drive_file_id}",
                    headers=headers,
                    params={
                        "fields": "thumbnailLink",
                        "supportsAllDrives": "true",
                        **({"key": settings.google_api_key} if not access_token else {}),
                    },
                )
                thumb = meta.json().get("thumbnailLink") if meta.status_code == 200 else None
                if thumb:
                    preview_url = thumb.replace("=s220", "=s1200")
                    with client.stream("GET", preview_url, headers=headers) as resp:
                        if resp.status_code == 200:
                            for chunk in resp.iter_bytes(chunk_size=65_536):
                                if chunk:
                                    yield chunk
                            return

            with client.stream(
                "GET",
                f"{DRIVE_API_V3_BASE}/files/{image.drive_file_id}",
                headers=headers,
                params=params,
            ) as resp:
                if resp.status_code != 200:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Drive returned HTTP {resp.status_code}",
                    )
                for chunk in resp.iter_bytes(chunk_size=65_536):
                    if chunk:
                        yield chunk

    disposition = "attachment" if download else "inline"
    safe_name = image.name.replace('"', "")
    return StreamingResponse(
        _iter(),
        media_type=image.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f'{disposition}; filename="{safe_name}"'},
    )
