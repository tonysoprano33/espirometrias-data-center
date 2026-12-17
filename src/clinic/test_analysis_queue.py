from datetime import date, time, timedelta
from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .analysis_queue import (
    _claim_next_job,
    _finish_job,
    enqueue_attachment_analysis,
    process_analysis_job,
    process_pending_analysis_jobs,
    requeue_stale_analysis_jobs,
)
from .models import (
    Attachment,
    AttachmentAnalysisJob,
    AttachmentAnalysisJobStatus,
    AttachmentAnalysisStatus,
    AttachmentKind,
    CoverageType,
    Encounter,
    EncounterEvent,
    EncounterStatus,
    Patient,
    StudyType,
)


def grant_clinic_permissions(user, *codenames):
    user.user_permissions.add(
        *Permission.objects.filter(codename__in=codenames, content_type__app_label="clinic")
    )


class AnalysisQueueTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="queue-test", password="secret123")
        grant_clinic_permissions(
            self.user,
            "review_medically",
            "manage_agenda",
            "manage_clinic_recycle_bin",
            "purge_clinical_data",
        )
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(full_name="PACIENTE, COLA", dni="30111222")
        self.encounter = Encounter.objects.create(
            patient=self.patient,
            encounter_date=date(2026, 6, 4),
            encounter_time=time(10, 0),
            study_type=StudyType.ESPIROMETRIA,
            coverage_type=CoverageType.PARTICULAR,
            status=EncounterStatus.PENDIENTE,
            created_by=self.user,
            updated_by=self.user,
        )
        self.media_dir = TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

    def test_queue_mode_upload_enqueues_without_inline_analysis(self):
        pdf_file = SimpleUploadedFile("estudio.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        with override_settings(CLINIC_ANALYSIS_MODE="queue"):
            with patch("clinic.views.review.analyze_result_attachment") as inline_analysis:
                response = self.client.post(
                    reverse("clinic:doctor_review_detail", args=[self.encounter.pk]),
                    {
                        "pdf_file": pdf_file,
                        "respiratory_result": "",
                        "analysis_payload_json": "",
                    },
                )

        self.assertRedirects(response, reverse("clinic:doctor_review_detail", args=[self.encounter.pk]))
        inline_analysis.assert_not_called()
        attachment = Attachment.objects.get(encounter=self.encounter, file_kind=AttachmentKind.PDF_RESULTADO)
        self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.QUEUED)
        job = AttachmentAnalysisJob.objects.get(attachment=attachment)
        self.assertEqual(job.status, AttachmentAnalysisJobStatus.PENDING)
        event = EncounterEvent.objects.filter(
            encounter=self.encounter,
            title="Resultado de espirometria cargado",
        ).latest("id")
        self.assertTrue(event.metadata.get("analysis_queued"))
        self.assertEqual(self.encounter.events.filter(title="Lectura automatica completada").count(), 0)

    def test_preview_api_in_queue_mode_reuses_pending_job(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="estudio.pdf",
            file="encounters/queue/estudio.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        with override_settings(CLINIC_ANALYSIS_MODE="queue"):
            with patch("clinic.views.review.build_spirometry_suggestion_from_pdf") as inline_analysis:
                response = self.client.post(
                    reverse("clinic:doctor_review_preview_api", args=[self.encounter.pk])
                )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["analysis_queued"])
        self.assertEqual(payload["file_status"]["key"], "queued")
        inline_analysis.assert_not_called()
        self.assertEqual(AttachmentAnalysisJob.objects.filter(attachment=attachment).count(), 1)

    def test_worker_processes_pending_job_and_updates_attachment_and_event(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="estudio.pdf",
            file="encounters/queue/estudio.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        enqueue_attachment_analysis(attachment, analysis_payload_json='{"text":"FVC 3.20"}')
        analysis = {
            "source": "server-pdf-text",
            "code": "N",
            "probability": 95,
            "summary": "95% probable N.",
            "values": {"fvc": {"best": 3.2}},
        }
        with override_settings(CLINIC_ANALYSIS_MODE="queue"):
            with patch(
                "clinic.views.common.build_analysis_for_uploaded_result",
                return_value=analysis,
            ):
                result = process_pending_analysis_jobs(limit=5, worker_id="test-worker")

        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["succeeded"], 1)
        attachment.refresh_from_db()
        self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.DETECTED)
        job = AttachmentAnalysisJob.objects.get(attachment=attachment)
        self.assertEqual(job.status, AttachmentAnalysisJobStatus.DONE)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.worker_id, "test-worker")
        self.assertEqual(job.analysis_payload_json, '{"text":"FVC 3.20"}')
        self.encounter.refresh_from_db()
        self.assertEqual(self.encounter.spirometry_result.suggested_code, "N")
        self.assertTrue(
            EncounterEvent.objects.filter(
                encounter=self.encounter,
                title="Lectura automatica completada",
            ).exists()
        )

    def test_worker_marks_failed_job_and_attachment(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="ilegible.pdf",
            file="encounters/queue/ilegible.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        enqueue_attachment_analysis(attachment)
        with patch(
            "clinic.views.common.build_analysis_for_uploaded_result",
            side_effect=RuntimeError("ocr boom"),
        ):
            result = process_pending_analysis_jobs(limit=5, worker_id="worker-fail")

        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["failed"], 1)
        attachment.refresh_from_db()
        self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.FAILED)
        self.assertIn("No se pudieron leer datos", attachment.analysis_error)
        job = AttachmentAnalysisJob.objects.get(attachment=attachment)
        self.assertEqual(job.status, AttachmentAnalysisJobStatus.FAILED)
        self.assertIn("No se pudieron leer datos", job.last_error)
        self.assertTrue(
            EncounterEvent.objects.filter(
                encounter=self.encounter,
                title="Lectura automatica fallida",
            ).exists()
        )

    def test_stale_running_jobs_are_requeued_or_expired(self):
        stale_attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="viejo.pdf",
            file="encounters/queue/viejo.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.PROCESSING,
        )
        stale_job = AttachmentAnalysisJob.objects.create(
            attachment=stale_attachment,
            status=AttachmentAnalysisJobStatus.RUNNING,
            attempts=1,
            started_at=timezone.now() - timedelta(minutes=30),
        )
        exhausted_attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.FOTO_RESULTADO,
            original_name="agotado.jpg",
            file="encounters/queue/agotado.jpg",
            mime_type="image/jpeg",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.PROCESSING,
        )
        exhausted_job = AttachmentAnalysisJob.objects.create(
            attachment=exhausted_attachment,
            status=AttachmentAnalysisJobStatus.RUNNING,
            attempts=3,
            started_at=timezone.now() - timedelta(minutes=30),
        )

        result = requeue_stale_analysis_jobs()

        self.assertEqual(result, {"requeued": 1, "expired": 1})
        stale_job.refresh_from_db()
        stale_attachment.refresh_from_db()
        exhausted_job.refresh_from_db()
        exhausted_attachment.refresh_from_db()
        self.assertEqual(stale_job.status, AttachmentAnalysisJobStatus.PENDING)
        self.assertIsNone(stale_job.started_at)
        self.assertEqual(stale_attachment.analysis_status, AttachmentAnalysisStatus.QUEUED)
        self.assertEqual(exhausted_job.status, AttachmentAnalysisJobStatus.FAILED)
        self.assertEqual(exhausted_attachment.analysis_status, AttachmentAnalysisStatus.FAILED)

    def test_enqueue_reuses_active_job_and_blocks_duplicate_active_jobs(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="activo.pdf",
            file="encounters/queue/activo.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        first = enqueue_attachment_analysis(attachment, '{"text":"uno"}')
        second = enqueue_attachment_analysis(attachment, '{"text":"dos"}')
        self.assertEqual(first.pk, second.pk)
        first.refresh_from_db()
        self.assertEqual(first.analysis_payload_json, '{"text":"dos"}')
        self.assertEqual(AttachmentAnalysisJob.objects.filter(attachment=attachment).count(), 1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AttachmentAnalysisJob.objects.create(attachment=attachment)

        claimed = _claim_next_job("worker-activo", timezone.now())
        self.assertEqual(claimed.pk, first.pk)
        reused = enqueue_attachment_analysis(attachment, '{"text":"tres"}')
        self.assertEqual(reused.pk, first.pk)
        attachment.refresh_from_db()
        self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.PROCESSING)
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, AttachmentAnalysisJobStatus.RUNNING)
        self.assertEqual(claimed.analysis_payload_json, '{"text":"dos"}')

    def test_stale_requeue_is_locked_and_applies_backoff(self):
        now = timezone.now()
        old_start = now - timedelta(minutes=30)
        attachments = []
        jobs = []
        for attempts in (1, 2, 3):
            attachment = Attachment.objects.create(
                encounter=self.encounter,
                file_kind=AttachmentKind.PDF_RESULTADO,
                original_name=f"stale-{attempts}.pdf",
                file=f"encounters/queue/stale-{attempts}.pdf",
                mime_type="application/pdf",
                uploaded_by=self.user,
                analysis_status=AttachmentAnalysisStatus.PROCESSING,
            )
            attachments.append(attachment)
            jobs.append(
                AttachmentAnalysisJob.objects.create(
                    attachment=attachment,
                    status=AttachmentAnalysisJobStatus.RUNNING,
                    attempts=attempts,
                    started_at=old_start,
                    worker_id=f"old-{attempts}",
                )
            )
        done_attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="done.pdf",
            file="encounters/queue/done.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.DETECTED,
        )
        done_job = AttachmentAnalysisJob.objects.create(
            attachment=done_attachment,
            status=AttachmentAnalysisJobStatus.DONE,
            attempts=1,
            started_at=old_start,
            finished_at=old_start + timedelta(minutes=1),
            worker_id="finished-worker",
        )

        result = requeue_stale_analysis_jobs(now=now)

        self.assertEqual(result, {"requeued": 2, "expired": 1})
        jobs[0].refresh_from_db()
        jobs[1].refresh_from_db()
        jobs[2].refresh_from_db()
        done_job.refresh_from_db()
        self.assertEqual(jobs[0].status, AttachmentAnalysisJobStatus.PENDING)
        self.assertEqual(jobs[1].status, AttachmentAnalysisJobStatus.PENDING)
        self.assertEqual(jobs[0].worker_id, "")
        self.assertEqual(jobs[2].status, AttachmentAnalysisJobStatus.FAILED)
        self.assertEqual(done_job.status, AttachmentAnalysisJobStatus.DONE)
        self.assertEqual(done_job.worker_id, "finished-worker")
        self.assertGreaterEqual((jobs[0].available_at - now).total_seconds(), 29)
        self.assertGreaterEqual((jobs[1].available_at - now).total_seconds(), 59)
        self.assertLessEqual((jobs[1].available_at - now).total_seconds(), 300)

    def test_stale_worker_cannot_overwrite_newer_attempt_or_duplicate_events(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="carrera.pdf",
            file="encounters/queue/carrera.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        enqueue_attachment_analysis(attachment)
        first_start = timezone.now()
        old_job = _claim_next_job("worker-old", first_start)
        self.assertIsNotNone(old_job)
        self.assertEqual(old_job.attempts, 1)

        requeued = requeue_stale_analysis_jobs(now=first_start + timedelta(minutes=30))
        self.assertEqual(requeued, {"requeued": 1, "expired": 0})
        new_start = first_start + timedelta(minutes=31)
        AttachmentAnalysisJob.objects.filter(pk=old_job.pk).update(available_at=new_start)
        new_job = _claim_next_job("worker-new", new_start)
        self.assertEqual(new_job.pk, old_job.pk)
        self.assertEqual(new_job.attempts, 2)

        analysis = {"source": "server-pdf-text", "code": "N"}
        with patch("clinic.views.common.build_analysis_for_uploaded_result", return_value=analysis):
            self.assertFalse(process_analysis_job(old_job))
            self.assertFalse(
                EncounterEvent.objects.filter(
                    encounter=self.encounter,
                    title="Lectura automatica completada",
                ).exists()
            )
            attachment.refresh_from_db()
            self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.PROCESSING)
            self.assertTrue(process_analysis_job(new_job))

        new_job.refresh_from_db()
        self.assertEqual(new_job.status, AttachmentAnalysisJobStatus.DONE)
        self.assertEqual(new_job.attempts, 2)
        self.assertEqual(new_job.worker_id, "worker-new")
        attachment.refresh_from_db()
        self.assertEqual(attachment.analysis_status, AttachmentAnalysisStatus.DETECTED)
        self.assertEqual(
            EncounterEvent.objects.filter(
                encounter=self.encounter,
                title="Lectura automatica completada",
            ).count(),
            1,
        )
        self.assertFalse(_finish_job(old_job, status=AttachmentAnalysisJobStatus.DONE))
        new_job.refresh_from_db()
        self.assertEqual(new_job.status, AttachmentAnalysisJobStatus.DONE)

    def test_management_command_reports_queue_stats(self):
        attachment = Attachment.objects.create(
            encounter=self.encounter,
            file_kind=AttachmentKind.PDF_RESULTADO,
            original_name="comando.pdf",
            file="encounters/queue/comando.pdf",
            mime_type="application/pdf",
            uploaded_by=self.user,
            analysis_status=AttachmentAnalysisStatus.UPLOADED,
        )
        enqueue_attachment_analysis(attachment)
        output = StringIO()
        with patch(
            "clinic.views.common.build_analysis_for_uploaded_result",
            return_value={"source": "browser", "code": "N", "values": {"fvc": {"best": 3.0}}},
        ):
            call_command("process_analysis_jobs", "--limit", "5", stdout=output)

        text = output.getvalue()
        self.assertIn("Lecturas procesadas: 1", text)
        self.assertIn("pendientes=0", text)
        self.assertIn("completados=1", text)

    def test_purge_recycle_bin_command_respects_auto_purge_and_supports_force(self):
        self.patient.soft_delete(deleted_by=self.user)
        Patient.all_objects.filter(pk=self.patient.pk).update(
            deleted_at=timezone.now() - timedelta(days=60)
        )

        output = StringIO()
        with override_settings(AUTO_PURGE_RECYCLE_BIN=False, RECYCLE_BIN_RETENTION_DAYS=30):
            call_command("purge_recycle_bin", stdout=output)
        self.assertIn("desactivada", output.getvalue())
        self.assertTrue(Patient.all_objects.filter(pk=self.patient.pk).exists())

        output = StringIO()
        with override_settings(AUTO_PURGE_RECYCLE_BIN=False, RECYCLE_BIN_RETENTION_DAYS=30):
            call_command("purge_recycle_bin", "--force", stdout=output)
        self.assertIn("Papelera purgada", output.getvalue())
        self.assertFalse(Patient.all_objects.filter(pk=self.patient.pk).exists())
