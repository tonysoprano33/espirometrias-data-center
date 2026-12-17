import calendar as month_calendar
import base64
from collections import Counter
from datetime import date, datetime, time as datetime_time, timedelta
import hashlib
import json
import mimetypes
from pathlib import Path
import re
from statistics import mean
from tempfile import NamedTemporaryFile
import unicodedata

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, F, Max, OuterRef, Prefetch, Subquery, Window
from django.db.models import Q
from django.db.models.functions import RowNumber
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from ..forms import (
    DoctorReviewForm,
    DrappImportForm,
    GRADE_TO_OBSTRUCTION_CODE,
    GRADE_TO_RESTRICTION_CODE,
    PatientForm,
    PatientDocumentUploadForm,
    QuickEncounterForm,
    ReferringPhysicianForm,
    RESULT_CODE_SUGGESTIONS,
    get_result_label_for_code,
    parse_result_code,
)
from ..file_utils import local_field_file_path
from ..models import (
    BRONCHODILATOR_WAIT_MINUTES,
    Attachment,
    AttachmentAnalysisStatus,
    AttachmentKind,
    CoverageType,
    Encounter,
    EncounterEvent,
    EncounterEventType,
    EncounterStatus,
    GeneratedReport,
    Patient,
    ReferringPhysician,
    ReportType,
    SpirometryResult,
    StudyType,
    VitalSigns,
    WalkTest,
)
from ..pdf_intake import (
    SPIROMETRY_ANALYSIS_VERSION,
    apply_snapshot_to_encounter_patient,
    build_analysis_from_browser_payload,
    build_spirometry_suggestion_from_pdf,
    build_uploaded_pdf_analysis,
    collapse_spaces,
    get_ocr_engine,
    ensure_pdf_preview_pages,
    ingest_pdf_attachment_into_patient,
    looks_like_profile_data,
    normalize_for_match,
)
from ..services import build_reports_for_encounter
from ..services import (
    DEFAULT_DOCTOR,
    build_walk_measurement_rows,
    build_walk_test_assessment,
    construir_informe_espirometria,
    formatear_dni,
    limpiar_entero,
    normalizar_medico,
    normalizar_patron,
)
from ..roles import WORK_MODES, fixed_work_mode_for_user, get_request_work_mode

SPANISH_MONTHS = [
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]


SPANISH_WEEKDAYS = ["Lun", "Mar", "Mie", "Jue", "Vie", "Sab", "Dom"]


def get_work_mode(request):
    return get_request_work_mode(request)


@login_required
@require_POST
def set_work_mode(request):
    fixed_mode = fixed_work_mode_for_user(request.user)
    if fixed_mode:
        if fixed_mode == "medico":
            return redirect("clinic:doctor_review_list")
        return redirect("clinic:dashboard")

    work_mode = str(request.POST.get("work_mode", "") or "").strip()
    if work_mode not in WORK_MODES:
        messages.error(request, "Modo de trabajo no valido.")
        return redirect("clinic:dashboard")

    request.session["clinic_work_mode"] = work_mode
    request.session.modified = True
    if work_mode == "medico" and request.user.has_perm("clinic.review_medically"):
        return redirect("clinic:doctor_review_list")
    return redirect("clinic:dashboard")


def require_any_clinic_permission(request, *permissions):
    if request.user.is_superuser or any(request.user.has_perm(permission) for permission in permissions):
        return
    raise PermissionDenied("No tenes permiso para realizar esta accion clinica.")


def media_url_prefix() -> str:
    media_url = str(settings.MEDIA_URL or "/media/")
    return media_url if media_url.startswith("/") else f"/{media_url}"


def is_result_image_attachment(attachment) -> bool:
    if not attachment or not getattr(attachment, "file", None):
        return False

    mime_type = str(getattr(attachment, "mime_type", "") or "").lower()
    extension = Path(str(getattr(attachment.file, "name", "") or "")).suffix.lower()
    return mime_type.startswith("image/") or extension in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


def build_pdf_preview_images(attachment, *, local_pdf_path=None):
    if not attachment or not getattr(attachment, "file", None):
        return []

    existing = ensure_pdf_preview_pages(
        attachment.file,
        attachment_id=attachment.pk,
        pdf_path=local_pdf_path,
    )

    if settings.USE_SUPABASE_STORAGE:
        return [
            {
                "index": index + 1,
                "url": f"data:image/png;base64,{base64.b64encode(image_path.read_bytes()).decode('ascii')}",
            }
            for index, image_path in enumerate(existing)
        ]

    prefix = media_url_prefix().rstrip("/")
    media_root = Path(settings.MEDIA_ROOT)
    return [
        {
            "index": index + 1,
            "url": f"{prefix}/{image_path.relative_to(media_root).as_posix()}",
        }
        for index, image_path in enumerate(existing)
    ]


def safe_attachment_url(attachment) -> str:
    if not attachment or not getattr(attachment, "file", None):
        return ""
    file_field = attachment.file
    if not getattr(file_field, "name", ""):
        return ""
    try:
        return file_field.url
    except Exception:
        return ""


def attachment_access_url(attachment) -> str:
    """Defer remote storage URL signing until the user actually opens the file."""
    if not attachment or not getattr(attachment, "pk", None):
        return ""
    return reverse("clinic:attachment_open", args=[attachment.pk])


@login_required
def attachment_open(request, pk):
    require_any_clinic_permission(request, "clinic.manage_agenda", "clinic.review_medically")
    attachment = get_object_or_404(Attachment.objects.select_related("encounter"), pk=pk)
    file_url = safe_attachment_url(attachment)
    if not file_url:
        raise Http404("Archivo no disponible.")
    response = redirect(file_url)
    response["Cache-Control"] = "private, no-store"
    return response


def build_result_preview_images(attachment, *, local_pdf_path=None, image_url=None):
    if not attachment or not getattr(attachment, "file", None):
        return []

    if is_result_image_attachment(attachment):
        url = image_url if image_url is not None else attachment_access_url(attachment)
        return [{"index": 1, "url": url}] if url else []
    return build_pdf_preview_images(attachment, local_pdf_path=local_pdf_path)


def normalize_identity_value(value: str) -> str:
    return normalize_for_match(collapse_spaces(value or ""))


def identity_digits(value: str) -> str:
    return re.sub(r"\D+", "", str(value or ""))


def has_complete_identity_document(value: str) -> bool:
    return len(identity_digits(value)) >= 7


def can_autofill_missing_identity(patient, snapshot: dict) -> bool:
    snapshot_dni = normalize_identity_value(snapshot.get("dni") or "")
    patient_dni = normalize_identity_value(getattr(patient, "dni", "") or "")
    return bool(snapshot_dni) and not has_complete_identity_document(patient_dni)


def snapshot_matches_patient(patient, snapshot: dict) -> bool:
    if not patient or not snapshot:
        return True

    snapshot_dni = normalize_identity_value(snapshot.get("dni") or "")
    patient_dni = normalize_identity_value(getattr(patient, "dni", "") or "")
    if snapshot_dni and patient_dni and has_complete_identity_document(patient_dni):
        return snapshot_dni == patient_dni
    if snapshot_dni and not has_complete_identity_document(patient_dni):
        return True

    snapshot_code = normalize_identity_value(snapshot.get("patient_code") or "")
    patient_code = normalize_identity_value(getattr(patient, "patient_code", "") or "")
    if snapshot_code and patient_code:
        return snapshot_code == patient_code

    snapshot_full_name = normalize_identity_value(
        snapshot.get("full_name")
        or f"{snapshot.get('last_name', '')} {snapshot.get('first_name', '')}"
    )
    patient_full_name = normalize_identity_value(getattr(patient, "full_name", "") or "")
    if snapshot_full_name and patient_full_name:
        return snapshot_full_name == patient_full_name
    return True


def get_latest_result_attachment(encounter):
    prefetched_attachments = getattr(encounter, "_prefetched_objects_cache", {}).get("attachments")
    if prefetched_attachments is not None:
        return next(
            (
                attachment
                for attachment in prefetched_attachments
                if attachment.file_kind in [AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO]
            ),
            None,
        )
    return (
        encounter.attachments.filter(file_kind__in=[AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO])
        .order_by("-created_at")
        .first()
    )


def classify_result_upload(uploaded_file):
    content_type = str(getattr(uploaded_file, "content_type", "") or "").lower()
    file_name = str(getattr(uploaded_file, "name", "") or "")
    extension = Path(file_name).suffix.lower()
    guessed_content_type = mimetypes.guess_type(file_name)[0] or ""

    is_pdf = content_type == "application/pdf" or extension == ".pdf" or guessed_content_type == "application/pdf"
    if is_pdf:
        return AttachmentKind.PDF_RESULTADO, "application/pdf"

    is_image = content_type.startswith("image/") or guessed_content_type.startswith("image/")
    if extension in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}:
        is_image = True
    if is_image:
        return AttachmentKind.FOTO_RESULTADO, content_type or guessed_content_type or "image/jpeg"

    raise ValueError("Subi un PDF o una imagen JPG, PNG o WEBP.")


def build_analysis_for_uploaded_result(attachment, analysis_payload_json: str = ""):
    if analysis_payload_json:
        analysis = build_analysis_from_browser_payload(analysis_payload_json)
        if analysis:
            return analysis

    if not attachment or not getattr(attachment, "file", None):
        return {}

    if attachment.file_kind == AttachmentKind.PDF_RESULTADO:
        with local_field_file_path(attachment.file) as attachment_path:
            return build_uploaded_pdf_analysis(str(attachment_path), attachment_id=attachment.pk)
    return {}


def analysis_has_detected_data(analysis: dict) -> bool:
    """Only call a file read when we actually extracted usable clinical data."""
    analysis = analysis or {}
    return bool(analysis.get("code") or analysis.get("values") or analysis.get("snapshot"))


def get_result_file_status(encounter, attachment=None) -> dict:
    """Return one unambiguous file state for review screens and API-free templates."""
    attachment = attachment or get_latest_result_attachment(encounter)
    if not attachment:
        return {
            "key": "missing",
            "label": "Sin archivo",
            "detail": "Todavía no se cargó el PDF o la foto del estudio.",
            "can_retry": False,
        }

    result = getattr(encounter, "spirometry_result", None)
    has_stored_reading = bool(
        result
        and (
            result.suggested_code
            or result.measured_values
            or result.extracted_source
        )
    )
    if attachment.analysis_status == AttachmentAnalysisStatus.FAILED:
        return {
            "key": "failed",
            "label": "Falló la lectura",
            "detail": attachment.analysis_error or "No se detectaron datos legibles. Podés reintentar la lectura.",
            "can_retry": True,
        }
    if attachment.analysis_status == AttachmentAnalysisStatus.QUEUED:
        return {
            "key": "queued",
            "label": "Lectura en cola",
            "detail": "El archivo está guardado y la lectura automática quedó en cola.",
            "can_retry": True,
        }
    if attachment.analysis_status == AttachmentAnalysisStatus.PROCESSING:
        return {
            "key": "processing",
            "label": "Procesando lectura",
            "detail": "Se están extrayendo datos del archivo en segundo plano.",
            "can_retry": False,
        }
    if get_result_code_from_encounter(encounter):
        return {
            "key": "resolved",
            "label": "Resultado médico guardado",
            "detail": "El archivo y el resultado final ya quedaron registrados.",
            "can_retry": False,
        }
    if attachment.analysis_status == AttachmentAnalysisStatus.DETECTED or has_stored_reading:
        return {
            "key": "detected",
            "label": "Datos detectados",
            "detail": "Datos leídos. Falta que el médico confirme el resultado final.",
            "can_retry": False,
        }
    return {
        "key": "uploaded",
        "label": "Archivo subido",
        "detail": "El archivo está guardado y todavía no tiene datos detectados.",
        "can_retry": True,
    }


def save_attachment_analysis_status(attachment, status, error_message=""):
    attachment.analysis_status = status
    attachment.analysis_error = error_message[:280]
    attachment.analysis_attempted_at = timezone.now()
    attachment.save(update_fields=["analysis_status", "analysis_error", "analysis_attempted_at", "updated_at"])


ANALYSIS_NO_DATA_READING_ERROR = "No se detectaron datos clínicos legibles."
ANALYSIS_NO_DATA_DETAIL = "No se detectaron datos clínicos legibles. Verificá el archivo y reintentá la lectura."
ANALYSIS_READ_ERROR = "No se pudieron leer datos automáticamente. El archivo quedó guardado y podés reintentar."


def extract_attachment_analysis(attachment, analysis_payload_json=""):
    """Run the expensive extraction/OCR step without mutating clinical state.

    Returns ``(analysis, reading_error, failure_detail)``. Keeping extraction
    side-effect free lets the queue worker verify job ownership before applying
    results, so a stale worker can never overwrite a newer attempt.
    """
    try:
        analysis = build_analysis_for_uploaded_result(attachment, analysis_payload_json=analysis_payload_json)
        if not analysis_has_detected_data(analysis):
            return {}, ANALYSIS_NO_DATA_READING_ERROR, ANALYSIS_NO_DATA_DETAIL
        return analysis, "", ""
    except Exception:
        return {}, ANALYSIS_READ_ERROR, ANALYSIS_READ_ERROR


def apply_detected_attachment_analysis(encounter, attachment, analysis):
    snapshot, changed_fields, patient_identity_mismatch = apply_profile_analysis_to_encounter(encounter, analysis)
    if analysis_has_detected_data(analysis):
        store_spirometry_analysis(encounter, analysis)
    save_attachment_analysis_status(attachment, AttachmentAnalysisStatus.DETECTED)
    return snapshot, changed_fields, patient_identity_mismatch


def analyze_result_attachment(encounter, attachment, analysis_payload_json=""):
    """Read an already-persisted upload without ever risking deletion of the source file."""
    try:
        analysis, reading_error, failure_detail = extract_attachment_analysis(
            attachment,
            analysis_payload_json=analysis_payload_json,
        )
        if reading_error:
            save_attachment_analysis_status(
                attachment,
                AttachmentAnalysisStatus.FAILED,
                failure_detail,
            )
            return {}, {}, [], False, reading_error

        snapshot, changed_fields, patient_identity_mismatch = apply_detected_attachment_analysis(
            encounter,
            attachment,
            analysis,
        )
        return analysis, snapshot, changed_fields, patient_identity_mismatch, ""
    except Exception:
        error_message = ANALYSIS_READ_ERROR
        save_attachment_analysis_status(attachment, AttachmentAnalysisStatus.FAILED, error_message)
        return {}, {}, [], False, error_message


def apply_result_code_to_spirometry(encounter, result_code: str):
    parsed = parse_result_code(result_code)
    pattern = ""
    obstruction_grade = ""
    restriction_grade = ""

    if parsed:
        pattern = parsed["pattern"]
        obstruction_grade = parsed["obstruction_grade"]
        restriction_grade = parsed["restriction_grade"]

    result, _ = SpirometryResult.objects.get_or_create(encounter=encounter)
    result.respiratory_pattern = pattern
    result.obstruction_grade = obstruction_grade
    result.restriction_grade = restriction_grade
    result.save()
    return result


def store_spirometry_analysis(encounter, analysis: dict):
    if not analysis:
        return None

    result, _ = SpirometryResult.objects.get_or_create(encounter=encounter)
    stored_values = dict(analysis.get("values") or {})
    stored_values["_analysis_version"] = SPIROMETRY_ANALYSIS_VERSION
    bronchodilator_reason = analysis.get("bronchodilator_reason", "") or ""
    if bronchodilator_reason:
        stored_values["_bronchodilator_reason"] = bronchodilator_reason
    result.measured_values = stored_values
    result.suggested_code = analysis.get("code", "") or ""
    result.suggested_probability = analysis.get("probability")
    result.suggested_summary = analysis.get("summary", "") or ""
    result.extracted_source = analysis.get("source", "") or ""
    result.suggested_bronchodilator_positive = (
        bool(analysis.get("bronchodilator_positive")) if "bronchodilator_positive" in analysis else None
    )
    result.suggested_bronchodilator_reason = bronchodilator_reason
    result.save(
        update_fields=[
            "measured_values",
            "suggested_code",
            "suggested_probability",
            "suggested_summary",
            "extracted_source",
            "suggested_bronchodilator_positive",
            "suggested_bronchodilator_reason",
            "updated_at",
        ]
    )
    return result


def apply_profile_analysis_to_encounter(encounter, analysis: dict):
    snapshot = (analysis or {}).get("snapshot") or {}
    if not snapshot:
        return {}, [], False

    snapshot_full_name = normalize_identity_value(
        snapshot.get("full_name")
        or f"{snapshot.get('last_name', '')} {snapshot.get('first_name', '')}"
    )
    patient_full_name = normalize_identity_value(getattr(encounter.patient, "full_name", "") or "")
    name_mismatch = bool(snapshot_full_name and patient_full_name and snapshot_full_name != patient_full_name)
    should_update_full_name = not name_mismatch or can_autofill_missing_identity(encounter.patient, snapshot)
    extracted_dni = identity_digits(snapshot.get("dni") or "")
    duplicate_dni_conflict = bool(
        extracted_dni
        and Patient.all_objects.filter(dni=extracted_dni).exclude(pk=encounter.patient_id).exists()
    )
    patient_identity_mismatch = duplicate_dni_conflict or not snapshot_matches_patient(encounter.patient, snapshot)
    changed_fields = []
    if not patient_identity_mismatch:
        _, changed_fields = apply_snapshot_to_encounter_patient(
            encounter,
            snapshot,
            update_full_name=should_update_full_name,
        )
        encounter.refresh_from_db()
    return snapshot, changed_fields, patient_identity_mismatch


def build_stored_suggestion_context(spirometry_result):
    if not spirometry_result or not spirometry_result.suggested_code:
        return None
    stored_summary = spirometry_result.suggested_summary or ""
    probability_phrase = (
        f"Calidad de lectura automatica: {spirometry_result.suggested_probability}%"
        if spirometry_result.suggested_probability is not None
        else ""
    )
    reason = stored_summary
    legacy_probability_phrase = (
        f"{spirometry_result.suggested_probability}% probable {spirometry_result.suggested_code}"
        if spirometry_result.suggested_probability is not None
        else ""
    )
    if legacy_probability_phrase and stored_summary.startswith(legacy_probability_phrase):
        reason = stored_summary[len(legacy_probability_phrase):].lstrip(". ").strip()
    stored_values = spirometry_result.measured_values or {}
    current_analysis = stored_values.get("_analysis_version") == SPIROMETRY_ANALYSIS_VERSION
    return {
        "code": spirometry_result.suggested_code,
        "reason": reason,
        "summary": stored_summary,
        "probability": spirometry_result.suggested_probability,
        "probability_phrase": probability_phrase,
        "values": stored_values,
        "source": spirometry_result.extracted_source or "",
        "bronchodilator_positive": current_analysis and bool(spirometry_result.suggested_bronchodilator_positive),
        "bronchodilator_reason": spirometry_result.suggested_bronchodilator_reason if current_analysis else "",
    }


def get_result_code_from_encounter(encounter) -> str:
    spirometry_result = getattr(encounter, "spirometry_result", None)
    if not spirometry_result:
        return ""
    if spirometry_result.respiratory_pattern == "Normal":
        return "N"
    if spirometry_result.respiratory_pattern == "Obstructivo":
        return GRADE_TO_OBSTRUCTION_CODE.get(spirometry_result.obstruction_grade, "")
    if spirometry_result.respiratory_pattern == "Restrictivo":
        return GRADE_TO_RESTRICTION_CODE.get(spirometry_result.restriction_grade, "")
    if spirometry_result.respiratory_pattern == "Mixto":
        restriction_code = GRADE_TO_RESTRICTION_CODE.get(spirometry_result.restriction_grade, "")
        obstruction_code = GRADE_TO_OBSTRUCTION_CODE.get(spirometry_result.obstruction_grade, "")
        if restriction_code and obstruction_code:
            return restriction_code + obstruction_code
        return "MIXTO"
    return ""


def get_result_label_from_encounter(encounter) -> str:
    return get_result_label_for_code(get_result_code_from_encounter(encounter))


def get_attendance_label(encounter) -> str:
    if encounter.attended:
        return "Atendido"
    if encounter.no_show:
        return "No llego"
    return "Esperado"


def get_status_badge_class(status: str) -> str:
    status = (status or "").strip()
    if status == EncounterStatus.PENDIENTE:
        return "pending"
    if status == EncounterStatus.CARGADA:
        return "waiting"
    if status == EncounterStatus.REVISADA:
        return "reviewed"
    if status == EncounterStatus.INFORME_GENERADO:
        return "generated"
    if status == EncounterStatus.ENTREGADA:
        return "done"
    if status == EncounterStatus.NO_LLEGO:
        return "missed"
    return "neutral"


def get_default_physician():
    return ReferringPhysician.objects.filter(is_default=True, active=True).first() or ReferringPhysician.objects.filter(
        active=True
    ).first()


def format_physician_display_name(raw_name: str) -> str:
    value = " ".join(str(raw_name or "").replace(".", " ").split()).strip(" ,")
    if not value:
        return ""
    upper_value = value.upper()
    prefix = "DR."
    if upper_value.startswith("DRA "):
        prefix = "DRA."
        value = value[4:].strip()
    elif upper_value.startswith("DR A "):
        prefix = "DRA."
        value = value[5:].strip()
    elif upper_value.startswith("DR "):
        value = value[3:].strip()
    lower_particles = {"de", "del", "la", "las", "los", "y"}

    def titlecase_piece(piece: str) -> str:
        return "-".join(part.capitalize() for part in piece.lower().split("-"))

    words = []
    for word in value.split():
        lowered = word.lower()
        if lowered in lower_particles:
            words.append(lowered)
        else:
            words.append(titlecase_piece(word))
    return f"{prefix} {' '.join(words)}"


def resolve_or_create_physician(raw_value: str):
    raw_text = collapse_spaces(raw_value)
    default_physician = get_default_physician()
    if not raw_text:
        return default_physician

    if raw_text.isdigit():
        physician = ReferringPhysician.objects.filter(pk=raw_text, active=True).first()
        if physician:
            return physician

    physician = ReferringPhysician.objects.filter(full_name__iexact=raw_text).first()
    if physician:
        if not physician.active:
            physician.active = True
            physician.save(update_fields=["active", "updated_at"])
        return physician

    formatted_name = format_physician_display_name(raw_text) or raw_text
    physician = ReferringPhysician.objects.filter(full_name__iexact=formatted_name).first()
    if physician:
        if not physician.active:
            physician.active = True
            physician.save(update_fields=["active", "updated_at"])
        return physician
    return ReferringPhysician.objects.create(full_name=formatted_name, active=True)


def record_encounter_event(encounter, event_type: str, title: str, actor=None, details: str = "", metadata=None):
    if not encounter or not getattr(encounter, "patient_id", None):
        return None
    return EncounterEvent.objects.create(
        encounter=encounter,
        patient=encounter.patient,
        actor=actor,
        event_type=event_type,
        title=title[:160],
        details=details,
        metadata=metadata or {},
    )


def get_recycle_bin_retention_days():
    return max(1, int(getattr(settings, "RECYCLE_BIN_RETENTION_DAYS", 30) or 30))


def purge_expired_recycle_bin(*, force=False):
    if not force and not getattr(settings, "AUTO_PURGE_RECYCLE_BIN", False):
        return {"encounters": 0, "patients": 0}
    retention_days = get_recycle_bin_retention_days()
    cutoff = timezone.now() - timedelta(days=retention_days)
    deleted_encounters = Encounter.all_objects.filter(deleted_at__isnull=False, deleted_at__lt=cutoff)
    deleted_patients = Patient.all_objects.filter(deleted_at__isnull=False, deleted_at__lt=cutoff)
    deleted_counts = {"encounters": deleted_encounters.count(), "patients": deleted_patients.count()}
    if deleted_encounters.exists():
        deleted_encounters.delete()
    if deleted_patients.exists():
        deleted_patients.delete()
    return deleted_counts


def soft_delete_encounter(encounter, *, actor=None, reason: str = "") -> bool:
    if not encounter or getattr(encounter, "deleted_at", None):
        return False
    record_encounter_event(
        encounter,
        EncounterEventType.UPDATED,
        "Atencion enviada a papelera",
        actor=actor,
        details=reason or "Se movio la atencion a la papelera.",
    )
    encounter.soft_delete(deleted_by=actor)
    return True


def soft_delete_patient(patient, *, actor=None, reason: str = "") -> bool:
    if not patient or getattr(patient, "deleted_at", None):
        return False
    for encounter in Encounter.all_objects.filter(patient=patient, deleted_at__isnull=True):
        record_encounter_event(
            encounter,
            EncounterEventType.UPDATED,
            "Atencion enviada a papelera",
            actor=actor,
            details=reason or f"Se movio a papelera junto con el paciente {patient.full_name}.",
        )
    patient.soft_delete(deleted_by=actor)
    return True


def restore_deleted_patient(patient) -> bool:
    if not patient or not getattr(patient, "deleted_at", None):
        return False
    patient.restore()
    return True


def restore_deleted_encounter(encounter) -> bool:
    if not encounter or not getattr(encounter, "deleted_at", None):
        return False
    if getattr(encounter.patient, "deleted_at", None):
        encounter.patient.restore(restore_batch=False)
    encounter.restore()
    return True


def sort_dashboard_encounters(encounters):
    attended_encounters = []
    pending_encounters = []

    for encounter in encounters:
        if encounter.attended and encounter.attended_at:
            attended_encounters.append(encounter)
        else:
            pending_encounters.append(encounter)

    attended_encounters.sort(
        key=lambda encounter: (
            encounter.attended_at,
            encounter.encounter_time or datetime_time(23, 59),
            encounter.created_at,
            encounter.pk,
        )
    )
    pending_encounters.sort(
        key=lambda encounter: (
            encounter.encounter_time or datetime_time(23, 59),
            encounter.created_at,
            encounter.pk,
        )
    )
    return attended_encounters + pending_encounters


def get_doctor_review_done_statuses():
    return {
        EncounterStatus.REVISADA,
        EncounterStatus.INFORME_GENERADO,
        EncounterStatus.ENTREGADA,
    }


def encounter_has_review_pdf(encounter) -> bool:
    has_attachment = getattr(encounter, "review_has_result_attachment", None)
    if has_attachment is not None:
        return has_attachment
    return bool(get_latest_result_attachment(encounter))


def review_result_attachments():
    return Attachment.objects.filter(
        encounter_id=OuterRef("pk"),
        file_kind__in=[AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO],
    )


def get_agenda_review_visual_state(encounter) -> str:
    if get_result_code_from_encounter(encounter):
        return "result-ready"
    if encounter_has_review_pdf(encounter):
        return "awaiting-review"
    return "neutral"


def get_review_spo2_tone(value, reference_value=None) -> str:
    try:
        so2_value = int(value)
    except (TypeError, ValueError):
        return "neutral"

    try:
        reference = int(reference_value)
    except (TypeError, ValueError):
        reference = None

    drop = reference - so2_value if reference is not None else 0
    if so2_value <= 88 or drop >= 6:
        return "alert"
    if so2_value <= 92 or drop >= 4:
        return "watch"
    return "ok"


def get_review_borg_tone(value) -> str:
    try:
        borg_value = int(value)
    except (TypeError, ValueError):
        return "neutral"
    if borg_value >= 7:
        return "alert"
    if borg_value >= 4:
        return "watch"
    return "ok"


def build_review_vitals_context(encounter) -> dict:
    vital = getattr(encounter, "vital_signs", None)
    walk = getattr(encounter, "walk_test", None)
    rest_so2 = getattr(vital, "so2_rest", None)
    post_so2 = getattr(vital, "so2_post", None)
    rest_fc = getattr(vital, "fc_rest", None)
    post_fc = getattr(vital, "fc_post", None)
    has_post_pair = post_so2 is not None and post_fc is not None
    has_walk_record = walk is not None
    borg_final = getattr(walk, "borg_final", None)
    walk_summary = {
        "has_data": has_walk_record or has_post_pair,
        "tone": "neutral",
        "label": "Datos de caminata incompletos",
        "reasons": [],
        "completed": getattr(walk, "completed", None) if walk else None,
        "stopped": getattr(walk, "stopped", None) if walk else None,
        "symptoms": getattr(walk, "symptoms", None) if walk else None,
        "borg_final": borg_final,
        "borg_tone": get_review_borg_tone(borg_final),
    }

    if has_walk_record and has_post_pair:
        assessment = build_walk_test_assessment(
            rest_so2,
            post_so2,
            completed=bool(getattr(walk, "completed", True)),
            stopped=bool(getattr(walk, "stopped", False)),
            symptoms=bool(getattr(walk, "symptoms", False)),
        )
        walk_summary["reasons"] = assessment.get("reasons", [])
        if not assessment["is_normal"]:
            walk_summary["tone"] = "alert"
            walk_summary["label"] = "Prueba con hallazgos a revisar"
        elif walk_summary["borg_tone"] == "alert":
            walk_summary["tone"] = "watch"
            walk_summary["label"] = "Prueba completada con esfuerzo alto"
        elif walk_summary["borg_tone"] == "watch":
            walk_summary["tone"] = "watch"
            walk_summary["label"] = "Prueba completada con esfuerzo moderado"
        else:
            walk_summary["tone"] = "ok"
            walk_summary["label"] = "Prueba realizada con normalidad"

    return {
        "has_data": vital_signs_have_data(vital),
        "rest": {
            "so2": rest_so2,
            "fc": rest_fc,
            "has_so2": rest_so2 is not None,
            "has_fc": rest_fc is not None,
            "so2_tone": get_review_spo2_tone(rest_so2),
        },
        "post": {
            "so2": post_so2,
            "fc": post_fc,
            "has_so2": post_so2 is not None,
            "has_fc": post_fc is not None,
            "so2_tone": get_review_spo2_tone(post_so2, rest_so2),
        },
        "walk": walk_summary,
    }


def build_doctor_review_queue(reference_date, current_encounter=None):
    pending_encounters = list(
        Encounter.objects.select_related("patient")
        .filter(Exists(review_result_attachments()), encounter_date=reference_date, attended=True)
        .exclude(status__in=get_doctor_review_done_statuses())
        .only("encounter_time", "patient__full_name")
        .order_by("attended_at", "encounter_time", "created_at")
    )

    current_index = None
    if current_encounter is not None:
        for index, item in enumerate(pending_encounters):
            if item.pk == current_encounter.pk:
                current_index = index
                break

    next_encounter = None
    if current_index is not None and current_index + 1 < len(pending_encounters):
        next_encounter = pending_encounters[current_index + 1]
    elif current_index is None and pending_encounters:
        next_encounter = pending_encounters[0]

    previous_encounter = None
    if current_index is not None and current_index > 0:
        previous_encounter = pending_encounters[current_index - 1]

    remaining_after_current = len(pending_encounters)

    return {
        "pending_encounters": pending_encounters,
        "pending_total": len(pending_encounters),
        "current_index": current_index,
        "current_is_pending": current_index is not None,
        "remaining_after_current": remaining_after_current,
        "previous_encounter": previous_encounter,
        "next_encounter": next_encounter,
    }


def build_mutual_cvl_result(pattern: str, obstruction_grade: str, restriction_grade: str) -> str:
    obstruction_grade = (obstruction_grade or "").strip().lower()
    restriction_grade = (restriction_grade or "").strip().lower()
    if pattern == "Normal":
        return "Normal"
    if pattern == "Obstructivo":
        if obstruction_grade == "leve":
            return "Levemente disminuida"
        if obstruction_grade in {"moderado", "moderada"}:
            return "Moderadamente disminuida"
        if obstruction_grade == "moderadamente severa":
            return "Moderadamente a severamente disminuida"
        return "Severamente disminuida"
    if pattern == "Restrictivo":
        if restriction_grade == "leve":
            return "Levemente reducida"
        if restriction_grade in {"moderado", "moderada"}:
            return "Moderadamente reducida"
        if restriction_grade == "moderadamente severa":
            return "Moderadamente a severamente reducida"
        return "Severamente reducida"
    return "Reducida (patron mixto)"


def is_ajax_request(request) -> bool:
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def sync_attendance_status(encounter):
    if encounter.attended:
        encounter.no_show = False
        if encounter.status in [EncounterStatus.PENDIENTE, EncounterStatus.NO_LLEGO]:
            encounter.status = EncounterStatus.CARGADA
    elif encounter.no_show:
        encounter.status = EncounterStatus.NO_LLEGO
    else:
        if encounter.status == EncounterStatus.NO_LLEGO:
            encounter.status = EncounterStatus.PENDIENTE


def vital_signs_have_data(vital_signs) -> bool:
    return any(
        getattr(vital_signs, field_name, None) is not None
        for field_name in ("so2_rest", "fc_rest", "so2_post", "fc_post")
    )


def rest_vital_signs_are_complete(vital_signs) -> bool:
    return getattr(vital_signs, "so2_rest", None) is not None and getattr(vital_signs, "fc_rest", None) is not None


def quick_form_has_clinical_data(cleaned_data) -> bool:
    has_complete_rest_vitals = cleaned_data.get("so2_rest") is not None and cleaned_data.get("fc_rest") is not None
    return has_complete_rest_vitals or bool(cleaned_data.get("respiratory_result"))


def mark_encounter_attended(encounter, request_user=None, details: str = "") -> bool:
    if encounter.attended and not encounter.no_show and encounter.status not in [
        EncounterStatus.PENDIENTE,
        EncounterStatus.NO_LLEGO,
    ]:
        return False
    previous_label = get_attendance_label(encounter)
    became_attended = not encounter.attended or encounter.no_show or encounter.attended_at is None
    encounter.attended = True
    encounter.no_show = False
    if became_attended:
        encounter.attended_at = timezone.now()
    sync_attendance_status(encounter)
    if request_user is not None:
        encounter.updated_by = request_user
    update_fields = ["attended", "attended_at", "no_show", "status", "updated_at"]
    if request_user is not None:
        update_fields.append("updated_by")
    encounter.save(update_fields=update_fields)

    if previous_label != get_attendance_label(encounter):
        record_encounter_event(
            encounter,
            EncounterEventType.ATTENDANCE,
            "Asistencia actualizada automaticamente",
            actor=request_user,
            details=details or f"Antes: {previous_label} | Ahora: {get_attendance_label(encounter)}",
        )
        return True
    return False


def assign_encounter_patient_by_dni(encounter, dni_value: str):
    dni = re.sub(r"\D", "", dni_value or "")
    patient = encounter.patient

    if not dni:
        if patient.dni:
            patient.dni = None
            patient.save(update_fields=["dni", "updated_at"])
        return patient, False

    existing_patient = Patient.all_objects.filter(dni=dni).exclude(pk=patient.pk).first()
    if existing_patient:
        raise ValueError(
            f"El DNI {formatear_dni(dni)} ya pertenece a {existing_patient.full_name}. "
            "No se modifico ni se movio esta atencion."
        )

    if patient.dni != dni:
        patient.dni = dni
        patient.save(update_fields=["dni", "updated_at"])
    return patient, False


def encounter_has_cycle_data(encounter) -> bool:
    vital = getattr(encounter, "vital_signs", None)
    return any(
        [
            getattr(vital, "so2_post", None) is not None,
            getattr(vital, "fc_post", None) is not None,
            bool(getattr(encounter, "walk_test", None)),
        ]
    )


def encounter_has_protected_history(encounter) -> bool:
    if encounter.status in {
        EncounterStatus.REVISADA,
        EncounterStatus.INFORME_GENERADO,
        EncounterStatus.ENTREGADA,
    }:
        return True
    return encounter.attachments.exists() or encounter.generated_reports.exists()


def get_latest_report_info(encounter):
    reports = list(encounter.generated_reports.all())
    if not reports:
        return {
            "latest_report_url": "",
            "latest_report_name": "",
            "complete_report_url": "",
            "complete_report_name": "",
            "mutual_report_url": "",
            "mutual_report_name": "",
            "detail_url": reverse("clinic:encounter_detail", args=[encounter.pk]),
        }

    # Tie-break equal timestamps (common on fast databases/coarse clocks) by PK so the
    # most recently inserted report always wins, regardless of prefetch ordering.
    reports.sort(key=lambda report: (report.created_at, report.pk), reverse=True)
    complete_report = next((report for report in reports if report.report_type == ReportType.COMPLETO), None)
    mutual_report = next((report for report in reports if report.report_type == ReportType.MUTUAL), None)
    latest_report = complete_report or reports[0]
    latest_attachment = getattr(latest_report, "attachment", None)
    complete_attachment = getattr(complete_report, "attachment", None)
    mutual_attachment = getattr(mutual_report, "attachment", None)
    latest_url = attachment_access_url(latest_attachment)
    latest_name = latest_attachment.original_name if latest_attachment else latest_report.report_type
    complete_url = attachment_access_url(complete_attachment)
    complete_name = complete_attachment.original_name if complete_attachment else ""
    mutual_url = attachment_access_url(mutual_attachment)
    mutual_name = mutual_attachment.original_name if mutual_attachment else ""
    return {
        "latest_report_url": latest_url,
        "latest_report_name": latest_name,
        "complete_report_url": complete_url,
        "complete_report_name": complete_name,
        "mutual_report_url": mutual_url,
        "mutual_report_name": mutual_name,
        "detail_url": reverse("clinic:encounter_detail", args=[encounter.pk]),
    }


def build_report_source_snapshot(encounter) -> dict:
    patient = encounter.patient
    vital = getattr(encounter, "vital_signs", None)
    walk = getattr(encounter, "walk_test", None)
    result = getattr(encounter, "spirometry_result", None)
    return {
        "patient": {
            "id": patient.pk,
            "full_name": patient.full_name,
            "dni": patient.dni or "",
            "birth_date": patient.birth_date.isoformat() if patient.birth_date else None,
            "gender": patient.gender,
        },
        "encounter": {
            "id": encounter.pk,
            "date": encounter.encounter_date.isoformat(),
            "time": encounter.encounter_time.isoformat() if encounter.encounter_time else None,
            "study_type": encounter.study_type,
            "coverage_type": encounter.coverage_type,
            "coverage_name": encounter.coverage_name,
            "referring_physician": getattr(encounter.referring_physician, "full_name", ""),
        },
        "vital_signs": {
            "so2_rest": getattr(vital, "so2_rest", None),
            "fc_rest": getattr(vital, "fc_rest", None),
            "so2_post": getattr(vital, "so2_post", None),
            "fc_post": getattr(vital, "fc_post", None),
        },
        "walk_test": {
            "distance_meters": getattr(walk, "distance_meters", None),
            "completed": getattr(walk, "completed", None),
            "stopped": getattr(walk, "stopped", None),
            "symptoms": getattr(walk, "symptoms", None),
            "borg_final": getattr(walk, "borg_final", None),
            "minute_readings": getattr(walk, "minute_readings", []) or [],
        },
        "spirometry": {
            "final_code": get_result_code_from_encounter(encounter),
            "pattern": getattr(result, "respiratory_pattern", ""),
            "obstruction_grade": getattr(result, "obstruction_grade", ""),
            "restriction_grade": getattr(result, "restriction_grade", ""),
            "bronchodilator_positive": bool(getattr(result, "bronchodilator_positive", False)),
            "suggested_code": getattr(result, "suggested_code", ""),
            "suggested_reading_quality": getattr(result, "suggested_probability", None),
            "measured_values": getattr(result, "measured_values", {}) or {},
        },
    }


def save_generated_report_artifacts(encounter, artifacts, user) -> int:
    generated_count = 0
    saved_attachments = []
    source_snapshot = build_report_source_snapshot(encounter)
    try:
        with transaction.atomic():
            for artifact in artifacts:
                attachment = Attachment(
                    encounter=encounter,
                    file_kind=artifact.file_kind,
                    original_name=artifact.filename,
                    mime_type=artifact.mime_type,
                    uploaded_by=user,
                )
                attachment.file.save(artifact.filename, ContentFile(artifact.bytes_content), save=False)
                saved_attachments.append(attachment)
                attachment.save()
                report_type = artifact.report_type
                if report_type not in [choice.value for choice in ReportType]:
                    report_type = ReportType.ESPIROMETRIA
                previous_report = (
                    GeneratedReport.objects.filter(encounter=encounter, report_type=report_type)
                    .order_by("-created_at")
                    .first()
                )
                GeneratedReport.objects.create(
                    encounter=encounter,
                    report_type=report_type,
                    attachment=attachment,
                    generated_by=user,
                    generator_version="web-v2-integrity",
                    source_snapshot=source_snapshot,
                    content_sha256=hashlib.sha256(artifact.bytes_content).hexdigest(),
                    supersedes=previous_report,
                )
                generated_count += 1
    except Exception:
        for attachment in saved_attachments:
            try:
                attachment.file.delete(save=False)
            except Exception:
                pass
        raise
    return generated_count


def build_report_artifacts_for_scope(encounter, scope: str):
    artifacts = build_reports_for_encounter(encounter, include_mutual=True if scope == "mutual" else None)
    if scope == "mutual":
        return [artifact for artifact in artifacts if artifact.report_type == ReportType.MUTUAL]
    return artifacts


def parse_optional_int(raw_value, *, min_value=0, max_value=None, label="Valor"):
    text = str(raw_value or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d+", text):
        raise ValueError(f"{label}: ingresa solo numeros enteros.")
    value = int(text)
    if value < min_value or (max_value is not None and value > max_value):
        upper = f" y {max_value}" if max_value is not None else ""
        raise ValueError(f"{label}: el valor debe estar entre {min_value}{upper}.")
    return value


def save_vitals_group_values(*, encounter_id, group_name, so2_raw, fc_raw, request_user):
    if group_name not in {"rest", "post"}:
        raise ValueError("Grupo de signos vitales invalido.")

    group_label = "reposo" if group_name == "rest" else "post caminata"
    so2_value = parse_optional_int(so2_raw, max_value=100, label=f"SO2 {group_label}")
    fc_value = parse_optional_int(fc_raw, max_value=300, label=f"FC {group_label}")

    with transaction.atomic():
        encounter = Encounter.objects.select_for_update().select_related("patient").get(pk=encounter_id)
        vital, _ = VitalSigns.objects.select_for_update().get_or_create(encounter=encounter)
        so2_field = f"so2_{group_name}"
        fc_field = f"fc_{group_name}"
        old_so2 = getattr(vital, so2_field)
        old_fc = getattr(vital, fc_field)
        setattr(vital, so2_field, so2_value)
        setattr(vital, fc_field, fc_value)
        vital.save(update_fields=[so2_field, fc_field, "updated_at"])

        now = timezone.now()
        encounter.updated_by = request_user
        encounter_update_fields = ["updated_by", "updated_at"]
        if group_name == "rest" and rest_vital_signs_are_complete(vital) and not encounter.first_vitals_recorded_at:
            encounter.first_vitals_recorded_at = now
            encounter_update_fields.append("first_vitals_recorded_at")
        if (
            group_name == "post"
            and encounter.study_type == StudyType.CICLOMETRIA
            and getattr(vital, "so2_post", None) is not None
            and getattr(vital, "fc_post", None) is not None
            and not encounter.discharged_at
        ):
            encounter.discharged_at = now
            encounter_update_fields.append("discharged_at")
        encounter.save(update_fields=encounter_update_fields)
        if (old_so2, old_fc) != (so2_value, fc_value):
            record_encounter_event(
                encounter,
                EncounterEventType.UPDATED,
                f"SO2 y FC en {group_label} actualizados",
                actor=request_user,
                details=(
                    f"Antes: {old_so2 if old_so2 is not None else '-'} / "
                    f"{old_fc if old_fc is not None else '-'} | Ahora: "
                    f"{so2_value if so2_value is not None else '-'} / "
                    f"{fc_value if fc_value is not None else '-'}"
                ),
                metadata={"group": group_name, "so2": so2_value, "fc": fc_value},
            )

        if group_name == "rest" and rest_vital_signs_are_complete(vital):
            mark_encounter_attended(
                encounter,
                request_user,
                details="Se marco como atendido al guardar SO2 y FC completos en reposo.",
            )
    return encounter


def get_operational_minutes(started_at, finished_at):
    """Return a non-negative rounded duration only when both operational marks exist."""
    if not started_at or not finished_at:
        return None
    elapsed_seconds = (finished_at - started_at).total_seconds()
    if elapsed_seconds < 0:
        return None
    return int(round(elapsed_seconds / 60))


def get_bronchodilator_timer_payload(encounter, *, now=None):
    now = now or timezone.now()
    started_at = encounter.bronchodilator_administered_at
    wait_minutes = BRONCHODILATOR_WAIT_MINUTES
    if not started_at:
        return {
            "bronchodilator_timer_active": False,
            "bronchodilator_timer_ready": False,
            "bronchodilator_timer_remaining_minutes": None,
            "bronchodilator_timer_label": "Bronco: sin marcar",
            "bronchodilator_wait_minutes": wait_minutes,
            "bronchodilator_timer_due_at": "",
        }

    due_at = started_at + timedelta(minutes=wait_minutes)
    elapsed_seconds = max(0, (now - started_at).total_seconds())
    elapsed_minutes = min(wait_minutes, int(elapsed_seconds // 60))
    is_ready = now >= due_at
    return {
        "bronchodilator_timer_active": True,
        "bronchodilator_timer_ready": is_ready,
        "bronchodilator_timer_remaining_minutes": wait_minutes - elapsed_minutes,
        "bronchodilator_timer_label": f"{elapsed_minutes} min" + (" (listo)" if is_ready else ""),
        "bronchodilator_wait_minutes": wait_minutes,
        "bronchodilator_timer_due_at": due_at.isoformat(timespec="milliseconds"),
    }


def build_operational_time_summary(encounters):
    """Summarize only fully timestamped operational stages for the selected period."""
    wait_minutes = []
    care_minutes = []
    total_minutes = []
    for encounter in encounters:
        wait = get_operational_minutes(encounter.waiting_started_at, encounter.first_vitals_recorded_at)
        care = get_operational_minutes(encounter.first_vitals_recorded_at, encounter.discharged_at)
        total = get_operational_minutes(encounter.waiting_started_at, encounter.discharged_at)
        if wait is not None:
            wait_minutes.append(wait)
        if care is not None:
            care_minutes.append(care)
        if total is not None:
            total_minutes.append(total)

    def average(values):
        return round(mean(values)) if values else None

    return {
        "waiting_average_minutes": average(wait_minutes),
        "care_average_minutes": average(care_minutes),
        "total_average_minutes": average(total_minutes),
        "waiting_samples": len(wait_minutes),
        "care_samples": len(care_minutes),
        "total_samples": len(total_minutes),
    }


def parse_optional_time(raw_value):
    text = str(raw_value or "").strip()
    if not text:
        return None
    text = text.replace(".", ":")
    if re.fullmatch(r"\d{1,2}", text):
        text = f"{text}:00"
    elif re.fullmatch(r"\d{3,4}", text):
        text = f"{text[:-2]}:{text[-2:]}"

    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    return datetime_time(hour, minute)


_DEFAULT_PHYSICIAN_UNSET = object()


def get_row_state_payload(encounter, *, default_physician=_DEFAULT_PHYSICIAN_UNSET):
    can_generate_report, report_block_reason = get_report_readiness(encounter)
    can_print_result, print_block_reason = get_print_readiness(encounter)
    inconsistency_flags = get_encounter_inconsistencies(encounter)
    vital = getattr(encounter, "vital_signs", None)
    current_physician = getattr(encounter, "referring_physician", None)
    if default_physician is _DEFAULT_PHYSICIAN_UNSET:
        default_physician = get_default_physician()
    prefetched_reports = getattr(encounter, "_prefetched_objects_cache", {}).get("generated_reports")
    has_generated_reports = (
        bool(prefetched_reports) if prefetched_reports is not None else encounter.generated_reports.exists()
    )
    waiting_minutes = get_operational_minutes(encounter.waiting_started_at, timezone.now())
    is_waiting = not encounter.attended and not encounter.no_show and encounter.waiting_started_at is not None
    payload = {
        "encounter_id": encounter.pk,
        "status": encounter.status,
        "status_css_class": get_status_badge_class(encounter.status),
        "review_visual_state": get_agenda_review_visual_state(encounter),
        "attended": encounter.attended,
        "no_show": encounter.no_show,
        "attendance_label": get_attendance_label(encounter),
        "attended_at": encounter.attended_at.isoformat() if encounter.attended_at else "",
        "waiting_started_at": encounter.waiting_started_at.isoformat() if encounter.waiting_started_at else "",
        "waiting_elapsed_minutes": waiting_minutes if is_waiting else None,
        "waiting_elapsed_label": f"Esperando {waiting_minutes} min" if is_waiting else "",
        "result_label": get_result_label_from_encounter(encounter),
        "result_code": get_result_code_from_encounter(encounter),
        "study_type": encounter.study_type,
        "coverage_type": encounter.coverage_type,
        "referring_physician": str(current_physician.pk) if current_physician else "",
        "referring_physician_name": current_physician.full_name if current_physician else "",
        "referring_physician_display": (
            current_physician.full_name if current_physician else getattr(default_physician, "full_name", DEFAULT_DOCTOR)
        ),
        "encounter_time": encounter.encounter_time.strftime("%H:%M") if encounter.encounter_time else "",
        "patient_name": encounter.patient.full_name,
        "patient_dni": encounter.patient.dni or "",
        "patient_dni_display": formatear_dni(encounter.patient.dni) if encounter.patient.dni else "Completar DNI",
        "medical_control_today": encounter.medical_control_today,
        "patient_url": reverse("clinic:patient_detail", args=[encounter.patient_id]),
        # The agenda action should open the native print dialog, not leave the
        # operator on an intermediate document-preview screen.
        "print_url": reverse("clinic:encounter_print", args=[encounter.pk]) + "?auto=1",
        "so2_rest": "" if getattr(vital, "so2_rest", None) is None else str(vital.so2_rest),
        "fc_rest": "" if getattr(vital, "fc_rest", None) is None else str(vital.fc_rest),
        "so2_post": "" if getattr(vital, "so2_post", None) is None else str(vital.so2_post),
        "fc_post": "" if getattr(vital, "fc_post", None) is None else str(vital.fc_post),
        "has_cycle_data": encounter_has_cycle_data(encounter),
        "can_generate_report": can_generate_report,
        "report_block_reason": report_block_reason,
        "can_print_result": can_print_result,
        "print_block_reason": print_block_reason,
        "inconsistencies": inconsistency_flags,
        "inconsistency_message": "Advertencias: " + " | ".join(inconsistency_flags) if inconsistency_flags else "",
        "has_generated_reports": has_generated_reports,
        "report_button_label": "Regenerar informe" if has_generated_reports else "Generar informe",
    }
    payload.update(get_bronchodilator_timer_payload(encounter))
    payload.update(get_latest_report_info(encounter))
    return payload


def get_row_state_payloads(encounters):
    default_physician = get_default_physician()
    return [
        get_row_state_payload(encounter, default_physician=default_physician)
        for encounter in encounters
    ]


def build_operational_alerts(encounters):
    """Build dashboard alerts from an already-loaded encounter collection."""
    encounters = unique_encounters_by_patient_day(encounters)
    pending_review = sum(1 for encounter in encounters if encounter.status == EncounterStatus.PENDIENTE)
    ready_for_report = 0
    missing_pdf = 0
    for encounter in encounters:
        can_generate, _ = get_report_readiness(encounter)
        prefetched_reports = getattr(encounter, "_prefetched_objects_cache", {}).get("generated_reports")
        has_generated_reports = (
            bool(prefetched_reports) if prefetched_reports is not None else encounter.generated_reports.exists()
        )
        if can_generate and not has_generated_reports:
            ready_for_report += 1
        if encounter.study_type == "Espirometria" and not get_latest_result_attachment(encounter):
            missing_pdf += 1
    return {
        "pending_review": pending_review,
        "ready_for_report": ready_for_report,
        "missing_pdf": missing_pdf,
        "no_show": sum(1 for encounter in encounters if encounter.no_show),
    }


def get_operational_alerts(queryset):
    if hasattr(queryset, "select_related"):
        encounters = queryset.select_related("patient", "spirometry_result", "vital_signs", "walk_test").prefetch_related(
            "attachments", "generated_reports"
        )
    else:
        encounters = queryset
    return build_operational_alerts(encounters)


def normalize_document_number(raw_value: str) -> str:
    digits = re.sub(r"\D+", "", str(raw_value or ""))
    return digits


def normalize_imported_name(raw_name: str) -> str:
    normalized = collapse_spaces(str(raw_name or ""))
    normalized = normalized.replace("@", " ")
    normalized = re.sub(r"(?<=[A-Za-zÁÉÍÓÚÜÑáéíóúüñ])\d[\d/.\-]*", "", normalized)
    normalized = re.sub(r"\b\d[\d/.\-]*\b", " ", normalized)
    normalized = re.sub(r"[^A-Za-zÁÉÍÓÚÜÑáéíóúüñ, ]+", " ", normalized)
    normalized = re.sub(r"\s*,\s*", ", ", normalized)
    normalized = re.sub(r",\s*,+", ", ", normalized)
    normalized = collapse_spaces(normalized.replace(" ,", ","))
    normalized = normalized.strip(" ,")
    normalized_upper = normalized.upper()
    prefix_match = re.match(
        r"^([A-ZÁÉÍÓÚÜÑ]{1,2})\s+([A-ZÁÉÍÓÚÜÑ' ]+, [A-ZÁÉÍÓÚÜÑ' ]+)$",
        normalized_upper,
    )
    if prefix_match and prefix_match.group(1) in {"O", "OR", "Q", "C"}:
        normalized_upper = prefix_match.group(2).strip()
    return normalized_upper


def normalize_patient_identity_name(raw_name: str) -> str:
    return normalize_for_match(normalize_imported_name(raw_name))


def _encounter_dedupe_rank(encounter):
    printable_ready, _ = get_report_readiness(encounter, ignore_attendance=True)
    vital = getattr(encounter, "vital_signs", None)
    result_code = get_result_code_from_encounter(encounter)
    has_reports = getattr(encounter, "dedupe_has_generated_report", None)
    if has_reports is None:
        prefetched_reports = getattr(encounter, "_prefetched_objects_cache", {}).get("generated_reports")
        has_reports = bool(prefetched_reports) if prefetched_reports is not None else encounter.generated_reports.exists()
    status_rank = {
        EncounterStatus.ENTREGADA: 5,
        EncounterStatus.INFORME_GENERADO: 4,
        EncounterStatus.REVISADA: 3,
        EncounterStatus.CARGADA: 2,
        EncounterStatus.PENDIENTE: 1,
        EncounterStatus.NO_LLEGO: 0,
    }.get(encounter.status, 0)
    vital_completeness = sum(
        1
        for value in (
            getattr(vital, "so2_rest", None),
            getattr(vital, "fc_rest", None),
            getattr(vital, "so2_post", None),
            getattr(vital, "fc_post", None),
        )
        if value is not None
    )
    return (
        1 if printable_ready else 0,
        1 if has_reports else 0,
        1 if encounter.attended else 0,
        1 if not encounter.no_show else 0,
        1 if bool(result_code) else 0,
        vital_completeness,
        status_rank,
    )


def unique_encounters_by_patient_day(encounters):
    unique = []
    seen_identity_keys = {}
    for encounter in encounters:
        patient = getattr(encounter, "patient", None)
        if not patient:
            unique.append(encounter)
            continue
        day_key = encounter.encounter_date.isoformat() if encounter.encounter_date else ""
        dni = normalize_document_number(getattr(patient, "dni", "") or "")
        name_key = normalize_patient_identity_name(getattr(patient, "full_name", "") or "")
        identity_key = (day_key, "dni", dni) if dni else ((day_key, "name", name_key) if name_key else None)
        if not identity_key:
            unique.append(encounter)
            continue

        previous = seen_identity_keys.get(identity_key)
        if previous is None:
            # Most agenda rows are already unique. Delay the expensive comparison
            # until an actual duplicate is found.
            seen_identity_keys[identity_key] = (None, encounter)
            unique.append(encounter)
            continue

        previous_rank, previous_encounter = previous
        if previous_rank is None:
            previous_rank = _encounter_dedupe_rank(previous_encounter)
        current_rank = _encounter_dedupe_rank(encounter)
        if current_rank > previous_rank:
            previous_index = unique.index(previous_encounter)
            unique[previous_index] = encounter
            seen_identity_keys[identity_key] = (current_rank, encounter)
        else:
            seen_identity_keys[identity_key] = (previous_rank, previous_encounter)
    return unique


def get_encounter_inconsistencies(encounter):
    patient = encounter.patient
    vital = getattr(encounter, "vital_signs", None)
    flags = []

    if (
        encounter.study_type == StudyType.ESPIROMETRIA
        and not (patient.dni or patient.patient_code or patient.birth_date)
        and encounter_has_review_pdf(encounter)
    ):
        flags.append("Resultado incompleto: faltan identificadores del paciente")

    if vital:
        impossible_values = []
        if vital.so2_rest is not None and (vital.so2_rest < 50 or vital.so2_rest > 100):
            impossible_values.append("SO2 reposo")
        if vital.so2_post is not None and (vital.so2_post < 50 or vital.so2_post > 100):
            impossible_values.append("SO2 post")
        if vital.fc_rest is not None and (vital.fc_rest < 20 or vital.fc_rest > 300):
            impossible_values.append("FC reposo")
        if vital.fc_post is not None and (vital.fc_post < 20 or vital.fc_post > 300):
            impossible_values.append("FC post")
        if impossible_values:
            flags.append("Valores imposibles: " + ", ".join(impossible_values))

    return flags


def get_report_readiness(encounter, *, ignore_attendance=False):
    if encounter.no_show and not ignore_attendance:
        return False, "No llego"

    patient = encounter.patient
    vital = getattr(encounter, "vital_signs", None)
    result_code = get_result_code_from_encounter(encounter)

    missing = []
    if not str(getattr(patient, "full_name", "") or "").strip():
        missing.append("nombre")
    if not str(getattr(patient, "dni", "") or "").strip():
        missing.append("DNI")
    if getattr(vital, "so2_rest", None) is None:
        missing.append("SO2 reposo")
    if getattr(vital, "fc_rest", None) is None:
        missing.append("FC reposo")
    if encounter.study_type == "Ciclometria":
        if getattr(vital, "so2_post", None) is None:
            missing.append("SO2 post")
        if getattr(vital, "fc_post", None) is None:
            missing.append("FC post")
    if not result_code:
        missing.append("resultado")

    if missing:
        return False, "Completar: " + ", ".join(missing)
    return True, ""


def get_print_readiness(encounter, *, ignore_attendance=False):
    if encounter.no_show and not ignore_attendance:
        return False, "No llego"

    patient = encounter.patient
    result_code = get_result_code_from_encounter(encounter)

    missing = []
    if not str(getattr(patient, "full_name", "") or "").strip():
        missing.append("nombre")
    if not str(getattr(patient, "dni", "") or "").strip():
        missing.append("DNI")
    if not result_code:
        missing.append("resultado")

    if missing:
        return False, "Completar: " + ", ".join(missing)
    return True, ""
