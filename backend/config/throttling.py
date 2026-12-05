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

import hashlib
import ipaddress
import logging
import time

from django.conf import settings
from django.core.cache import cache
from redis.exceptions import RedisError
from rest_framework.throttling import ScopedRateThrottle

logger = logging.getLogger(__name__)

# redis-py'nin kendi hataları (bağlantı, zaman aşımı, kimlik doğrulama dâhil) ve soket düzeyindeki
# yerleşik ConnectionError/TimeoutError.
CACHE_ERRORS = (RedisError, ConnectionError, TimeoutError)


def client_network(ident):
    """Hız sınırı kimliği: IPv4 adresi olduğu gibi, IPv6 adresi /64 ağı olarak.

    IPv6'da bir istemcinin elinde genellikle en az bir /64 blok (2^64 adres) vardır; tam adres kimlik
    olursa her istekte farklı kaynak adresiyle sınır atlatılır (FS-001). IPv4-mapped adresler
    (::ffff:198.51.100.7) IPv4 olarak sayılır. Adres olmayan değer olduğu gibi döner.
    """
    try:
        ip = ipaddress.ip_address(ident)
    except (TypeError, ValueError):
        return ident
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return ident


class FailOpenScopedRateThrottle(ScopedRateThrottle):
    """ScopedRateThrottle ile aynı kapsam ve sınırlar; önbellek hatasında isteği geçirir.
    Anonim isteklerde kimlik IPv4 adresi ya da IPv6 /64 ağıdır."""

    def get_ident(self, request):
        return client_network(super().get_ident(request))

    def allow_request(self, request, view):
        try:
            return super().allow_request(request, view)
        except CACHE_ERRORS as exc:
            logger.error(
                "Hız sınırı önbelleğine erişilemedi (%s: %s); istek sınırlanmadan geçirildi (kapsam: %s).",
                type(exc).__name__, exc, self.scope or "-",
            )
            return True


class LoginFailureLimiter:
    """Hesap bazlı giriş sınırı (FS-001): yalnızca başarısız denemeleri sayar.

    IP sınırı (auth kapsamı) dağıtık bir saldırganı (botnet, vekil havuzu) durdurmaz; bu sınıf aynı
    e-postaya FAMSECUR_LOGIN_FAILURE_WINDOW_MINUTES içinde FAMSECUR_LOGIN_MAX_FAILURES başarısız deneme
    olunca, pencere kayana kadar o e-postaya yapılan girişleri 429 ile yavaşlatır. Kalıcı kilit yoktur
    (hesap kilitleme DoS'u olmasın); başarılı giriş sayacı sıfırlar.

    Anahtar e-postanın küçük harfe çevrilmiş SHA-256'sıdır: önbellekte e-posta açık durmaz. Sayaç hesabın
    var olup olmamasına bakmadan tutulur ve aynı 429'u döndürür; böylece hesap varlığı sızmaz.
    Önbellek hatasında FailOpenScopedRateThrottle gibi isteği geçirir ve ERROR logu yazar.
    """

    cache_format = "login_fail_%s"

    def __init__(self, email):
        digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
        self.key = self.cache_format % digest
        self.max_failures = settings.FAMSECUR_LOGIN_MAX_FAILURES
        self.window = settings.FAMSECUR_LOGIN_FAILURE_WINDOW_MINUTES * 60

    def _history(self, now):
        return [t for t in cache.get(self.key, []) if t > now - self.window]

    def wait(self):
        """Sınır aşılmışsa beklenecek saniye, aşılmamışsa None."""
        now = time.time()
        try:
            history = self._history(now)
        except CACHE_ERRORS as exc:
            self._log(exc)
            return None
        if len(history) < self.max_failures:
            return None
        return max(history[-self.max_failures] + self.window - now, 1)

    def record_failure(self):
        now = time.time()
        try:
            history = self._history(now)
            # Yalnızca son max_failures zaman damgası gerekir; liste büyümez.
            cache.set(self.key, (history + [now])[-self.max_failures:], self.window)
        except CACHE_ERRORS as exc:
            self._log(exc)

    def reset(self):
        try:
            cache.delete(self.key)
        except CACHE_ERRORS as exc:
            self._log(exc)

    @staticmethod
    def _log(exc):
        logger.error(
            "Hız sınırı önbelleğine erişilemedi (%s: %s); istek sınırlanmadan geçirildi (kapsam: login_failures).",
            type(exc).__name__, exc,
        )
