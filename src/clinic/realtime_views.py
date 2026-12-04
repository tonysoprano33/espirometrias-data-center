import base64
import re
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .realtime import AGENDA_TOPIC, REVIEW_TOPIC, realtime_is_enabled


KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@lru_cache(maxsize=1)
def _crypto_dependencies():
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    return jwt, serialization, rsa


def _configured_issuer_and_key():
    issuer = getattr(settings, "CLINIC_REALTIME_ISSUER_URL", "").rstrip("/")
    key_id = getattr(settings, "CLINIC_REALTIME_JWT_KEY_ID", "")
    pem = getattr(settings, "CLINIC_REALTIME_JWT_PRIVATE_KEY", "")
    if not issuer.startswith("https://") or not KEY_ID_PATTERN.fullmatch(key_id) or not pem:
        return None, None, None
    _jwt, serialization, rsa = _crypto_dependencies()
    try:
        private_key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (TypeError, ValueError):
        return None, None, None
    if not isinstance(private_key, rsa.RSAPrivateKey) or private_key.key_size < 2048:
        return None, None, None
    return issuer, key_id, private_key


def _base64url_uint(value):
    byte_length = (value.bit_length() + 7) // 8
    raw = value.to_bytes(byte_length, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _jwks_document(key_id, private_key):
    numbers = private_key.public_key().public_numbers()
    return {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": key_id,
                "n": _base64url_uint(numbers.n),
                "e": _base64url_uint(numbers.e),
            }
        ]
    }


def _public_cache(response):
    response["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_GET
def realtime_openid_configuration(request):
    issuer, _key_id, _private_key = _configured_issuer_and_key()
    if not issuer:
        return HttpResponse(status=503)

    jwks_uri = f"{issuer}{reverse('clinic:realtime_jwks')}"
    return _public_cache(
        JsonResponse(
            {
                "issuer": issuer,
                "jwks_uri": jwks_uri,
                "response_types_supported": ["id_token"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "claims_supported": ["iss", "sub", "aud", "exp", "iat", "role"],
            }
        )
    )


@require_GET
def realtime_jwks(request):
    issuer, key_id, private_key = _configured_issuer_and_key()
    if not issuer:
        return HttpResponse(status=503)
    return _public_cache(JsonResponse(_jwks_document(key_id, private_key)))


@require_GET
@never_cache
@login_required
def realtime_token(request):
    if not realtime_is_enabled():
        return JsonResponse({"enabled": False}, status=404)

    user = request.user
    if not user.is_active:
        return JsonResponse({"error": "unauthorized"}, status=403)

    topics = []
    can_manage_agenda = user.has_perm("clinic.manage_agenda")
    can_review_medically = user.has_perm("clinic.review_medically")
    if can_manage_agenda:
        topics.append(AGENDA_TOPIC)
    if can_review_medically:
        topics.append(REVIEW_TOPIC)
    if not topics:
        return JsonResponse({"error": "forbidden"}, status=403)

    issuer, key_id, private_key = _configured_issuer_and_key()
    if not issuer:
        return JsonResponse({"enabled": False}, status=503)

    now = datetime.now(timezone.utc)
    claims = {
        "iss": issuer,
        "aud": "authenticated",
        "sub": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{issuer}/django-user/{user.pk}")),
        "role": "authenticated",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
        "clinic_agenda": can_manage_agenda,
        "clinic_review": can_review_medically,
    }
    try:
        jwt, _serialization, _rsa = _crypto_dependencies()
        token = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": key_id})
    except (TypeError, ValueError):
        return JsonResponse({"enabled": False}, status=503)

    response = JsonResponse(
        {
            "enabled": True,
            "url": settings.SUPABASE_URL.rstrip("/"),
            "publishableKey": settings.SUPABASE_REALTIME_PUBLISHABLE_KEY,
            "token": token,
            "expiresAt": claims["exp"],
            "topics": topics,
            "clientVersion": settings.CLINIC_CLIENT_VERSION,
        }
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response
