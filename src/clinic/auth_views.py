from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.urls import reverse

from .roles import (
    ROLE_SESSION_USERS,
    fixed_work_mode_for_user,
    provision_role_session_accounts,
)


class RoleLoginView(LoginView):
    template_name = "registration/login.html"
    failure_limit = 8
    failure_window = 300

    def _login_cache_key(self, request):
        user_model = get_user_model()
        username = str(request.POST.get(user_model.USERNAME_FIELD, "") or "").strip().lower()[:150]
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        client_ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR", "unknown")
        return f"clinic:login-fail:{client_ip}:{username}"

    def post(self, request, *args, **kwargs):
        key = self._login_cache_key(request)
        failures = cache.get(key, 0) or 0
        if failures >= self.failure_limit:
            messages.error(
                request,
                "Demasiados intentos fallidos. Espera unos minutos antes de volver a ingresar.",
            )
            response = self.render_to_response(self.get_context_data(form=self.get_form()), status=429)
            response["Retry-After"] = str(self.failure_window)
            return response
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._login_cache_key(self.request)
        failures = cache.get(key, 0) or 0
        cache.set(key, failures + 1, self.failure_window)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._login_cache_key(self.request))
        return super().form_valid(form)

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST":
            user_model = get_user_model()
            username_field = user_model.USERNAME_FIELD
            username = str(request.POST.get(username_field, "") or "").strip().lower()
            if username in ROLE_SESSION_USERS and not user_model._default_manager.filter(
                **{f"{username_field}__iexact": username}
            ).exists():
                provision_role_session_accounts()
        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        redirect_url = self.get_redirect_url()
        if redirect_url:
            return redirect_url
        if fixed_work_mode_for_user(self.request.user) == "medico":
            return reverse("clinic:doctor_review_list")
        return reverse("clinic:dashboard")
