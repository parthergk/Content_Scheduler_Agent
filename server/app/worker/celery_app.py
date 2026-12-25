import ssl

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "content_scheduler_agent",
    broker=settings.REDIS_URL,
    include=["app.worker.tasks"],
)

if settings.REDIS_URL.startswith("rediss://"):
    celery_app.conf.broker_use_ssl = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=10,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)
