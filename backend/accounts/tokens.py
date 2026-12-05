"""Kullanıcının token_version değerini ve ilk giriş zamanını taşıyan JWT'ler (FS-004, FS-005).

Erişim ve yenileme anahtarlarına `token_version` claim'i konur; kimlik doğrulamada ve yenilemede
kullanıcının güncel değeriyle karşılaştırılır (accounts.authentication). Şifre değişince ya da hesap
pasifleştirilince değer artar ve o ana kadar verilmiş bütün anahtarlar, erişim anahtarları dâhil, hemen
geçersiz olur. Bu garanti kurulu simplejwt sürümünün kara listeyi nasıl doldurduğuna bağlı değildir.

`auth_time` claim'i şifreyle giriş yapılan (giriş, kayıt, şifre değiştirme) anı tutar ve yenilemelerde
aynen taşınır. Yenileme anahtarının süresi (7 gün) her yenilemede baştan başladığı için bu claim olmadan
oturum süresiz uzatılabiliyordu; FAMSECUR_SESSION_MAX_DAYS geçince yenileme reddedilir.
"""

import time

from django.conf import settings
from rest_framework_simplejwt.tokens import RefreshToken

TOKEN_VERSION_CLAIM = "token_version"
AUTH_TIME_CLAIM = "auth_time"


class VersionedRefreshToken(RefreshToken):
    @classmethod
    def for_user(cls, user, auth_time=None):
        token = super().for_user(user)
        # Erişim anahtarı (token.access_token) bu claim'leri yenileme anahtarından kopyalar.
        token[TOKEN_VERSION_CLAIM] = user.token_version
        token[AUTH_TIME_CLAIM] = int(time.time()) if auth_time is None else auth_time
        return token


class RotatingRefreshToken(VersionedRefreshToken):
    """Yalnızca yenileme görünümü için: imza, süre ve tür denetlenir, kara liste denetimi atlanır. Kara liste
    görünümde, kilitli bir işlemin içinde denetlenir; böylece yeniden kullanım ayırt edilebilir (FS-005)."""

    def check_blacklist(self):
        pass


def session_expired(token) -> bool:
    """auth_time yoksa ya da FAMSECUR_SESSION_MAX_DAYS'ten eskiyse oturumun mutlak ömrü dolmuştur."""
    auth_time = token.get(AUTH_TIME_CLAIM)
    if not isinstance(auth_time, int):
        return True
    return time.time() - auth_time > settings.FAMSECUR_SESSION_MAX_DAYS * 86400


def token_matches_user(token, user) -> bool:
    """Anahtarın claim'i kullanıcının güncel token_version'ına eşit mi? Claim'i olmayan (bu değişiklikten
    önce verilmiş) anahtarlar eşleşmez."""
    return token.get(TOKEN_VERSION_CLAIM) == user.token_version
