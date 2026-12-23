from datetime import datetime
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from pydantic import BaseModel

if TYPE_CHECKING:
    from app.models.image import Image

SERVER_DIR = Path(__file__).resolve().parents[2]

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class ImageMetadata(BaseModel):
    """Metadata describing a stored image asset."""

    id: UUID
    filename: str
    original_name: str
    url: str
    content_type: str
    size_bytes: int
    analysis_status: str
    base_description: str | None = None
    analysis_error: str | None = None
    created_at: datetime


class ImageCollectionResponse(BaseModel):
    """Collection payload returned by image upload and listing endpoints."""

    count: int
    images: list[ImageMetadata]


def get_upload_dir() -> Path:
    """Resolve and ensure the local directory used to store uploaded images."""
    configured = os.getenv("UPLOAD_DIR")
    if configured:
        path = Path(configured)
        upload_dir = path if path.is_absolute() else (SERVER_DIR / path)
    else:
        upload_dir = SERVER_DIR / "uploads" / "images"
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


def get_max_image_size_bytes() -> int:
    """Return the maximum permitted upload size in bytes."""
    raw = os.getenv("MAX_IMAGE_SIZE_MB", "10")
    try:
        mb = int(raw)
    except ValueError:
        mb = 10
    return max(mb, 1) * 1024 * 1024


def detect_image_type(data: bytes) -> str | None:
    """Detect image MIME type from file header magic bytes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def sanitize_stem(filename: str) -> str:
    """Build a safe filename stem from a user-supplied filename."""
    stem = Path(filename).stem
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")
    return cleaned[:50] or "image"


async def validate_upload(
    file: UploadFile, max_bytes: int
) -> tuple[str, str, str, str, bytes]:
    """Validate extension, declared MIME type, size limit, and magic bytes."""
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file must include a filename.",
        )

    ext = Path(file.filename).suffix.lower()
    expected_type = ALLOWED_EXTENSIONS.get(ext)
    if not expected_type:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file extension '{ext}'. Allowed: {allowed}.",
        )

    if file.content_type and file.content_type not in {
        expected_type,
        "application/octet-stream",
    }:
        # Allow image/jpg alias for JPEG uploads from non-standard clients.
        if not (expected_type == "image/jpeg" and file.content_type == "image/jpg"):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=(
                    f"Content-Type '{file.content_type}' does not match "
                    f"expected '{expected_type}'."
                ),
            )

    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded file '{file.filename}' is empty.",
        )
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(
                f"File '{file.filename}' exceeds the "
                f"{max_bytes // (1024 * 1024)} MB limit."
            ),
        )

    detected_type = detect_image_type(data)
    if detected_type != expected_type:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"File '{file.filename}' is not a valid {expected_type} image.",
        )

    return ext, sanitize_stem(file.filename), file.filename, detected_type, data


def build_metadata(image: "Image") -> ImageMetadata:
    """Create an ImageMetadata response record from an Image DB model."""
    return ImageMetadata(
        id=image.id,
        filename=image.storage_key,
        original_name=image.original_name,
        url=image.url,
        content_type=image.content_type,
        size_bytes=image.size_bytes,
        analysis_status=image.analysis_status,
        base_description=image.base_description,
        analysis_error=image.analysis_error,
        created_at=image.created_at,
    )


def resolve_safe_path(upload_dir: Path, filename: str) -> Path:
    """Resolve an image filename inside upload_dir while preventing path traversal."""
    if (
        not filename
        or Path(filename).name != filename
        or "/" in filename
        or "\\" in filename
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image filename.",
        )

    resolved_dir = upload_dir.resolve()
    target = (resolved_dir / filename).resolve()
    if target.parent != resolved_dir:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image filename.",
        )
    if not target.is_file() or target.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found.",
        )
    return target
