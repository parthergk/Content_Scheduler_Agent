import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import OperationalError

from app.db.session import SessionLocal
from app.helpers.images import get_upload_dir, resolve_safe_path
from app.models import Image
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


def get_image(storage_key: str) -> bytes:
    """Load raw image bytes from local storage using its storage_key."""
    try:
        file_path = resolve_safe_path(get_upload_dir(), storage_key)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise FileNotFoundError(f"Image file not found: {storage_key}") from exc
        raise ValueError(f"Invalid storage_key '{storage_key}': {exc.detail}") from exc

    return file_path.read_bytes()


def analyze(image: bytes) -> None:
    """Analyze image bytes with a Vision LLM (to be implemented)."""
    pass


def _mark_failed(image_uuid: UUID, error_message: str) -> None:
    """Persist a permanent failure state and message on the image record."""
    with SessionLocal() as db:
        record = db.get(Image, image_uuid)
        if record is None:
            return
        record.analysis_status = "failed"
        record.analysis_error = error_message[:1000]
        db.commit()


@celery_app.task(bind=True, max_retries=3)
def analyze_image(self, image_id: str) -> None:
    """Fetch image record from Postgres, load its bytes, and pass them to analyze()."""
    try:
        image_uuid = UUID(image_id)
    except (TypeError, ValueError):
        logger.warning("Skipping analyze_image with invalid image_id=%r", image_id)
        return

    try:
        with SessionLocal() as db:
            record = db.get(Image, image_uuid)
            if record is None:
                logger.info("Skipping analyze_image: image_id=%s not found", image_uuid)
                return
            if record.analysis_status == "ready":
                logger.info(
                    "Skipping analyze_image: image_id=%s already ready", image_uuid
                )
                return
            storage_key = record.storage_key
    except OperationalError as exc:
        countdown = 5 * (2**self.request.retries)
        logger.warning(
            "Transient DB error for image_id=%s; retrying in %ss",
            image_uuid,
            countdown,
        )
        raise self.retry(exc=exc, countdown=countdown)

    try:
        image = get_image(storage_key)
    except (FileNotFoundError, ValueError) as exc:
        logger.warning(
            "Failed to load image for image_id=%s (%s): %s",
            image_uuid,
            storage_key,
            exc,
        )
        _mark_failed(image_uuid, str(exc))
        return

    logger.info("Loaded %d bytes for image_id=%s (%s)", len(image), image_uuid, storage_key)
    analyze(image)
