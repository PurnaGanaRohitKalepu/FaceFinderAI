import cv2
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.rate_limit import _fallback_limiter
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.google_drive import SelfieUpload
from app.services import face_pipeline
from app.services import shared_folder as sf_service


@pytest.fixture()
def db_session(monkeypatch):
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))
    monkeypatch.setenv("GOOGLE_API_KEY", "test-api-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "")
    monkeypatch.setenv("FACE_SIMILARITY_THRESHOLD", "0.5")
    get_settings.cache_clear()
    _fallback_limiter._buckets.clear()

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    session = TestingSessionLocal()

    def override_get_db():
        try:
            yield session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield session
    finally:
        client.cookies.clear()
        app.dependency_overrides.clear()
        session.close()
        Base.metadata.drop_all(bind=engine)
        _fallback_limiter._buckets.clear()
        get_settings.cache_clear()


client = TestClient(app)


def _make_jpeg_bytes() -> bytes:
    img = np.full((100, 100, 3), 200, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.tobytes()


def _login_default_admin() -> None:
    res = client.post(
        "/api/v1/admin/auth/login",
        json={"email": "admin@facefinder.local", "password": "Admin@12345"},
    )
    assert res.status_code == 200
    assert res.json()["authenticated"] is True


def test_extract_folder_id() -> None:
    assert (
        sf_service.extract_folder_id(
            "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp?usp=sharing"
        )
        == "1AbCdEfGhIjKlMnOp"
    )
    assert (
        sf_service.extract_folder_id("https://drive.google.com/open?id=9ZyXwVuTsRqPoNmL")
        == "9ZyXwVuTsRqPoNmL"
    )


def test_admin_drive_link_and_user_selfie_search_with_supabase_storage(
    db_session, monkeypatch
) -> None:
    monkeypatch.setattr(
        sf_service,
        "list_shared_folder_images",
        lambda folder_id, access_token=None: [
            {
                "id": "drive-img-1",
                "name": "bride_groom.jpg",
                "mimeType": "image/jpeg",
                "md5Checksum": "abc123",
                "size": "1024",
            },
            {
                "id": "drive-img-2",
                "name": "other_guest.jpg",
                "mimeType": "image/jpeg",
                "md5Checksum": "def456",
                "size": "1024",
            },
        ],
    )
    jpeg = _make_jpeg_bytes()
    monkeypatch.setattr(
        sf_service,
        "stream_shared_file",
        lambda file_id, dest_path, max_bytes, access_token=None, thumbnail_link=None: dest_path.write_bytes(file_id.encode("utf-8")) or len(file_id),
    )

    vec_user = [1.0, 0.0] + [0.0] * 126
    vec_other = [0.0, 1.0] + [0.0] * 126

    def fake_extract(path):
        marker = path.read_bytes()
        emb = vec_user if marker == b"drive-img-1" else vec_other
        return [
            face_pipeline.DetectedFaceResult(
                bbox_x=10,
                bbox_y=10,
                bbox_w=50,
                bbox_h=50,
                confidence=0.98,
                blur_score=100.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=emb,
            )
        ]

    monkeypatch.setattr(sf_service, "extract_faces_and_embeddings", fake_extract)

    # Admin logs in and pastes Google Drive share link
    _login_default_admin()
    admin_res = client.post(
        "/api/v1/admin/drive-link",
        json={"share_url": "https://drive.google.com/drive/folders/1WeddingFolderXYZ?usp=sharing"},
    )
    assert admin_res.status_code == 200
    admin_body = admin_res.json()
    assert admin_body["connected"] is True
    assert admin_body["folder_id"] == "1WeddingFolderXYZ"
    assert admin_body["indexed_images"] == 2

    # User takes/uploads a selfie on landing page
    monkeypatch.setattr(
        "app.api.simple.extract_faces_and_embeddings",
        lambda _p: [
            face_pipeline.DetectedFaceResult(
                bbox_x=10,
                bbox_y=10,
                bbox_w=50,
                bbox_h=50,
                confidence=0.99,
                blur_score=110.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=vec_user,
            )
        ],
    )

    user_res = client.post(
        "/api/v1/public/selfie-search",
        files={"file": ("selfie.jpg", jpeg, "image/jpeg")},
    )
    assert user_res.status_code == 200
    user_body = user_res.json()
    assert user_body["status"] == "completed"
    assert len(user_body["results"]) == 1
    assert user_body["results"][0]["drive_file_id"] == "drive-img-1"
    assert user_body["results"][0]["image_name"] == "bride_groom.jpg"

    # Verify selfie was stored in Supabase table selfie_uploads
    stored_selfie = db_session.execute(select(SelfieUpload)).scalar_one()
    assert stored_selfie.filename == "selfie.jpg"
    assert stored_selfie.matched_count == 1
    assert stored_selfie.image_bytes == jpeg

    # Verify admin selfie list, image content, and delete from DB
    list_selfies = client.get("/api/v1/admin/selfies")
    assert list_selfies.status_code == 200
    assert list_selfies.json()["total"] == 1
    sid = list_selfies.json()["items"][0]["id"]
    selfie_img_res = client.get(f"/api/v1/admin/selfies/{sid}/content")
    assert selfie_img_res.status_code == 200
    assert selfie_img_res.content == jpeg
    del_selfie = client.delete(f"/api/v1/admin/selfies/{sid}")
    assert del_selfie.status_code == 200
    assert client.get("/api/v1/admin/selfies").json()["total"] == 0

    # Delete stored Drive link and verify reset
    del_res = client.delete("/api/v1/admin/drive-link")
    assert del_res.status_code == 200
    assert del_res.json()["status"] == "not_configured"
    assert client.get("/api/v1/admin/drive-link").json()["connected"] is False


def test_list_shared_folder_images_traverses_nested_subfolders(db_session, monkeypatch) -> None:
    class FakeResp:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self._payload = payload
            self.text = ""

        def json(self) -> dict:
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def get(self, _url, headers=None, params=None):
            q = params["q"]
            if "'root-folder' in parents" in q:
                return FakeResp(
                    {
                        "files": [
                            {
                                "id": "sub-1",
                                "name": "Ceremony",
                                "mimeType": "application/vnd.google-apps.folder",
                                "trashed": False,
                            },
                            {
                                "id": "img-root",
                                "name": "cover.jpg",
                                "mimeType": "image/jpeg",
                                "trashed": False,
                            },
                        ]
                    }
                )
            if "'sub-1' in parents" in q:
                return FakeResp(
                    {
                        "files": [
                            {
                                "id": "sub-2",
                                "name": "Stage",
                                "mimeType": "application/vnd.google-apps.folder",
                                "trashed": False,
                            },
                            {
                                "id": "img-sub1",
                                "name": "aisle.jpg",
                                "mimeType": "image/jpeg",
                                "trashed": False,
                            },
                        ]
                    }
                )
            if "'sub-2' in parents" in q:
                return FakeResp(
                    {
                        "files": [
                            {
                                "id": "img-sub2",
                                "name": "rings.png",
                                "mimeType": "image/png",
                                "trashed": False,
                            }
                        ]
                    }
                )
            return FakeResp({"files": []})

    monkeypatch.setattr(sf_service.httpx, "Client", FakeClient)
    found = sf_service.list_shared_folder_images("root-folder")
    assert [f["id"] for f in found] == ["img-root", "img-sub1", "img-sub2"]


def test_selfie_storage_limit_100_prunes_oldest_10(db_session, monkeypatch) -> None:
    deleted_paths: list[str] = []
    monkeypatch.setattr(
        sf_service,
        "delete_supabase_storage_object",
        lambda path: deleted_paths.append(path) if path else None,
    )

    for i in range(99):
        db_session.add(
            SelfieUpload(
                filename=f"s_{i}.jpg",
                mime_type="image/jpeg",
                size_bytes=10,
                storage_path=f"selfie-images/selfie images/s_{i}.jpg",
            )
        )
    db_session.commit()

    # Uploading the 100th selfie triggers pruning the oldest 10 -> 90 remain
    sf_service.save_selfie_to_supabase(
        db=db_session,
        folder_config_id=None,
        filename="s_99.jpg",
        mime_type="image/jpeg",
        raw_bytes=b"abc",
    )

    remaining = db_session.execute(
        select(SelfieUpload).order_by(SelfieUpload.id.asc())
    ).scalars().all()
    assert len(remaining) == 90
    assert len(deleted_paths) == 10
    assert remaining[0].filename == "s_10.jpg"
    assert remaining[-1].filename == "s_99.jpg"


def test_face_position_alignment_endpoint(db_session, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.api.simple.check_face_alignment",
        lambda _raw: {"aligned": True, "faces_detected": 1, "reason": "ok"},
    )
    res = client.post(
        "/api/v1/public/face-position",
        files={"file": ("frame.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert res.status_code == 200
    assert res.json() == {"aligned": True, "faces_detected": 1, "reason": "ok"}


def test_check_face_alignment_rejects_covered_or_half_face(monkeypatch) -> None:
    frame = np.full((320, 320, 3), 180, dtype=np.uint8)
    # Add crisp horizontal lines in the face region so Laplacian blur check passes
    for y in range(85, 235, 6):
        cv2.line(frame, (100, y), (220, y), (90, 90, 90), 2)
    ok, buf = cv2.imencode(".jpg", frame)
    assert ok
    frame_bytes = buf.tobytes()

    # Build a synthetic 112x112 aligned face crop with sharp eye & mouth horizontal features
    clean_aligned = np.full((112, 112, 3), 180, dtype=np.uint8)
    for y in (44, 48, 52, 56):
        cv2.line(clean_aligned, (24, y), (48, y), (40, 40, 40), 2)
        cv2.line(clean_aligned, (64, y), (88, y), (40, 40, 40), 2)
    for y in (84, 88, 92, 96):
        cv2.line(clean_aligned, (36, y), (76, y), (50, 50, 50), 2)

    class FakeDetector:
        def __init__(self, row: list[float]):
            self.row = row

        def setInputSize(self, _size):
            pass

        def detect(self, _bgr):
            return 1, np.array([self.row], dtype=np.float32)

    class FakeRecognizer:
        def __init__(self, crop: np.ndarray):
            self.crop = crop

        def alignCrop(self, _bgr, _row):
            return self.crop

    monkeypatch.setattr(face_pipeline, "resolve_model_paths", lambda: ("d.onnx", "r.onnx"))

    good_row = [100.0, 85.0, 120.0, 150.0, 132.0, 135.0, 188.0, 135.0, 160.0, 165.0, 138.0, 195.0, 182.0, 195.0, 0.95]

    # 1. Clean unobstructed frontal face -> ok
    monkeypatch.setattr(
        face_pipeline,
        "_get_thread_models",
        lambda *_args: (FakeDetector(good_row), FakeRecognizer(clean_aligned)),
    )
    assert face_pipeline.check_face_alignment(frame_bytes) == {
        "aligned": True,
        "faces_detected": 1,
        "reason": "ok",
    }

    # 2. Occluded face drops detector confidence -> face_covered
    low_conf_row = list(good_row)
    low_conf_row[14] = 0.82
    monkeypatch.setattr(
        face_pipeline,
        "_get_thread_models",
        lambda *_args: (FakeDetector(low_conf_row), FakeRecognizer(clean_aligned)),
    )
    assert face_pipeline.check_face_alignment(frame_bytes) == {
        "aligned": False,
        "faces_detected": 1,
        "reason": "face_covered",
    }

    # 3. Half-face squeezed bounding box aspect ratio -> face_covered
    half_box_row = list(good_row)
    half_box_row[2] = 84.0
    half_box_row[3] = 152.0
    monkeypatch.setattr(
        face_pipeline,
        "_get_thread_models",
        lambda *_args: (FakeDetector(half_box_row), FakeRecognizer(clean_aligned)),
    )
    assert face_pipeline.check_face_alignment(frame_bytes) == {
        "aligned": False,
        "faces_detected": 1,
        "reason": "face_covered",
    }

    # 4. One eye / half face covered by hand (even if detector confidence stays high) -> face_covered
    one_eye_covered = clean_aligned.copy()
    one_eye_covered[36:62, 20:52] = 175
    monkeypatch.setattr(
        face_pipeline,
        "_get_thread_models",
        lambda *_args: (FakeDetector(good_row), FakeRecognizer(one_eye_covered)),
    )
    assert face_pipeline.check_face_alignment(frame_bytes) == {
        "aligned": False,
        "faces_detected": 1,
        "reason": "face_covered",
    }

    # 5. Mouth / lower face covered by hand -> face_covered
    mouth_covered = clean_aligned.copy()
    mouth_covered[78:104, 32:80] = 175
    monkeypatch.setattr(
        face_pipeline,
        "_get_thread_models",
        lambda *_args: (FakeDetector(good_row), FakeRecognizer(mouth_covered)),
    )
    assert face_pipeline.check_face_alignment(frame_bytes) == {
        "aligned": False,
        "faces_detected": 1,
        "reason": "face_covered",
    }


def test_search_folder_faces_anchor_expansion_and_variants(db_session) -> None:
    from datetime import datetime, timezone
    from app.models.google_drive import DriveImage, FaceEmbedding, SharedFolderConfig

    cfg = SharedFolderConfig(
        folder_id="folder-expand",
        share_url="https://drive.google.com/drive/folders/folder-expand",
        status="ready",
    )
    db_session.add(cfg)
    db_session.commit()
    db_session.refresh(cfg)

    def _unit(v):
        arr = np.asarray(v, dtype=np.float32)
        return (arr / np.linalg.norm(arr)).tolist()

    # Anchor photo of same person: matches selfie at 0.60 directly
    # Angled photo of same person: matches selfie at 0.41 (< 0.48) but matches anchor at ~0.97
    # Borderline lookalike stranger: matches selfie at 0.49 but disagrees with anchor (0.294 < 0.55)
    # Unrelated person photo: matches neither (~0.0)
    selfie_emb = _unit([1.0, 0.0, 0.0] + [0.0] * 125)
    anchor_emb = _unit([0.60, 0.80, 0.0] + [0.0] * 125)
    angled_emb = _unit([0.41, 0.91, 0.0] + [0.0] * 125)
    borderline_stranger_emb = _unit([0.49, 0.0, 0.87] + [0.0] * 125)
    other_emb = _unit([0.0, 0.0, 1.0] + [0.0] * 125)

    specs = [
        ("anchor.jpg", anchor_emb),
        ("angled.jpg", angled_emb),
        ("borderline_stranger.jpg", borderline_stranger_emb),
        ("other.jpg", other_emb),
    ]
    for idx, (name, emb) in enumerate(specs, start=1):
        img = DriveImage(
            connection_id=None,
            folder_config_id=cfg.id,
            drive_file_id=f"df-{idx}",
            name=name,
            mime_type="image/jpeg",
            drive_source="my_drive",
            indexing_status="indexed",
            modified_time=datetime.now(timezone.utc),
        )
        db_session.add(img)
        db_session.flush()
        db_session.add(
            FaceEmbedding(
                connection_id=None,
                folder_config_id=cfg.id,
                drive_image_id=img.id,
                bbox_x=10,
                bbox_y=10,
                bbox_w=80,
                bbox_h=80,
                confidence=0.95,
                blur_score=80.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=emb,
            )
        )
    db_session.commit()

    results = sf_service.search_folder_faces(
        db=db_session,
        folder_config_id=cfg.id,
        query_embedding=selfie_emb,
        threshold=0.48,
        limit=500,
    )
    names = {r["image_name"] for r in results}
    assert names == {"anchor.jpg", "angled.jpg"}
    assert "borderline_stranger.jpg" not in names
    assert "other.jpg" not in names


def test_csrf_blocks_evil_origin_and_allows_dev_lan(db_session) -> None:
    _login_default_admin()
    evil_res = client.delete(
        "/api/v1/admin/drive-link",
        headers={"Origin": "https://evil.example.com"},
    )
    assert evil_res.status_code == 403

    lan_res = client.delete(
        "/api/v1/admin/drive-link",
        headers={"Origin": "https://192.168.29.183:3000"},
    )
    assert lan_res.status_code == 200


def test_refresh_and_auto_sync_picks_up_new_drive_images(db_session, monkeypatch) -> None:
    sf_service._LAST_AUTO_SYNC_BY_FOLDER.clear()
    drive_items = [
        {"id": "img-1", "name": "initial.jpg", "mimeType": "image/jpeg", "md5Checksum": "m1", "size": "100"},
    ]
    downloaded: list[str] = []

    monkeypatch.setattr(sf_service, "list_shared_folder_images", lambda _fid, access_token=None: list(drive_items))

    def fake_stream(file_id, dest_path, max_bytes, access_token=None, thumbnail_link=None):
        downloaded.append(file_id)
        dest_path.write_bytes(file_id.encode("utf-8"))
        return len(file_id)

    monkeypatch.setattr(sf_service, "stream_shared_file", fake_stream)

    vec_user = [1.0, 0.0] + [0.0] * 126

    def fake_extract(path):
        return [
            face_pipeline.DetectedFaceResult(
                bbox_x=10,
                bbox_y=10,
                bbox_w=60,
                bbox_h=60,
                confidence=0.96,
                blur_score=100.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=vec_user,
            )
        ]

    monkeypatch.setattr(sf_service, "extract_faces_and_embeddings", fake_extract)
    monkeypatch.setattr("app.api.simple.extract_faces_and_embeddings", fake_extract)

    # 1. Admin logs in & initial connect indexes img-1
    _login_default_admin()
    r1 = client.post(
        "/api/v1/admin/drive-link",
        json={"share_url": "https://drive.google.com/drive/folders/1SyncFolderTest"},
    )
    assert r1.status_code == 200
    assert r1.json()["indexed_images"] == 1
    assert downloaded == ["img-1"]

    # 2. Admin clicks Refresh after img-2 is uploaded to Drive -> only img-2 downloaded
    drive_items.append(
        {"id": "img-2", "name": "added_by_admin_refresh.jpg", "mimeType": "image/jpeg", "md5Checksum": "m2", "size": "100"}
    )
    downloaded.clear()
    r2 = client.post("/api/v1/admin/drive-link/refresh")
    assert r2.status_code == 200
    assert r2.json()["total_images"] == 2
    assert r2.json()["indexed_images"] == 2
    assert downloaded == ["img-2"]

    # 3. img-3 is uploaded to Drive and user immediately searches with a selfie -> auto-synced & returned
    sf_service._LAST_AUTO_SYNC_BY_FOLDER.clear()
    drive_items.append(
        {"id": "img-3", "name": "new_upload_on_selfie.jpg", "mimeType": "image/jpeg", "md5Checksum": "m3", "size": "100"}
    )
    downloaded.clear()
    r3 = client.post(
        "/api/v1/public/selfie-search",
        files={"file": ("selfie.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert r3.status_code == 200
    body = r3.json()
    assert downloaded == ["img-3"]
    assert body["indexed_images"] == 3
    names = {item["image_name"] for item in body["results"]}
    assert names == {"initial.jpg", "added_by_admin_refresh.jpg", "new_upload_on_selfie.jpg"}


def test_admin_login_default_and_update_credentials(db_session) -> None:
    # Unauthenticated admin requests are blocked
    unauth = client.get("/api/v1/admin/drive-link")
    assert unauth.status_code == 401

    # Checking /me seeds default admin when table is empty
    me0 = client.get("/api/v1/admin/auth/me")
    assert me0.status_code == 200
    assert me0.json() == {"authenticated": False, "email": None, "access_token": None}

    # Wrong password rejected
    bad = client.post(
        "/api/v1/admin/auth/login",
        json={"email": "admin@facefinder.local", "password": "wrong-password"},
    )
    assert bad.status_code == 401

    # Default email + password succeeds and returns token + cookie
    good = client.post(
        "/api/v1/admin/auth/login",
        json={"email": "admin@facefinder.local", "password": "Admin@12345"},
    )
    assert good.status_code == 200
    good_body = good.json()
    assert good_body["authenticated"] is True
    assert good_body["email"] == "admin@facefinder.local"
    assert good_body["access_token"]
    assert client.get("/api/v1/admin/drive-link").status_code == 200

    # Bearer token also works without cookies (for cross-origin Vercel -> Render)
    client.cookies.clear()
    assert client.get("/api/v1/admin/drive-link").status_code == 401
    assert (
        client.get(
            "/api/v1/admin/drive-link",
            headers={"Authorization": f"Bearer {good_body['access_token']}"},
        ).status_code
        == 200
    )

    # Update email + password in database (using Bearer token)
    upd = client.put(
        "/api/v1/admin/auth/credentials",
        json={
            "current_password": "Admin@12345",
            "new_email": "owner@wedding.com",
            "new_password": "NewPassword@2026",
        },
        headers={"Authorization": f"Bearer {good_body['access_token']}"},
    )
    assert upd.status_code == 200
    assert upd.json()["authenticated"] is True
    assert upd.json()["email"] == "owner@wedding.com"
    assert upd.json()["access_token"]

    # Sign out -> old credentials fail, new DB credentials succeed
    client.post("/api/v1/admin/auth/logout")
    client.cookies.clear()
    assert client.get("/api/v1/admin/drive-link").status_code == 401
    assert (
        client.post(
            "/api/v1/admin/auth/login",
            json={"email": "admin@facefinder.local", "password": "Admin@12345"},
        ).status_code
        == 401
    )
    ok_new = client.post(
        "/api/v1/admin/auth/login",
        json={"email": "owner@wedding.com", "password": "NewPassword@2026"},
    )
    assert ok_new.status_code == 200
    assert ok_new.json()["authenticated"] is True
    assert ok_new.json()["email"] == "owner@wedding.com"


def test_multiple_drive_links_add_refresh_delete_and_search(db_session, monkeypatch) -> None:
    def fake_list(folder_id: str, access_token=None):
        if folder_id == "FolderAlpha12345":
            return [
                {"id": "fA-1", "name": "ceremony.jpg", "mimeType": "image/jpeg", "md5Checksum": "ma1"},
                {"id": "fA-other", "name": "stranger.jpg", "mimeType": "image/jpeg", "md5Checksum": "ma2"},
            ]
        if folder_id == "FolderBeta67890":
            return [
                {"id": "fB-1", "name": "reception.jpg", "mimeType": "image/jpeg", "md5Checksum": "mb1"},
            ]
        return []

    monkeypatch.setattr(sf_service, "list_shared_folder_images", fake_list)
    monkeypatch.setattr(
        sf_service,
        "stream_shared_file",
        lambda file_id, dest_path, max_bytes, access_token=None, thumbnail_link=None: dest_path.write_bytes(file_id.encode("utf-8")) or len(file_id),
    )

    vec_user = [1.0, 0.0] + [0.0] * 126
    vec_other = [0.0, 1.0] + [0.0] * 126

    def fake_extract(path):
        marker = path.read_bytes()
        emb = vec_user if marker in (b"fA-1", b"fB-1") else vec_other
        return [
            face_pipeline.DetectedFaceResult(
                bbox_x=10,
                bbox_y=10,
                bbox_w=50,
                bbox_h=50,
                confidence=0.98,
                blur_score=100.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=emb,
            )
        ]

    monkeypatch.setattr(sf_service, "extract_faces_and_embeddings", fake_extract)
    monkeypatch.setattr(
        "app.api.simple.extract_faces_and_embeddings",
        lambda _p: [
            face_pipeline.DetectedFaceResult(
                bbox_x=10,
                bbox_y=10,
                bbox_w=50,
                bbox_h=50,
                confidence=0.99,
                blur_score=110.0,
                quality_passed=True,
                quality_reason="ok",
                orientation_deg=0,
                model_name="yunet+sface",
                embedding=vec_user,
            )
        ],
    )

    _login_default_admin()
    r1 = client.post(
        "/api/v1/admin/drive-link",
        json={"share_url": "https://drive.google.com/drive/folders/FolderAlpha12345?usp=sharing"},
    )
    assert r1.status_code == 200
    assert len(r1.json()["links"]) == 1

    r2 = client.post(
        "/api/v1/admin/drive-link",
        json={"share_url": "https://drive.google.com/drive/folders/FolderBeta67890?usp=sharing"},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert len(body2["links"]) == 2
    assert body2["total_images"] == 3
    assert body2["indexed_images"] == 3

    link_a_id = body2["links"][0]["id"]
    link_b_id = body2["links"][1]["id"]

    # Admin gallery shows images from both links
    imgs = client.get("/api/v1/admin/drive-images").json()
    assert imgs["total"] == 3

    # Selfie search matches photos across BOTH Drive links
    jpeg = _make_jpeg_bytes()
    search_all = client.post(
        "/api/v1/public/selfie-search",
        files={"file": ("selfie.jpg", jpeg, "image/jpeg")},
    )
    assert search_all.status_code == 200
    matched_ids = {r["drive_file_id"] for r in search_all.json()["results"]}
    assert matched_ids == {"fA-1", "fB-1"}

    # Per-link refresh succeeds
    ref_b = client.post(f"/api/v1/admin/drive-link/refresh?link_id={link_b_id}")
    assert ref_b.status_code == 200
    assert len(ref_b.json()["links"]) == 2

    # Deleting Link A removes only Link A, leaving Link B active
    del_a = client.delete(f"/api/v1/admin/drive-link?link_id={link_a_id}")
    assert del_a.status_code == 200
    del_body = del_a.json()
    assert len(del_body["links"]) == 1
    assert del_body["links"][0]["folder_id"] == "FolderBeta67890"
    assert del_body["total_images"] == 1

    search_after = client.post(
        "/api/v1/public/selfie-search",
        files={"file": ("selfie2.jpg", jpeg, "image/jpeg")},
    )
    assert search_after.status_code == 200
    assert [r["drive_file_id"] for r in search_after.json()["results"]] == ["fB-1"]
