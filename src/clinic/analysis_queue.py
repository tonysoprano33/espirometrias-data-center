"""Durable queue for heavy OCR/PDF analysis work.

In ``sync`` mode (default) uploads are analysed inline, preserving historical
behaviour for local QA and single-process deployments. In ``queue`` mode the web
request only persists the upload and enqueues an ``AttachmentAnalysisJob``;
a separate worker process drains jobs with ``manage.py process_analysis_jobs``.
"""

import os
import socket
from datetime import timedelta
import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (
    Attachment,
    AttachmentAnalysisJob,
    AttachmentAnalysisJobStatus,
    AttachmentAnalysisStatus,
    EncounterEventType,
)


MAX_ANALYSIS_ATTEMPTS = 3
MAX_RETRY_DELAY_SECONDS = 300
RETRY_BASE_DELAY_SECONDS = 30
ACTIVE_JOB_STATUSES = (
    AttachmentAnalysisJobStatus.PENDING,
    AttachmentAnalysisJobStatus.RUNNING,
)


def get_analysis_mode() -> str:
    mode = str(getattr(settings, "CLINIC_ANALYSIS_MODE", "sync") or "sync").lower()
    return mode if mode in {"sync", "queue"} else "sync"


def analysis_queue_enabled() -> bool:
    return get_analysis_mode() == "queue"


def _retry_delay_seconds(attempts: int) -> int:
    attempt_number = max(1, int(attempts or 0))
    delay = RETRY_BASE_DELAY_SECONDS * (2 ** (attempt_number - 1))
    return min(MAX_RETRY_DELAY_SECONDS, delay)


def enqueue_attachment_analysis(attachment, analysis_payload_json: str = "") -> AttachmentAnalysisJob:
    """Queue (or reuse an already active) analysis job for an attachment.

    Concurrent requests rely on the partial unique constraint on active jobs
    (pending/running); an ``IntegrityError`` race re-fetches the winning row
    instead of creating duplicate OCR work.
    """
    payload = analysis_payload_json or ""
    with transaction.atomic():
        job = (
            AttachmentAnalysisJob.objects.select_for_update()
            .filter(attachment=attachment, status__in=ACTIVE_JOB_STATUSES)
            .order_by("created_at", "id")
            .first()
        )
        if job is not None:
            if job.status == AttachmentAnalysisJobStatus.PENDING and payload and job.analysis_payload_json != payload:
                job.analysis_payload_json = payload
                job.save(update_fields=["analysis_payload_json", "updated_at"])
        else:
            try:
                with transaction.atomic():
                    job = AttachmentAnalysisJob.objects.create(
                        attachment=attachment,
                        analysis_payload_json=payload,
                    )
            except IntegrityError:
                job = (
                    AttachmentAnalysisJob.objects.select_for_update()
                    .filter(attachment=attachment, status__in=ACTIVE_JOB_STATUSES)
                    .order_by("created_at", "id")
                    .first()
                )
                if job is None:
                    raise

        if job.status == AttachmentAnalysisJobStatus.RUNNING:
            attachment.analysis_status = AttachmentAnalysisStatus.PROCESSING
        else:
            attachment.analysis_status = AttachmentAnalysisStatus.QUEUED
        attachment.analysis_error = ""
        attachment.save(update_fields=["analysis_status", "analysis_error", "updated_at"])
    return job


def requeue_stale_analysis_jobs(now=None) -> dict:
    now = now or timezone.now()
    stale_minutes = max(1, int(getattr(settings, "CLINIC_ANALYSIS_STALE_MINUTES", 15) or 15))
    cutoff = now - timedelta(minutes=stale_minutes)
    stale_ids = list(
        AttachmentAnalysisJob.objects.filter(
            status=AttachmentAnalysisJobStatus.RUNNING,
            started_at__lt=cutoff,
        ).values_list("pk", flat=True)
    )
    requeued = 0
    expired = 0
    for job_id in stale_ids:
        with transaction.atomic():
            job = (
                AttachmentAnalysisJob.objects.select_for_update(skip_locked=True)
                .filter(
                    pk=job_id,
                    status=AttachmentAnalysisJobStatus.RUNNING,
                    started_at__lt=cutoff,
                )
                .first()
            )
            if job is None:
                # Another worker finished it (or already requeued it) before we got the lock.
                continue
            attachment = Attachment.objects.select_for_update().get(pk=job.attachment_id)
            if job.attempts >= MAX_ANALYSIS_ATTEMPTS:
                job.status = AttachmentAnalysisJobStatus.FAILED
                job.finished_at = now
                job.last_error = "Tiempo de espera agotado al procesar la lectura automatica."
                job.save(update_fields=["status", "finished_at", "last_error", "updated_at"])
                attachment.analysis_status = AttachmentAnalysisStatus.FAILED
                attachment.analysis_error = job.last_error
                attachment.analysis_attempted_at = now
                attachment.save(
                    update_fields=["analysis_status", "analysis_error", "analysis_attempted_at", "updated_at"]
                )
                expired += 1
            else:
                job.status = AttachmentAnalysisJobStatus.PENDING
                job.started_at = None
                job.worker_id = ""
                job.available_at = now + timedelta(seconds=_retry_delay_seconds(job.attempts))
                job.save(update_fields=["status", "started_at", "worker_id", "available_at", "updated_at"])
                attachment.analysis_status = AttachmentAnalysisStatus.QUEUED
                attachment.analysis_error = ""
                attachment.save(update_fields=["analysis_status", "analysis_error", "updated_at"])
                requeued += 1
    return {"requeued": requeued, "expired": expired}


def _claim_next_job(worker_id: str, now):
    with transaction.atomic():
        job = (
            AttachmentAnalysisJob.objects.select_for_update(skip_locked=True)
            .filter(
                status=AttachmentAnalysisJobStatus.PENDING,
                available_at__lte=now,
            )
            .order_by("created_at", "id")
            .first()
        )
        if job is None:
            return None
        job.status = AttachmentAnalysisJobStatus.RUNNING
        job.attempts += 1
        job.started_at = now
        job.worker_id = worker_id[:80]
        job.finished_at = None
        job.last_error = ""
        job.save(
            update_fields=[
                "status",
                "attempts",
                "started_at",
                "worker_id",
                "finished_at",
                "last_error",
                "updated_at",
            ]
        )
        job.attachment.analysis_status = AttachmentAnalysisStatus.PROCESSING
        job.attachment.analysis_error = ""
        job.attachment.analysis_attempted_at = now
        job.attachment.save(
            update_fields=["analysis_status", "analysis_error", "analysis_attempted_at", "updated_at"]
        )
    return job


def _finish_job(job, *, status: str, error: str = "", now=None) -> bool:
    """Finalize a running job only if this worker still owns the current attempt."""
    now = now or timezone.now()
    last_error = (error or "")[:280]
    updated = AttachmentAnalysisJob.objects.filter(
        pk=job.pk,
        status=AttachmentAnalysisJobStatus.RUNNING,
        worker_id=job.worker_id,
        attempts=job.attempts,
    ).update(
        status=status,
        finished_at=now,
        last_error=last_error,
        updated_at=now,
    )
    if not updated:
        return False
    job.status = status
    job.finished_at = now
    job.last_error = last_error
    job.updated_at = now
    return True


def _job_is_current(job) -> bool:
    return AttachmentAnalysisJob.objects.filter(
        pk=job.pk,
        status=AttachmentAnalysisJobStatus.RUNNING,
        worker_id=job.worker_id,
        attempts=job.attempts,
    ).exists()


def process_analysis_job(job) -> bool:
    """Run one claimed job. Returns True when it succeeded.

    Extraction happens outside the DB transaction; applying results, finalizing
    the job and recording the event happen atomically only after re-checking
    that the job row still matches this worker/attempt. A stale worker that was
    requeued/expired mid-flight therefore cannot overwrite newer state or emit
    duplicate/completed events.
    """
    from .views import common as common_views

    if not _job_is_current(job):
        return False

    attachment_for_extraction = job.attachment
    analysis, reading_error, failure_detail = common_views.extract_attachment_analysis(
        attachment_for_extraction,
        analysis_payload_json=job.analysis_payload_json,
    )

    succeeded = False
    with transaction.atomic():
        locked_job = (
            AttachmentAnalysisJob.objects.select_for_update()
            .filter(pk=job.pk)
            .first()
        )
        if (
            locked_job is None
            or locked_job.status != AttachmentAnalysisJobStatus.RUNNING
            or locked_job.worker_id != job.worker_id
            or locked_job.attempts != job.attempts
        ):
            return False

        # Lock only the attachment row: PostgreSQL rejects FOR UPDATE on the
        # nullable side of the uploaded_by outer join.
        attachment = (
            Attachment.objects.select_for_update(of=("self",))
            .select_related("encounter__patient", "uploaded_by")
            .get(pk=job.attachment_id)
        )
        encounter = attachment.encounter
        now = timezone.now()

        if not reading_error:
            try:
                with transaction.atomic():
                    common_views.apply_detected_attachment_analysis(encounter, attachment, analysis)
            except Exception:
                reading_error = common_views.ANALYSIS_READ_ERROR
                failure_detail = common_views.ANALYSIS_READ_ERROR

        if reading_error:
            detail = failure_detail or reading_error
            finished = _finish_job(
                locked_job,
                status=AttachmentAnalysisJobStatus.FAILED,
                error=reading_error,
                now=now,
            )
            if not finished:
                return False
            common_views.save_attachment_analysis_status(
                attachment,
                AttachmentAnalysisStatus.FAILED,
                detail,
            )
            common_views.record_encounter_event(
                encounter,
                EncounterEventType.DOCUMENT,
                "Lectura automatica fallida",
                actor=attachment.uploaded_by,
                details=f"Archivo: {attachment.original_name}. {reading_error}",
                metadata={
                    "analysis_queued": True,
                    "analysis_error": reading_error,
                },
            )
            succeeded = False
        else:
            finished = _finish_job(
                locked_job,
                status=AttachmentAnalysisJobStatus.DONE,
                now=now,
            )
            if not finished:
                return False
            common_views.record_encounter_event(
                encounter,
                EncounterEventType.DOCUMENT,
                "Lectura automatica completada",
                actor=attachment.uploaded_by,
                details=f"Archivo: {attachment.original_name}. Datos detectados en segundo plano.",
                metadata={
                    "analysis_queued": True,
                    "analysis_source": analysis.get("source", "") if analysis else "",
                    "suggested_code": analysis.get("code", "") if analysis else "",
                },
            )
            succeeded = True

        job.status = locked_job.status
        job.finished_at = locked_job.finished_at
        job.last_error = locked_job.last_error
        job.updated_at = locked_job.updated_at
    return succeeded


def process_pending_analysis_jobs(limit: int = 20, worker_id: str = "") -> dict:
    """Drain up to ``limit`` pending jobs. Safe to call from cron or a long-lived worker."""
    worker = (worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}")[:80]
    stale = requeue_stale_analysis_jobs()
    processed = 0
    succeeded = 0
    failed = 0
    for _ in range(max(0, int(limit or 0))):
        job = _claim_next_job(worker, timezone.now())
        if job is None:
            break
        processed += 1
        if process_analysis_job(job):
            succeeded += 1
        else:
            failed += 1
    return {
        "processed": processed,
        "succeeded": succeeded,
        "failed": failed,
        "requeued": stale["requeued"],
        "expired": stale["expired"],
    }


def get_analysis_queue_stats() -> dict:
    stats = {}
    for status in AttachmentAnalysisJobStatus.values:
        stats[status] = AttachmentAnalysisJob.objects.filter(status=status).count()
    return stats
