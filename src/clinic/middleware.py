import secrets

from django.conf import settings


class SecurityHeadersMiddleware:
    """Add defence-in-depth headers while keeping local OCR/PDF tooling working."""

    def __init__(self, get_response):
        self.get_response = get_response

    def _build_csp(self, nonce):
        # All browser vendors (pdf.js, Supabase SDK, Tesseract.js and traineddata)
        # are self-hosted under /static/vendor, so no third-party CDN is required.
        # Tesseract's embedded WASM is fetched as a data: URL by the worker.
        connect_sources = ["'self'", "data:"]
        supabase_url = getattr(settings, "SUPABASE_URL", "")
        if supabase_url:
            host = supabase_url.replace("https://", "").replace("http://", "").strip("/")
            if host:
                connect_sources.extend([f"https://{host}", f"wss://{host}"])
        # 'wasm-unsafe-eval' permits WebAssembly compilation (Tesseract core)
        # without enabling JavaScript eval.
        script_sources = ["'self'", f"'nonce-{nonce}'", "'wasm-unsafe-eval'"]
        style_sources = ["'self'"]
        return "; ".join(
            [
                "default-src 'self'",
                "script-src " + " ".join(script_sources),
                "style-src " + " ".join(style_sources),
                "img-src 'self' data: blob:",
                "font-src 'self' data:",
                "worker-src 'self' blob:",
                "frame-src 'self' blob:",
                "connect-src " + " ".join(connect_sources),
                "object-src 'none'",
                "base-uri 'self'",
                "form-action 'self'",
                "frame-ancestors 'none'",
            ]
        )

    def __call__(self, request):
        nonce = secrets.token_urlsafe(16)
        request.csp_nonce = nonce
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", self._build_csp(nonce))
        response.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        user = getattr(request, "user", None)
        content_type = (response.get("Content-Type") or "").split(";")[0].strip().lower()
        if (
            getattr(user, "is_authenticated", False)
            and content_type in {"text/html", "application/json"}
            and "no-store" not in (response.get("Cache-Control") or "")
        ):
            # Clinical pages and JSON must not remain in browser/proxy caches on
            # shared workstations. Prefetch/view transitions still work within
            # the same navigation session.
            response["Cache-Control"] = "private, no-store"
        return response
