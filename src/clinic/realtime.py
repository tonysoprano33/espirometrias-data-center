import json
import logging
from contextvars import ContextVar
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction


logger = logging.getLogger(__name__)

AGENDA_TOPIC = "clinic:agenda"
REVIEW_TOPIC = "clinic:review-queue"
_pending_topics = ContextVar("clinic_realtime_pending_topics", default=None)


def realtime_is_enabled():
    if not getattr(settings, "CLINIC_REALTIME_ENABLED", False):
        return False

    supabase_url = getattr(settings, "SUPABASE_URL", "")
    issuer_url = getattr(settings, "CLINIC_REALTIME_ISSUER_URL", "")
    try:
        supabase_parts = urlsplit(supabase_url)
    except ValueError:
        return False
    return bool(
        supabase_parts.scheme == "https"
        and supabase_parts.hostname
        and getattr(settings, "SUPABASE_REALTIME_PUBLISHABLE_KEY", "")
        and getattr(settings, "SUPABASE_REALTIME_PUBLISH_KEY", "")
        and issuer_url.startswith("https://")
        and getattr(settings, "CLINIC_REALTIME_JWT_PRIVATE_KEY", "")
        and getattr(settings, "CLINIC_REALTIME_JWT_KEY_ID", "")
    )


def publish_invalidation(topics):
    """Publish only a generic invalidation; never include patient data."""
    if not realtime_is_enabled():
        return False

    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    unique_topics = sorted(set(topics).intersection({AGENDA_TOPIC, REVIEW_TOPIC}))
    if not unique_topics:
        return False

    key = settings.SUPABASE_REALTIME_PUBLISH_KEY
    messages = [
        {"topic": topic, "event": "state_changed", "payload": {"version": 1}}
        for topic in unique_topics
    ]
    body = json.dumps({"messages": messages}, separators=(",", ":")).encode("utf-8")
    request = Request(
        f"{settings.SUPABASE_URL.rstrip('/')}/realtime/v1/api/broadcast",
        data=body,
        headers={
            "apikey": key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=0.75) as response:
            return 200 <= response.status < 300
    except HTTPError as error:
        logger.warning("clinic_realtime_publish_failed status=%s", error.code)
    except (TimeoutError, URLError, OSError) as error:
        logger.warning("clinic_realtime_publish_failed error=%s", type(error).__name__)
    return False


def queue_invalidation(topic):
    if topic not in {AGENDA_TOPIC, REVIEW_TOPIC} or not realtime_is_enabled():
        return

    pending = _pending_topics.get()
    if pending is not None:
        pending.add(topic)
        return

    # Model updates outside an HTTP request still publish after their transaction commits.
    transaction.on_commit(lambda: publish_invalidation({topic}), robust=True)


class ClinicRealtimeInvalidationMiddleware:
    """Batch invalidations from one request and publish after its database work commits."""

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _publish_after_commit(topics):
        if topics:
            topic_snapshot = tuple(sorted(topics))
            transaction.on_commit(
                lambda: publish_invalidation(topic_snapshot),
                robust=True,
            )

    def __call__(self, request):
        pending = set()
        token = _pending_topics.set(pending)
        try:
            response = self.get_response(request)
        except Exception:
            _pending_topics.reset(token)
            raise
        _pending_topics.reset(token)

        response["X-Clinic-Server-Version"] = settings.CLINIC_CLIENT_VERSION
        response["X-Clinic-Client-Version"] = (
            request.headers.get("X-Clinic-Client-Version") or "legacy"
        )
        if pending and response.status_code < 500:
            self._publish_after_commit(pending)
        return response
