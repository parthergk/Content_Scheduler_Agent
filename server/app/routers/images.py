import logging
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.worker.tasks import analyze_image

try:
    from app.db.session import get_db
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
    from app.models.image import Image
except ModuleNotFoundError:
    from db.session import get_db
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
    from models.image import Image

router = APIRouter(prefix="/images", tags=["images"])
logger = logging.getLogger(__name__)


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
    db: Session = Depends(get_db),
) -> ImageCollectionResponse:
    """Upload one or more images to local storage and persist metadata in Postgres."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one image file is required.",
        )

    max_bytes = get_max_image_size_bytes()
    validated: list[tuple[str, str, str, str, bytes]] = []
    for file in files:
        try:
            validated.append(await validate_upload(file, max_bytes))
        finally:
            await file.close()

    upload_dir = get_upload_dir()
    saved_images: list[Image] = []
    written_path: list[Path] = []

    try:
        for ext, safe_stem, original_name, mime_type, data in validated:
            stored_name = f"{uuid4().hex}_{safe_stem}{ext}"
            target_path = upload_dir / stored_name
            target_path.write_bytes(data)
            written_path.append(target_path)

            record = Image(
                storage_key=stored_name,
                original_name=original_name,
                url=f"/images/{stored_name}",
                content_type=mime_type,
                size_bytes=len(data),
            )
            db.add(record)
            saved_images.append(record)
        db.commit()


    except Exception:
        db.rollback()
        for path in written_path:
            path.unlink(missing_ok=True)
        raise
    for item in saved_images:
        db.refresh(item)
        try:
            analyze_image.delay(str(item.id))
        except Exception:
            # File and DB row are already committed; keep upload successful for retry.
            logger.exception("Failed to enqueue analyze_image for image_id=%s", item.id)
        
    images = [build_metadata(item) for item in saved_images]
    return ImageCollectionResponse(count=len(images), images=images)


@router.get("", response_model=ImageCollectionResponse)
def list_images(db: Session = Depends(get_db)) -> ImageCollectionResponse:
    """Return the collection of uploaded images sorted from newest to oldest."""
    records = db.scalars(select(Image).order_by(Image.created_at.desc())).all()
    items = [build_metadata(record) for record in records]
    return ImageCollectionResponse(count=len(items), images=items)


@router.get("/{filename}", name="get_image")
def get_image(filename: str) -> FileResponse:
    """Serve a single uploaded image file by filename."""
    file_path = resolve_safe_path(get_upload_dir(), filename)
    media_type = ALLOWED_EXTENSIONS[file_path.suffix.lower()]
    return FileResponse(path=file_path, media_type=media_type)


@router.delete("/{filename}")
def delete_image(filename: str, db: Session = Depends(get_db)) -> dict[str, str]:
    """Delete an uploaded image from Postgres and local storage."""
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

    record = db.scalar(select(Image).where(Image.storage_key == filename))
    upload_dir = get_upload_dir()
    resolved_dir = upload_dir.resolve()
    target = (resolved_dir / filename).resolve()
    if target.parent != resolved_dir:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image filename.",
        )

    if record is None and not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found.",
        )

    if record is not None:
        db.delete(record)
        db.commit()

    if target.is_file():
        target.unlink()

    return {"deleted": filename}
