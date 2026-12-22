from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.main import app

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04"
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x10\x00\x00\x9d\x01\x2a"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return TestClient(app)


def test_list_images_initially_empty(client: TestClient) -> None:
    response = client.get("/images")
    assert response.status_code == 200
    assert response.json() == {"count": 0, "images": []}


def test_upload_and_retrieve_image_collection(client: TestClient) -> None:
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

    list_resp = client.get("/images")
    assert list_resp.status_code == 200
    listed = list_resp.json()
    assert listed["count"] == 4

    first = listed["images"][0]
    file_resp = client.get(first["url"])
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith(first["content_type"])


def test_get_and_delete_uploaded_image(client: TestClient) -> None:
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

    after_delete = client.get(item["url"])
    assert after_delete.status_code == 404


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
