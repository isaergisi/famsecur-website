"""Önbellek (Redis) hatasında isteği reddetmek yerine geçiren hız sınırı.

Bilinçli karar: Redis erişilemez ya da yavaşsa DRF'nin ScopedRateThrottle'ı istisna fırlatır ve istek
500 ile biter; Redis düşünce bütün site (giriş, kayıt, canlı demo, iletişim formu) kullanılamaz hâle
gelir. Bu sınıf hatada isteğe izin verir ve ERROR seviyesinde log yazar ("fail open").

Kalan risk: Redis düşükken hiçbir hız sınırı çalışmaz; giriş ve kayıt uç noktalarına parola deneme
(brute-force) ya da form/analiz uç noktalarına yoğun istek bu süre boyunca sınırlanmaz. Zaman aşımı kısa
olduğundan (bkz. settings.REDIS_SOCKET_TIMEOUT) her istek en fazla birkaç saniye bekler. Bu yüzden
"config.throttling" logger'ındaki ERROR satırları izlenmeli ve Redis'in kendisi de ayrıca denetlenmelidir
(bkz. README, "Hız sınırları").
"""

import logging

from redis.exceptions import RedisError
from rest_framework.throttling import ScopedRateThrottle

logger = logging.getLogger(__name__)

# redis-py'nin kendi hataları (bağlantı, zaman aşımı, kimlik doğrulama dâhil) ve soket düzeyindeki
# yerleşik ConnectionError/TimeoutError.
CACHE_ERRORS = (RedisError, ConnectionError, TimeoutError)


class FailOpenScopedRateThrottle(ScopedRateThrottle):
    """ScopedRateThrottle ile aynı kapsam ve sınırlar; önbellek hatasında isteği geçirir."""

    def allow_request(self, request, view):
        try:
            return super().allow_request(request, view)
        except CACHE_ERRORS as exc:
            logger.error(
                "Hız sınırı önbelleğine erişilemedi (%s: %s); istek sınırlanmadan geçirildi (kapsam: %s).",
                type(exc).__name__, exc, self.scope or "-",
            )
            return True
