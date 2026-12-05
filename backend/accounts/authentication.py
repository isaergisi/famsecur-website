from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

from .tokens import token_matches_user

REVOKED_MESSAGE = "Oturumun süresi dolmuş veya oturum kapatılmış. Lütfen yeniden giriş yapın."


class VersionedJWTAuthentication(JWTAuthentication):
    """JWTAuthentication + token_version denetimi: şifre değişikliğinden ya da hesabın pasifleştirilmesinden
    önce verilmiş erişim anahtarları 401 alır (FS-004)."""

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if not token_matches_user(validated_token, user):
            raise AuthenticationFailed(REVOKED_MESSAGE, code="token_revoked")
        return user


class VersionedJWTScheme(SimpleJWTScheme):
    """API belgesinde aynı Bearer JWT güvenlik şeması."""

    target_class = "accounts.authentication.VersionedJWTAuthentication"
