"""Telegram bot integration for medical review results.

The bot sends the study photo (first PDF page or uploaded image) with patient
data to linked doctor accounts and lets the doctor pick the final result code
with inline buttons. The selected code is saved through the same clinical
fields used by the web review screen, so the web reflects it immediately.
"""

from __future__ import annotations

from io import BytesIO
import json
import logging
import re
import secrets
import uuid
import urllib.error
import urllib.request

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from PIL import Image

from .file_utils import local_field_file_path
from .forms import RESULT_CODE_SUGGESTIONS, parse_result_code
from .models import (
    AttachmentKind,
    Encounter,
    EncounterEvent,
    EncounterEventType,
    EncounterStatus,
    TelegramDispatchStatus,
    TelegramDispatchTrigger,
    TelegramLink,
    TelegramResultDispatch,
)
from .services import formatear_dni


logger = logging.getLogger(__name__)

MAIN_CODE_ORDER = ["N", "OL", "OM", "OMS", "OS", "RL", "RM", "RMS", "RS"]
MIXED_CODE_ORDER = [
    code
    for code, _label in RESULT_CODE_SUGGESTIONS
    if code not in MAIN_CODE_ORDER and code != "MIXTO"
]
CODE_BUTTON_LABELS = {
    "N": "N Normal",
    "OL": "OL Leve",
    "OM": "OM Moderada",
    "OMS": "OMS Mod. severa",
    "OS": "OS Severa",
    "RL": "RL Leve",
    "RM": "RM Moderada",
    "RMS": "RMS Mod. severa",
    "RS": "RS Severa",
}

LINK_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
HELP_TEXT = (
    "Para vincular tu cuenta de medico:\n"
    "1. Entra a la web y abri la seccion Telegram.\n"
    "2. Genera un codigo de vinculacion.\n"
    "3. Envia aca /start CODIGO (o usa el boton de la web).\n\n"
    "Cuando recibas un resultado vas a poder elegir N, OL, OM, OMS, OS, RL, "
    "RM, RMS, RS o un mixto con los botones del mensaje."
)

ALREADY_LINKED_TEXT = (
    "Tu Telegram ya esta vinculado con la cuenta {username}. "
    "No necesitas generar otro codigo. "
    "Para desconectarte envia /disconnect."
)

DISCONNECTED_TEXT = (
    "Listo. Tu Telegram quedo desvinculado de la cuenta {username}. "
    "Ya no vas a recibir resultados aca.\n\n"
    "Para volver a conectarte, genera un codigo nuevo en la web "
    "(seccion Telegram) y envia /start CODIGO."
)


class TelegramAPIError(Exception):
    """Raised when Telegram rejects a request or cannot be reached."""


def telegram_is_configured() -> bool:
    return bool(str(getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip())


def telegram_bot_username() -> str:
    return str(getattr(settings, "TELEGRAM_BOT_USERNAME", "") or "").strip().lstrip("@")


def generate_link_code() -> str:
    return "".join(secrets.choice(LINK_CODE_ALPHABET) for _ in range(8))


def normalize_link_code(raw_value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw_value or "").upper())


def _form_value(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _build_multipart(fields: dict, files: dict):
    boundary = f"----ClinicEspiroTelegram{uuid.uuid4().hex}"
    chunks = []
    for name, value in (fields or {}).items():
        if value is None:
            continue
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(_form_value(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for name, file_info in (files or {}).items():
        filename, content_type, content = file_info
        safe_filename = str(filename or "archivo").replace('"', "").replace("\r", "").replace("\n", "")
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                f'filename="{safe_filename}"\r\nContent-Type: {content_type or "application/octet-stream"}\r\n\r\n'
            ).encode("utf-8")
        )
        chunks.append(bytes(content or b""))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), boundary


def telegram_api_call(method: str, payload: dict | None = None, files: dict | None = None, timeout: int = 15):
    """Call the Telegram Bot API. Kept as one small seam so tests can mock it."""
    token = str(getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip()
    if not token:
        raise TelegramAPIError("Telegram no esta configurado en el servidor.")
    base_url = str(getattr(settings, "TELEGRAM_API_BASE_URL", "https://api.telegram.org") or "https://api.telegram.org").rstrip("/")
    url = f"{base_url}/bot{token}/{method}"
    payload = payload or {}

    if files:
        body, boundary = _build_multipart(payload, files)
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    else:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
    headers.setdefault("User-Agent", "ClinicaEspiroBot/1.0")
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            raw_error = error.read().decode("utf-8", errors="replace")
            parsed_error = json.loads(raw_error)
            detail = parsed_error.get("description") or raw_error
        except Exception:
            detail = str(error)
        raise TelegramAPIError(f"Telegram rechazo {method}: {detail or error}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise TelegramAPIError(f"No se pudo conectar con Telegram: {error}") from error

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise TelegramAPIError("Respuesta invalida de Telegram.") from error
    if not data.get("ok"):
        raise TelegramAPIError(data.get("description") or f"Telegram rechazo {method}.")
    return data.get("result")


def send_telegram_message(chat_id, text: str, reply_markup: dict | None = None):
    payload = {"chat_id": chat_id, "text": text[:4096]}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return telegram_api_call("sendMessage", payload=payload)


def latest_result_attachment(encounter):
    return (
        encounter.attachments.filter(
            file_kind__in=[AttachmentKind.PDF_RESULTADO, AttachmentKind.FOTO_RESULTADO]
        )
        .order_by("-created_at")
        .first()
    )


def is_result_image_attachment(attachment) -> bool:
    if not attachment or not getattr(attachment, "file", None):
        return False
    mime_type = str(getattr(attachment, "mime_type", "") or "").lower()
    name = str(getattr(attachment.file, "name", "") or "").lower()
    return mime_type.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"))


def encounter_result_code(encounter) -> str:
    from .views.common import get_result_code_from_encounter

    return get_result_code_from_encounter(encounter) or ""


def _to_jpeg_bytes(image: Image.Image) -> bytes:
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.split()[-1])
        image = background
    elif image.mode != "RGB":
        image = image.convert("RGB")
    image.thumbnail((1600, 1600))
    output = BytesIO()
    image.save(output, format="JPEG", quality=85, optimize=True)
    return output.getvalue()


def build_result_photo_bytes(attachment) -> bytes | None:
    """Return a JPEG suitable for Telegram sendPhoto, or None if it cannot render."""
    if not attachment or not getattr(attachment, "file", None):
        return None
    if is_result_image_attachment(attachment):
        with local_field_file_path(attachment.file) as local_path:
            with Image.open(local_path) as image:
                return _to_jpeg_bytes(image)
    if attachment.file_kind != AttachmentKind.PDF_RESULTADO:
        return None
    import pypdfium2

    with local_field_file_path(attachment.file) as local_path:
        document = pypdfium2.PdfDocument(str(local_path))
        try:
            page = document[0]
            try:
                bitmap = page.render(scale=2.2)
                image = bitmap.to_pil()
                return _to_jpeg_bytes(image)
            finally:
                page.close()
        finally:
            document.close()


def build_result_document_bytes(attachment):
    """Return (bytes, filename, content_type) for the original attachment."""
    if not attachment or not getattr(attachment, "file", None):
        raise TelegramAPIError("El archivo del resultado no esta disponible.")
    with local_field_file_path(attachment.file) as local_path:
        content = local_path.read_bytes()
    filename = str(getattr(attachment, "original_name", "") or "resultado")
    if "." not in filename:
        filename += ".pdf" if attachment.file_kind == AttachmentKind.PDF_RESULTADO else ".jpg"
    content_type = str(getattr(attachment, "mime_type", "") or "")
    if not content_type:
        content_type = "application/pdf" if filename.lower().endswith(".pdf") else "image/jpeg"
    return content, filename, content_type


def build_result_caption(encounter, result_code: str = "") -> str:
    patient = encounter.patient
    date_text = encounter.encounter_date.strftime("%d/%m/%Y")
    if encounter.encounter_time:
        date_text += f" {encounter.encounter_time.strftime('%H:%M')}"
    dni_text = formatear_dni(patient.dni) if patient.dni else "Sin DNI"
    lines = [
        "Resultado de espirometria",
        f"Paciente: {patient.full_name}",
        f"DNI: {dni_text}",
        f"Fecha: {date_text}",
        f"Estudio: {encounter.study_type} | {encounter.coverage_type}",
    ]
    if result_code:
        lines.append(f"Resultado guardado: {result_code}")
    else:
        lines.append("Resultado: pendiente. Elegi una opcion con los botones.")
    return "\n".join(lines)[:1024]


def build_result_keyboard(encounter_id: int) -> dict:
    def button(code: str) -> dict:
        return {
            "text": CODE_BUTTON_LABELS.get(code, code),
            "callback_data": f"r:{encounter_id}:{code}",
        }

    rows = [
        [button("N")],
        [button("OL"), button("OM"), button("OMS"), button("OS")],
        [button("RL"), button("RM"), button("RMS"), button("RS")],
        [{"text": "Mixto (combinado) >", "callback_data": f"m:{encounter_id}"}],
    ]
    return {"inline_keyboard": rows}


def build_result_saved_keyboard(encounter_id: int) -> dict:
    return {
        "inline_keyboard": [
            [{"text": "Volver a dar resultado", "callback_data": f"e:{encounter_id}"}],
        ]
    }


def build_mixed_keyboard(encounter_id: int) -> dict:
    rows = []
    for index in range(0, len(MIXED_CODE_ORDER), 4):
        rows.append(
            [
                {"text": code, "callback_data": f"r:{encounter_id}:{code}"}
                for code in MIXED_CODE_ORDER[index:index + 4]
            ]
        )
    rows.append([{"text": "< Volver", "callback_data": f"b:{encounter_id}"}])
    return {"inline_keyboard": rows}


def active_doctor_links(*, only_auto: bool = False):
    queryset = TelegramLink.objects.filter(
        chat_id__isnull=False,
        linked_at__isnull=False,
        user__is_active=True,
    ).select_related("user")
    if only_auto:
        queryset = queryset.filter(auto_send=True)
    links = []
    for link in queryset:
        user = link.user
        if user.is_superuser or user.has_perm("clinic.review_medically"):
            links.append(link)
    return links


def has_active_doctor_links(*, only_auto: bool = False) -> bool:
    return bool(active_doctor_links(only_auto=only_auto))


def _record_dispatch_event(encounter, *, actor, attachment, sent: int, failed: int, trigger: str):
    if not sent and not failed:
        return None
    title = "Resultado enviado por Telegram" if sent else "Fallo el envio por Telegram"
    details = f"Enviados: {sent}. Fallidos: {failed}."
    if trigger == TelegramDispatchTrigger.AUTO:
        details += " Envio automatico."
    return EncounterEvent.objects.create(
        encounter=encounter,
        patient=encounter.patient,
        actor=actor,
        event_type=EncounterEventType.DOCUMENT,
        title=title,
        details=details,
        metadata={
            "source": "telegram",
            "trigger": trigger,
            "sent": sent,
            "failed": failed,
            "attachment_id": attachment.pk if attachment else None,
        },
    )


def _send_photo_or_document(link, attachment, photo_bytes: bytes | None, caption: str, keyboard: dict):
    reply_markup = {"inline_keyboard": keyboard["inline_keyboard"]}
    photo_error = None
    if photo_bytes:
        try:
            result = telegram_api_call(
                "sendPhoto",
                payload={
                    "chat_id": link.chat_id,
                    "caption": caption,
                    "reply_markup": reply_markup,
                },
                files={"photo": ("resultado.jpg", "image/jpeg", photo_bytes)},
            )
            return result, "photo"
        except TelegramAPIError as error:
            photo_error = error
            logger.warning("Telegram sendPhoto failed for encounter attachment %s: %s", attachment.pk, error)

    content, filename, content_type = build_result_document_bytes(attachment)
    try:
        result = telegram_api_call(
            "sendDocument",
            payload={
                "chat_id": link.chat_id,
                "caption": caption,
                "reply_markup": reply_markup,
            },
            files={"document": (filename, content_type, content)},
        )
        return result, "document"
    except TelegramAPIError:
        if photo_error:
            raise photo_error
        raise


def send_result_to_telegram(encounter, *, actor=None, only_auto: bool = False) -> dict:
    """Send the study result to linked doctors (all or only auto-send ones)."""
    trigger = TelegramDispatchTrigger.AUTO if only_auto else TelegramDispatchTrigger.MANUAL
    if not telegram_is_configured():
        return {
            "ok": False,
            "sent": 0,
            "failed": 0,
            "message": "Telegram no esta configurado en el servidor (falta TELEGRAM_BOT_TOKEN).",
        }

    attachment = latest_result_attachment(encounter)
    if not attachment:
        return {
            "ok": False,
            "sent": 0,
            "failed": 0,
            "message": "No hay un PDF o foto cargado para enviar al doctor.",
        }

    links = active_doctor_links(only_auto=only_auto)
    if not links:
        if only_auto:
            return {"ok": True, "sent": 0, "failed": 0, "skipped": True, "message": ""}
        return {
            "ok": False,
            "sent": 0,
            "failed": 0,
            "message": "Ningun medico tiene Telegram vinculado. Pedile que lo configure en la seccion Telegram.",
        }

    caption = build_result_caption(encounter, encounter_result_code(encounter))
    keyboard = build_result_keyboard(encounter.pk)
    photo_bytes = None
    try:
        photo_bytes = build_result_photo_bytes(attachment)
    except Exception as error:
        logger.warning("No se pudo preparar la foto para Telegram (attachment %s): %s", attachment.pk, error)

    sent = 0
    failed = 0
    skipped = 0
    errors = []
    for link in links:
        if only_auto and TelegramResultDispatch.objects.filter(
            encounter=encounter,
            attachment=attachment,
            doctor=link.user,
            chat_id=link.chat_id,
            status=TelegramDispatchStatus.SENT,
        ).exists():
            skipped += 1
            continue
        dispatch = TelegramResultDispatch(
            encounter=encounter,
            attachment=attachment,
            doctor=link.user,
            sent_by=actor,
            chat_id=link.chat_id,
            trigger=trigger,
            status=TelegramDispatchStatus.ERROR,
        )
        try:
            result, _delivery = _send_photo_or_document(link, attachment, photo_bytes, caption, keyboard)
            message_id = result.get("message_id") if isinstance(result, dict) else None
            dispatch.message_id = message_id
            dispatch.status = TelegramDispatchStatus.SENT
            dispatch.error_message = ""
            dispatch.save()
            sent += 1
        except Exception as error:
            dispatch.error_message = str(error)[:280]
            dispatch.save()
            failed += 1
            errors.append(str(error))
            logger.warning("No se pudo enviar el resultado por Telegram a %s: %s", link.chat_id, error)

    if sent or failed:
        _record_dispatch_event(
            encounter,
            actor=actor,
            attachment=attachment,
            sent=sent,
            failed=failed,
            trigger=trigger,
        )

    if sent:
        message = f"Resultado enviado por Telegram ({sent} destinatario{'s' if sent != 1 else ''})."
        if failed:
            message += f" Fallaron {failed}."
        return {"ok": True, "sent": sent, "failed": failed, "skipped": skipped, "message": message}
    if skipped and not failed:
        return {"ok": True, "sent": 0, "failed": 0, "skipped": skipped, "message": ""}
    message = errors[0] if errors else "No se pudo enviar el resultado por Telegram."
    return {"ok": False, "sent": 0, "failed": failed, "skipped": skipped, "message": message}


def auto_send_result_to_telegram(encounter, *, actor=None) -> dict:
    """Best-effort automatic send; never breaks the upload/review flow."""
    try:
        if not telegram_is_configured():
            return {"ok": True, "sent": 0, "failed": 0, "skipped": True}
        if not active_doctor_links(only_auto=True):
            return {"ok": True, "sent": 0, "failed": 0, "skipped": True}
        return send_result_to_telegram(encounter, actor=actor, only_auto=True)
    except Exception as error:
        logger.exception("Error en envio automatico por Telegram: %s", error)
        return {"ok": False, "sent": 0, "failed": 1, "message": str(error)}


def save_result_from_telegram(encounter, link: TelegramLink, result_code: str) -> str:
    parsed = parse_result_code(result_code)
    if parsed is None or not parsed["canonical_code"]:
        raise ValueError("Resultado invalido.")

    from .views.common import (
        apply_result_code_to_spirometry,
        get_attendance_label,
        get_result_code_from_encounter,
        record_encounter_event,
    )

    apply_result_code_to_spirometry(encounter, parsed["canonical_code"])
    previous_attendance_label = get_attendance_label(encounter)
    now = timezone.now()
    encounter.attended = True
    if encounter.attended_at is None:
        encounter.attended_at = now
    encounter.no_show = False
    encounter.status = EncounterStatus.REVISADA
    encounter.updated_by = link.user
    encounter.validated_by = link.user
    encounter.validated_at = now
    encounter.save(
        update_fields=[
            "attended",
            "attended_at",
            "no_show",
            "status",
            "updated_by",
            "validated_by",
            "validated_at",
            "updated_at",
        ]
    )
    if previous_attendance_label != get_attendance_label(encounter):
        record_encounter_event(
            encounter,
            EncounterEventType.ATTENDANCE,
            "Asistencia actualizada automaticamente",
            actor=link.user,
            details="Se marco como atendido al guardar la revision medica desde Telegram.",
        )
    record_encounter_event(
        encounter,
        EncounterEventType.REVIEW,
        "Revision medica validada desde Telegram",
        actor=link.user,
        details=f"Resultado validado: {get_result_code_from_encounter(encounter) or parsed['canonical_code']}",
        metadata={"source": "telegram", "chat_id": link.chat_id},
    )
    return parsed["canonical_code"]


def _linked_doctor_for_chat(chat_id):
    link = (
        TelegramLink.objects.select_related("user")
        .filter(chat_id=chat_id, linked_at__isnull=False, user__is_active=True)
        .first()
    )
    if not link:
        return None
    user = link.user
    if not (user.is_superuser or user.has_perm("clinic.review_medically")):
        return None
    return link


def _link_chat_with_code(code: str, chat_id, from_user: dict):
    normalized = normalize_link_code(code)
    if not normalized:
        return None, "Falta el codigo. Genera uno nuevo desde la web (seccion Telegram)."
    now = timezone.now()
    link = (
        TelegramLink.objects.select_related("user")
        .filter(link_code=normalized, link_code_expires_at__gt=now)
        .first()
    )
    if not link:
        return None, "Codigo invalido o vencido. Genera uno nuevo desde la web (seccion Telegram)."
    username = str(from_user.get("username") or "")[:120]
    full_name = " ".join(
        part for part in [str(from_user.get("first_name") or ""), str(from_user.get("last_name") or "")] if part
    )[:200]
    with transaction.atomic():
        TelegramLink.objects.filter(chat_id=chat_id).exclude(pk=link.pk).update(
            chat_id=None,
            linked_at=None,
            telegram_username="",
            telegram_name="",
        )
        link.chat_id = chat_id
        link.telegram_username = username
        link.telegram_name = full_name
        link.linked_at = now
        link.link_code = ""
        link.link_code_expires_at = None
        link.save(
            update_fields=[
                "chat_id",
                "telegram_username",
                "telegram_name",
                "linked_at",
                "link_code",
                "link_code_expires_at",
                "updated_at",
            ]
        )
    return link, (
        f"Listo. Tu Telegram quedo vinculado con la cuenta {link.user.get_username()}. "
        "Cuando se cargue un resultado lo vas a recibir aca y podes elegir el resultado con los botones."
    )


def _link_for_chat(chat_id):
    return (
        TelegramLink.objects.select_related("user")
        .filter(chat_id=chat_id, linked_at__isnull=False)
        .first()
    )


def _disconnect_chat(chat_id):
    links = list(
        TelegramLink.objects.select_related("user").filter(chat_id=chat_id, linked_at__isnull=False)
    )
    if not links:
        return None
    username = links[0].user.get_username()
    TelegramLink.objects.filter(chat_id=chat_id).update(
        chat_id=None,
        linked_at=None,
        telegram_username="",
        telegram_name="",
        link_code="",
        link_code_expires_at=None,
    )
    return username


def _handle_message(message: dict):
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return
    text = str(message.get("text") or "").strip()
    from_user = message.get("from") or {}
    lowered = text.lower()
    command = lowered.split(maxsplit=1)[0].split("@", 1)[0]

    if command == "/disconnect" or command == "/desvincular":
        username = _disconnect_chat(chat_id)
        if username:
            send_telegram_message(chat_id, DISCONNECTED_TEXT.format(username=username))
        else:
            send_telegram_message(chat_id, "Este Telegram no esta vinculado a ninguna cuenta.\n\n" + HELP_TEXT)
        return

    if command == "/start":
        parts = text.split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ""
        if code:
            _link, reply = _link_chat_with_code(code, chat_id, from_user)
            send_telegram_message(chat_id, reply)
            return
        link = _link_for_chat(chat_id)
        if link:
            send_telegram_message(chat_id, ALREADY_LINKED_TEXT.format(username=link.user.get_username()))
        else:
            send_telegram_message(chat_id, HELP_TEXT)
        return
    if command == "/id":
        send_telegram_message(chat_id, f"Tu chat ID de Telegram es {chat_id}.")
        return

    link = _link_for_chat(chat_id)
    if link:
        send_telegram_message(chat_id, ALREADY_LINKED_TEXT.format(username=link.user.get_username()))
        return
    send_telegram_message(chat_id, HELP_TEXT)


def _safe_answer_callback(callback_id, text: str = "", show_alert: bool = False):
    if not callback_id:
        return
    try:
        telegram_api_call(
            "answerCallbackQuery",
            payload={
                "callback_query_id": callback_id,
                "text": str(text or "")[:200],
                "show_alert": bool(show_alert),
            },
        )
    except Exception as error:
        logger.warning("No se pudo responder callback de Telegram: %s", error)


def _handle_callback_query(callback: dict):
    callback_id = callback.get("id")
    data = str(callback.get("data") or "")
    message = callback.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    message_id = message.get("message_id")
    if not chat_id or not message_id:
        _safe_answer_callback(callback_id)
        return

    link = _linked_doctor_for_chat(chat_id)
    if not link:
        _safe_answer_callback(
            callback_id,
            "Tu Telegram no esta vinculado a una cuenta medica. Vinculalo desde la web (seccion Telegram).",
            True,
        )
        return

    parts = data.split(":")
    if len(parts) < 2:
        _safe_answer_callback(callback_id)
        return
    action = parts[0]
    try:
        encounter_id = int(parts[1])
    except (TypeError, ValueError):
        _safe_answer_callback(callback_id, "Solicitud invalida.", True)
        return

    if action in {"m", "b"}:
        encounter = Encounter.objects.filter(pk=encounter_id, deleted_at__isnull=True).only("pk").first()
        if not encounter:
            _safe_answer_callback(callback_id, "La atencion ya no existe.", True)
            return
        keyboard = build_mixed_keyboard(encounter_id) if action == "m" else build_result_keyboard(encounter_id)
        try:
            telegram_api_call(
                "editMessageReplyMarkup",
                payload={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "reply_markup": {"inline_keyboard": keyboard["inline_keyboard"]},
                },
            )
        except Exception as error:
            logger.warning("No se pudo editar el teclado de Telegram: %s", error)
        _safe_answer_callback(callback_id)
        return

    if action == "e":
        encounter = (
            Encounter.objects.select_related("patient", "spirometry_result")
            .filter(pk=encounter_id, deleted_at__isnull=True)
            .first()
        )
        if not encounter:
            _safe_answer_callback(callback_id, "La atencion ya no existe.", True)
            return
        keyboard = build_result_keyboard(encounter_id)
        current_code = encounter_result_code(encounter)
        caption = build_result_caption(encounter, current_code) + "\n\nElegi el nuevo resultado con los botones."
        try:
            telegram_api_call(
                "editMessageCaption",
                payload={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "caption": caption[:1024],
                    "reply_markup": {"inline_keyboard": keyboard["inline_keyboard"]},
                },
            )
        except Exception as error:
            logger.warning("No se pudo reabrir la seleccion de resultado en Telegram: %s", error)
        _safe_answer_callback(callback_id)
        return

    if action == "r" and len(parts) >= 3:
        code = parts[2]
        encounter = (
            Encounter.objects.select_related("patient", "spirometry_result")
            .filter(pk=encounter_id, deleted_at__isnull=True)
            .first()
        )
        if not encounter:
            _safe_answer_callback(callback_id, "La atencion ya no existe.", True)
            return
        parsed = parse_result_code(code)
        if parsed is None or not parsed["canonical_code"]:
            _safe_answer_callback(callback_id, "Resultado invalido.", True)
            return
        try:
            canonical = save_result_from_telegram(encounter, link, parsed["canonical_code"])
        except Exception as error:
            logger.exception("No se pudo guardar el resultado desde Telegram: %s", error)
            _safe_answer_callback(callback_id, "No se pudo guardar el resultado. Intenta de nuevo.", True)
            return
        _safe_answer_callback(callback_id, f"Resultado guardado: {canonical}")
        caption = build_result_caption(encounter, canonical) + "\n\nGuardado desde Telegram."
        keyboard = build_result_saved_keyboard(encounter_id)
        try:
            telegram_api_call(
                "editMessageCaption",
                payload={
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "caption": caption[:1024],
                    "reply_markup": {"inline_keyboard": keyboard["inline_keyboard"]},
                },
            )
        except Exception as error:
            logger.warning("No se pudo actualizar el mensaje de Telegram: %s", error)
        return

    _safe_answer_callback(callback_id)


def process_telegram_update(update: dict):
    if not isinstance(update, dict):
        return
    message = update.get("message") or update.get("edited_message")
    if message:
        _handle_message(message)
        return
    callback = update.get("callback_query")
    if callback:
        _handle_callback_query(callback)
