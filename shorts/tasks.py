from celery import shared_task
from celery.exceptions import CeleryError
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from kombu.exceptions import OperationalError

from shorts.models import Short
from shorts.services import ShortProcessingError, process_short_media


def enqueue_short_processing(short):
    if not settings.CELERY_BROKER_URL:
        short.refresh_from_db()
        if short.processing_status != Short.ProcessingStatus.QUEUED:
            return ""
        short.processing_status = Short.ProcessingStatus.READY
        short.processing_error = ""
        short.processed_at = timezone.now()
        short.save(update_fields=(
            "processing_status",
            "processing_error",
            "processed_at",
            "updated_at",
        ))
        return ""
    else:
        try:
            process_short_video.delay(short.pk)
            return ""
        except (CeleryError, OperationalError, OSError):
            error = "Background processing could not be queued. Check the Celery broker and worker."
    Short.objects.filter(pk=short.pk).update(
        processing_status=Short.ProcessingStatus.FAILED,
        processing_error=error,
    )
    return error


@shared_task(name="shorts.process_short_video")
def process_short_video(short_id):
    with transaction.atomic():
        short = Short.objects.select_for_update().filter(pk=short_id).first()
        if short is None:
            return {"status": "MISSING"}
        if short.processing_status != Short.ProcessingStatus.QUEUED:
            return {"status": short.processing_status}
        if short.is_published:
            short.processing_status = Short.ProcessingStatus.FAILED
            short.processing_error = "Unpublish the clip before processing its media."
            short.save(update_fields=(
                "processing_status",
                "processing_error",
                "updated_at",
            ))
            return {"status": short.processing_status}
        short.processing_status = Short.ProcessingStatus.PROCESSING
        short.processing_error = ""
        short.save(update_fields=(
            "processing_status",
            "processing_error",
            "updated_at",
        ))

    try:
        process_short_media(short)
    except ShortProcessingError as exc:
        Short.objects.filter(pk=short.pk).update(
            processing_status=Short.ProcessingStatus.FAILED,
            processing_error=str(exc)[:500],
        )
        return {
            "status": Short.ProcessingStatus.FAILED,
            "message": str(exc),
        }
    return {"status": Short.ProcessingStatus.READY}
