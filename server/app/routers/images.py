from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

try:
    from app.helpers.images import (
        ALLOWED_EXTENSIONS,
        ImageCollectionResponse,
        ImageMetadata,
        build_metadata,
        get_max_image_size_bytes,
        get_upload_dir,
        resolve_safe_path,
        validate_upload,
    )
except ModuleNotFoundError:
    from helpers.images import (
        ALLOWED_EXTENSIONS,
        ImageCollectionResponse,
        ImageMetadata,
        build_metadata,
        get_max_image_size_bytes,
        get_upload_dir,
        resolve_safe_path,
        validate_upload,
    )

router = APIRouter(prefix="/images", tags=["images"])


@router.post(
    "",
    response_model=ImageCollectionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_images(
    files: list[UploadFile] = File(
        ...,
        description="One or more image files (.jpg, .jpeg, .png, .webp, .gif)",
    ),
) -> ImageCollectionResponse:
    """Upload one or more images to local storage and return their metadata."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one image file is required.",
        )

    max_bytes = get_max_image_size_bytes()
    validated: list[tuple[str, str, bytes]] = []
    for file in files:
        try:
            validated.append(await validate_upload(file, max_bytes))
        finally:
            await file.close()

    upload_dir = get_upload_dir()
    saved_items: list[ImageMetadata] = []
    for ext, safe_stem, data in validated:
        stored_name = f"{uuid4().hex}_{safe_stem}{ext}"
        target_path = upload_dir / stored_name
        target_path.write_bytes(data)
        saved_items.append(build_metadata(target_path))

    return ImageCollectionResponse(count=len(saved_items), images=saved_items)


@router.get("", response_model=ImageCollectionResponse)
def list_images() -> ImageCollectionResponse:
    """Return the collection of uploaded images sorted from newest to oldest."""
    upload_dir = get_upload_dir()
    image_paths = [
        p
        for p in upload_dir.iterdir()
        if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS
    ]
    image_paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    items = [build_metadata(path) for path in image_paths]
    return ImageCollectionResponse(count=len(items), images=items)


@router.get("/{filename}", name="get_image")
def get_image(filename: str) -> FileResponse:
    """Serve a single uploaded image file by filename."""
    file_path = resolve_safe_path(get_upload_dir(), filename)
    media_type = ALLOWED_EXTENSIONS[file_path.suffix.lower()]
    return FileResponse(path=file_path, media_type=media_type)


@router.delete("/{filename}")
def delete_image(filename: str) -> dict[str, str]:
    """Delete an uploaded image from local storage."""
    file_path = resolve_safe_path(get_upload_dir(), filename)
    file_path.unlink()
    return {"deleted": filename}
