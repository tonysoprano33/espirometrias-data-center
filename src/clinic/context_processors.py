from django.conf import settings
from django.urls import reverse

from .realtime import realtime_is_enabled
from .roles import fixed_work_mode_for_user, get_request_work_mode, work_mode_label


def current_work_mode(request):
    mode = get_request_work_mode(request)
    return {
        "current_work_mode": mode,
        "current_work_mode_label": work_mode_label(mode),
        "is_fixed_role_session": bool(fixed_work_mode_for_user(request.user)),
    }


def clinic_realtime(request):
    enabled = bool(
        getattr(request.user, "is_authenticated", False)
        and realtime_is_enabled()
        and (
            request.user.has_perm("clinic.manage_agenda")
            or request.user.has_perm("clinic.review_medically")
        )
    )
    config = {
        "tokenUrl": reverse("clinic:realtime_token"),
        "clientVersion": settings.CLINIC_CLIENT_VERSION,
    } if enabled else None
    return {
        "clinic_realtime_config": config,
        "clinic_client_version": settings.CLINIC_CLIENT_VERSION,
        "clinic_speculation_rules_enabled": bool(
            getattr(settings, "CLINIC_SPECULATION_RULES", False)
        ),
    }
