from django.conf import settings
from django.contrib.auth import views as auth_views
from django.core.cache import cache

LOCKOUT_MESSAGE = "Too many failed attempts. Please wait 15 minutes and try again."


def _client_ip(request) -> str:
    # Behind a trusted proxy (DJANGO_BEHIND_PROXY=true), use the address it reports.
    if settings.BEHIND_PROXY and (forwarded := request.META.get("HTTP_X_FORWARDED_FOR")):
        return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


class RateLimitedLoginView(auth_views.LoginView):
    """Login with a lockout: after LOGIN_MAX_ATTEMPTS failures for one username from one IP
    (or 4x that from one IP across usernames) within LOGIN_LOCKOUT_SECONDS, further attempts are refused."""

    redirect_authenticated_user = True

    def _keys(self):
        ip = _client_ip(self.request)
        username = (self.request.POST.get("username") or "").strip().lower()
        return f"login-fail:{ip}:{username}", f"login-fail-ip:{ip}"

    def _locked(self) -> bool:
        user_key, ip_key = self._keys()
        limit = settings.LOGIN_MAX_ATTEMPTS
        return cache.get(user_key, 0) >= limit or cache.get(ip_key, 0) >= limit * 4

    def post(self, request, *args, **kwargs):
        if self._locked():
            # Don't even check the password while locked out.
            form = self.form_class(request=request)
            return self.render_to_response(
                self.get_context_data(form=form, locked_message=LOCKOUT_MESSAGE), status=429
            )
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        for key in self._keys():
            cache.add(key, 0, settings.LOGIN_LOCKOUT_SECONDS)
            try:
                cache.incr(key)
            except ValueError:
                cache.set(key, 1, settings.LOGIN_LOCKOUT_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._keys()[0])
        return super().form_valid(form)
