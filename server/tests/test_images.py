from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.db.session import get_db
from app.main import app
from app.models.image import Image

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04"
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x10\x00\x00\x9d\x01\x2a"


class FakeSession:
    """Minimal in-memory stand-in for SQLAlchemy Session used by unit tests."""

    def __init__(self, fail_commit: bool = False) -> None:
        self.rows: list[Image] = []
        self._pending: list[Image] = []
        self._to_delete: list[Image] = []
        self.fail_commit = fail_commit
        self.rolled_back = False

    def add(self, obj: Image) -> None:
        self._pending.append(obj)

    def delete(self, obj: Image) -> None:
        self._to_delete.append(obj)

    def commit(self) -> None:
        if self.fail_commit:
            raise RuntimeError("simulated DB failure")
        for obj in self._pending:
            if obj.id is None:
                obj.id = uuid4()
            if obj.analysis_status is None:
                obj.analysis_status = "pending"
            if obj.created_at is None:
                obj.created_at = datetime.now(timezone.utc)
            self.rows.append(obj)
        self._pending.clear()
        for obj in self._to_delete:
            if obj in self.rows:
                self.rows.remove(obj)
        self._to_delete.clear()

    def rollback(self) -> None:
        self._pending.clear()
        self._to_delete.clear()
        self.rolled_back = True

    def refresh(self, obj: Image) -> None:
        pass

    def scalars(self, _stmt):
        ordered = sorted(self.rows, key=lambda r: r.created_at, reverse=True)

        class _Result:
            def all(self_inner):
                return ordered

        return _Result()

    def scalar(self, stmt):
        storage_key = stmt.compile().params.get("storage_key_1")
        for row in self.rows:
            if row.storage_key == storage_key:
                return row
        return None


@pytest.fixture
def fake_db() -> FakeSession:
    return FakeSession()


@pytest.fixture
def enqueued_ids(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(
        "app.routers.images.analyze_image.delay",
        lambda image_id: calls.append(image_id),
    )
    return calls


@pytest.fixture
def client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_db: FakeSession,
    enqueued_ids: list[str],
) -> TestClient:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))

    def _override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_list_images_initially_empty(client: TestClient) -> None:
    response = client.get("/images")
    assert response.status_code == 200
    assert response.json() == {"count": 0, "images": []}


def test_upload_and_retrieve_image_collection(
    client: TestClient, fake_db: FakeSession, enqueued_ids: list[str]
) -> None:
    upload_resp = client.post(
        "/images",
        files=[
            ("files", ("hero banner.png", PNG_BYTES, "image/png")),
            ("files", ("thumb.jpg", JPEG_BYTES, "image/jpeg")),
            ("files", ("anim.gif", GIF_BYTES, "image/gif")),
            ("files", ("card.webp", WEBP_BYTES, "image/webp")),
        ],
    )
    assert upload_resp.status_code == 201
    payload = upload_resp.json()
    assert payload["count"] == 4
    assert len(payload["images"]) == 4
    assert len(fake_db.rows) == 4
    assert enqueued_ids == [img["id"] for img in payload["images"]]
    assert all(img["url"] == f"/images/{img['filename']}" for img in payload["images"])
    assert all(img["analysis_status"] == "pending" for img in payload["images"])

    list_resp = client.get("/images")
    assert list_resp.status_code == 200
    listed = list_resp.json()
    assert listed["count"] == 4

    first = listed["images"][0]
    file_resp = client.get(first["url"])
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith(first["content_type"])


def test_get_and_delete_uploaded_image(
    client: TestClient, fake_db: FakeSession
) -> None:
    upload_resp = client.post(
        "/images",
        files=[("files", ("sample.png", PNG_BYTES, "image/png"))],
    )
    assert upload_resp.status_code == 201
    item = upload_resp.json()["images"][0]

    get_resp = client.get(item["url"])
    assert get_resp.status_code == 200
    assert get_resp.content == PNG_BYTES

    delete_resp = client.delete(item["url"])
    assert delete_resp.status_code == 200
    assert delete_resp.json() == {"deleted": item["filename"]}
    assert fake_db.rows == []

    after_delete = client.get(item["url"])
    assert after_delete.status_code == 404


def test_upload_cleans_up_files_on_db_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enqueued_ids: list[str]
) -> None:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    failing_db = FakeSession(fail_commit=True)

    def _override_get_db():
        yield failing_db

    app.dependency_overrides[get_db] = _override_get_db
    try:
        test_client = TestClient(app, raise_server_exceptions=False)
        resp = test_client.post(
            "/images",
            files=[("files", ("sample.png", PNG_BYTES, "image/png"))],
        )
        assert resp.status_code == 500
        assert failing_db.rolled_back is True
        assert list(tmp_path.iterdir()) == []
        assert enqueued_ids == []
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_upload_succeeds_even_if_enqueue_fails(
    client: TestClient, fake_db: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _broken_delay(_image_id: str) -> None:
        raise RuntimeError("Redis temporarily unavailable")

    monkeypatch.setattr("app.routers.images.analyze_image.delay", _broken_delay)

    resp = client.post(
        "/images",
        files=[("files", ("sample.png", PNG_BYTES, "image/png"))],
    )
    assert resp.status_code == 201
    assert resp.json()["count"] == 1
    assert len(fake_db.rows) == 1
    assert resp.json()["images"][0]["analysis_status"] == "pending"


def test_analyze_image_loads_bytes_and_calls_analyze(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.worker import tasks

    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    storage_key = "abc123_sample.png"
    (tmp_path / storage_key).write_bytes(PNG_BYTES)

    record_id = uuid4()
    fake_record = Image(
        id=record_id,
        storage_key=storage_key,
        original_name="sample.png",
        url=f"/images/{storage_key}",
        content_type="image/png",
        size_bytes=len(PNG_BYTES),
        analysis_status="pending",
    )

    class _FakeCtxSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, model, pk):
            assert model is Image
            return fake_record if pk == record_id else None

        def commit(self):
            pass

    received: list[bytes] = []
    monkeypatch.setattr(tasks, "SessionLocal", _FakeCtxSession)
    monkeypatch.setattr(tasks, "analyze", lambda img: received.append(img))

    tasks.analyze_image(str(record_id))
    assert received == [PNG_BYTES]

    # Invalid UUID exits cleanly without calling analyze.
    tasks.analyze_image("not-a-uuid")
    assert len(received) == 1

    # Already-ready records should skip loading/analyzing.
    fake_record.analysis_status = "ready"
    tasks.analyze_image(str(record_id))
    assert len(received) == 1

    # Missing file on disk marks record failed without crashing.
    fake_record.analysis_status = "pending"
    (tmp_path / storage_key).unlink()
    tasks.analyze_image(str(record_id))
    assert len(received) == 1
    assert fake_record.analysis_status == "failed"
    assert fake_record.analysis_error is not None
    assert storage_key in fake_record.analysis_error


def test_rejects_invalid_and_oversized_uploads(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad_ext = client.post(
        "/images",
        files=[("files", ("notes.txt", b"hello", "text/plain"))],
    )
    assert bad_ext.status_code == 415

    spoofed = client.post(
        "/images",
        files=[("files", ("fake.png", b"not actually a png", "image/png"))],
    )
    assert spoofed.status_code == 415

    empty = client.post(
        "/images",
        files=[("files", ("empty.png", b"", "image/png"))],
    )
    assert empty.status_code == 400

    monkeypatch.setenv("MAX_IMAGE_SIZE_MB", "1")
    too_large = client.post(
        "/images",
        files=[("files", ("big.png", PNG_BYTES + b"0" * (1024 * 1024), "image/png"))],
    )
    assert too_large.status_code == 413


def test_rejects_missing_or_traversal_filename(client: TestClient) -> None:
    assert client.get("/images/nonexistent.png").status_code == 404
    assert client.get("/images/..%5Cmain.py").status_code == 400
    assert client.delete("/images/nonexistent.png").status_code == 404
    assert client.delete("/images/..%5Cmain.py").status_code == 400
