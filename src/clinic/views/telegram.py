from datetime import timedelta
import hmac
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ..models import Encounter, TelegramLink
from ..telegram_bot import (
    generate_link_code,
    has_active_doctor_links,
    process_telegram_update,
    send_result_to_telegram,
    telegram_bot_username,
    telegram_is_configured,
)


logger = logging.getLogger(__name__)


def _get_or_create_user_link(user):
    link, _created = TelegramLink.objects.get_or_create(user=user)
    return link


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
def telegram_settings(request):
    link = TelegramLink.objects.filter(user=request.user).first()

    if request.method == "POST":
        action = str(request.POST.get("action") or "").strip()
        if action == "generate_code":
            link = _get_or_create_user_link(request.user)
            minutes = max(1, int(getattr(settings, "TELEGRAM_LINK_CODE_MINUTES", 15) or 15))
            link.link_code = generate_link_code()
            link.link_code_expires_at = timezone.now() + timedelta(minutes=minutes)
            link.save(update_fields=["link_code", "link_code_expires_at", "updated_at"])
            messages.success(
                request,
                "Codigo generado. Abri el boton de Telegram o envia /start con el codigo desde tu Telegram.",
            )
            return redirect("clinic:telegram_settings")
        if action == "toggle_auto":
            link = _get_or_create_user_link(request.user)
            link.auto_send = str(request.POST.get("auto_send") or "").lower() in {"1", "true", "on", "yes"}
            link.save(update_fields=["auto_send", "updated_at"])
            messages.success(
                request,
                "Envio automatico activado." if link.auto_send else "Envio automatico desactivado.",
            )
            return redirect("clinic:telegram_settings")
        if action == "unlink":
            if link:
                link.chat_id = None
                link.linked_at = None
                link.telegram_username = ""
                link.telegram_name = ""
                link.link_code = ""
                link.link_code_expires_at = None
                link.save(
                    update_fields=[
                        "chat_id",
                        "linked_at",
                        "telegram_username",
                        "telegram_name",
                        "link_code",
                        "link_code_expires_at",
                        "updated_at",
                    ]
                )
                messages.success(request, "Telegram desvinculado de tu cuenta.")
            return redirect("clinic:telegram_settings")
        messages.error(request, "Accion no reconocida.")
        return redirect("clinic:telegram_settings")

    now = timezone.now()
    code_active = bool(link and link.link_code and link.link_code_expires_at and link.link_code_expires_at > now)
    bot_username = telegram_bot_username()
    deep_link = ""
    if code_active and bot_username:
        deep_link = f"https://t.me/{bot_username}?start={link.link_code}"
    return render(
        request,
        "clinic/telegram_settings.html",
        {
            "telegram_link": link,
            "telegram_configured": telegram_is_configured(),
            "telegram_bot_username": bot_username,
            "telegram_code_active": code_active,
            "telegram_deep_link": deep_link,
            "telegram_has_recipients": has_active_doctor_links(),
        },
    )


@login_required
@permission_required("clinic.review_medically", raise_exception=True)
@require_POST
def doctor_review_send_telegram(request, pk):
    encounter = get_object_or_404(
        Encounter.objects.select_related("patient", "spirometry_result").prefetch_related("attachments"),
        pk=pk,
    )
    result = send_result_to_telegram(encounter, actor=request.user, only_auto=False)
    if result.get("sent"):
        messages.success(request, result.get("message") or "Resultado enviado por Telegram.")
    else:
        messages.error(request, result.get("message") or "No se pudo enviar el resultado por Telegram.")

    next_url = str(request.POST.get("next") or "").strip()
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("clinic:doctor_review_detail", pk=encounter.pk)


@csrf_exempt
@require_POST
def telegram_webhook(request):
    if not telegram_is_configured():
        return JsonResponse({"ok": False, "message": "Telegram no configurado."}, status=503)
    expected_secret = str(getattr(settings, "TELEGRAM_WEBHOOK_SECRET", "") or "").strip()
    if not expected_secret:
        return JsonResponse(
            {"ok": False, "message": "Falta configurar TELEGRAM_WEBHOOK_SECRET."},
            status=503,
        )
    provided_secret = str(request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
    if not hmac.compare_digest(expected_secret, provided_secret):
        return JsonResponse({"ok": False, "message": "Secreto invalido."}, status=403)

    try:
        update = json.loads((request.body or b"").decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "message": "JSON invalido."}, status=400)
    if not isinstance(update, dict):
        return JsonResponse({"ok": False, "message": "Update invalido."}, status=400)

    try:
        process_telegram_update(update)
    except Exception:
        logger.exception("Error procesando update de Telegram.")
    return JsonResponse({"ok": True})
