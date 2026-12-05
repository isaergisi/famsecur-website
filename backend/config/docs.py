"""API belgesi adreslerine erişim kuralı (FAMSECUR_API_DOCS).

- public: herkese açık
- admin:  yalnızca yönetici (role=admin). Swagger ve ReDoc tarayıcıda açıldığı için JWT başlığı
          gönderilmez; bu yüzden /django-admin/ girişinden gelen Django oturumu kabul edilir.
          Tarayıcı dışı istemciler (curl, Postman) için JWT Bearer başlığı da geçerlidir.
- off:    adresler 404 döner

Ayar istek anında okunur; böylece testlerde override_settings ile değiştirilebilir.
"""

from functools import wraps
from html import escape

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from rest_framework.exceptions import AuthenticationFailed

from accounts.authentication import VersionedJWTAuthentication

ADMIN_LOGIN_URL = "/django-admin/login/"
FORBIDDEN_MESSAGE = "API belgesi yalnızca yöneticilere açıktır."


def _request_user(request):
    """Önce Django oturumuna, yoksa JWT Bearer başlığına bakar."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return user
    try:
        result = VersionedJWTAuthentication().authenticate(request)
    except AuthenticationFailed:
        return None
    return result[0] if result else None


def _is_admin(user):
    return bool(user and user.is_active and getattr(user, "is_admin", False))


def _forbidden(request, as_json):
    if as_json:
        return JsonResponse({"detail": FORBIDDEN_MESSAGE, "errors": {}}, status=403)
    login_url = f"{ADMIN_LOGIN_URL}?next={escape(request.get_full_path())}"
    # Gövdeye giren tek dış değer (istek yolu) escape() ile kaçırıldı; diğerleri sabit metin.
    body = (
        '<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>FamSecur API belgesi</title></head>'
        f"<body><p>{FORBIDDEN_MESSAGE} Yönetici hesabınızla "
        f'<a href="{login_url}">yönetici girişi</a> yapıp sayfayı yeniden açın.</p></body></html>'  # nosemgrep: raw-html-format
    )
    return HttpResponse(body, status=403)  # nosemgrep: direct-use-of-httpresponse (body yukarıda kaçırıldı)


def api_docs_view(view, as_json=False):
    """Belge görünümünü FAMSECUR_API_DOCS kuralıyla sarar."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        mode = settings.FAMSECUR_API_DOCS
        if mode == "off":
            raise Http404
        if mode == "admin" and not _is_admin(_request_user(request)):
            return _forbidden(request, as_json)
        return view(request, *args, **kwargs)

    return wrapped
