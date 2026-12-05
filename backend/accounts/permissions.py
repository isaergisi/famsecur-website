from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsAdminRole(BasePermission):
    message = "Bu işlem yalnızca yöneticiler içindir."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_admin)


class IsAdminOrReadOnly(BasePermission):
    """Herkes okuyabilir; yalnızca yöneticiler yazabilir."""

    message = "Bu içeriği yalnızca yöneticiler düzenleyebilir."

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return IsAdminRole().has_permission(request, view)


def normalize_origin(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


class TrustedOrigin(BasePermission):
    """Çerez yazan ya da okuyan uçlar için CSRF savunması (FS-002).

    Tarayıcılar karşı siteden gelen POST isteğine Origin başlığını ekler. Başlık varsa yalnızca sitenin
    kendi adresine, CORS_ALLOWED_ORIGINS'e ve CSRF_TRUSTED_ORIGINS'e izin verilir; "null" dâhil başka her
    kaynak 403 alır. Başlık yoksa (curl, Postman, ev ajanı gibi tarayıcı dışı istemciler) istek geçer:
    bu istemciler kurbanın çerezini taşımadığı için CSRF yüzeyi değildir. Asıl savunma yalnızca JSON kabul
    edilmesidir (DEFAULT_PARSER_CLASSES); JSON gövdesi karşı siteden ancak CORS ön-uçuşuyla gönderilebilir.
    """

    message = "Bu istek izin verilmeyen bir site kaynağından geldi."

    def has_permission(self, request, view):
        from django.conf import settings

        origin = request.headers.get("Origin")
        if origin is None:
            return True
        allowed = {normalize_origin(o) for o in (*settings.CORS_ALLOWED_ORIGINS, *settings.CSRF_TRUSTED_ORIGINS)}
        allowed.add(normalize_origin(f"{request.scheme}://{request.get_host()}"))
        if normalize_origin(origin) not in allowed:
            # Oturum açılmamış istekte DRF False'u 401'e çevirir; burada kimlik değil kaynak reddediliyor.
            raise PermissionDenied(self.message)
        return True
