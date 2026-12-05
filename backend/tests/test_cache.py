"""Hız sınırı sayaçlarının tutulduğu önbellek: REDIS_URL'e göre Redis ya da LocMemCache seçimi, üretimde
REDIS_URL'in zorunlu olması, bilinçli kaçış yolu (FAMSECUR_ALLOW_LOCAL_CACHE=1), önbellek hatasında isteği
geçiren hız sınırı sınıfı ve LOGGING ayarı.

Ayarlar modül yüklenirken ortam değişkenlerinden hesaplandığı için ayar testleri ayrı bir süreçte çalışır;
hiçbiri Redis'e bağlanmaz. Ortamda REDIS_URL tanımlıysa (CI'daki Redis servisi) iki hız sınırı örneğinin
gerçek Redis'te aynı sayacı paylaştığı da denenir; tanımlı değilse o test atlanır. Testlerin kendisi
REDIS_URL verilse de LocMemCache kullanır (bkz. config/settings.py).
"""

import json
import os
import subprocess
import sys
import uuid
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.cache.backends.redis import RedisCache
from django.test import SimpleTestCase
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from rest_framework.throttling import ScopedRateThrottle

from config.throttling import FailOpenScopedRateThrottle

from .test_api import BaseAPITest
from .test_security import BACKEND_DIR, TEST_REDIS_URL

CACHE_ENV = ("DJANGO_DEBUG", "DJANGO_SECRET_KEY", "DJANGO_JWT_SIGNING_KEY", "DATABASE_URL", "REDIS_URL",
             "FAMSECUR_ALLOW_LOCAL_CACHE")
PROD_KEYS = {
    "DJANGO_DEBUG": "0",
    "DJANGO_SECRET_KEY": "test-icin-sahte-ama-yeterince-uzun-bir-anahtar-0123456789",
    "DJANGO_JWT_SIGNING_KEY": "test-icin-ayri-ve-yeterince-uzun-bir-jwt-imza-anahtari-9876543210",
}
LOCMEM = "django.core.cache.backends.locmem.LocMemCache"
REDIS = "django.core.cache.backends.redis.RedisCache"
PRINT_CACHE = "import json, config.settings as s; print(json.dumps(s.CACHES['default']))"


def run_python(code, argv=None, **values):
    """Kodu yalnızca verilen önbellek/anahtar değişkenleriyle ayrı bir süreçte çalıştırır. argv verilirse
    ayarlar yüklenmeden önce sys.argv onunla değiştirilir (ör. "manage.py test")."""
    full_env = {key: value for key, value in os.environ.items() if key not in CACHE_ENV}
    full_env.update(values)
    if argv is not None:
        code = f"import sys; sys.argv = {argv!r}\n{code}"
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND_DIR, env=full_env,
                          capture_output=True, text=True, timeout=60)


class CacheSettingsTests(SimpleTestCase):
    def cache_config(self, argv=None, **values):
        result = run_python(PRINT_CACHE, argv, **values)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def assert_refused(self, message, **values):
        result = run_python(PRINT_CACHE, **values)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn(message, result.stderr)

    def test_redis_url_selects_redis_with_short_timeouts(self):
        config = self.cache_config(**PROD_KEYS, REDIS_URL="redis://:gizli@redis.example:6379/2")
        self.assertEqual(config["BACKEND"], REDIS)
        self.assertEqual(config["LOCATION"], "redis://:gizli@redis.example:6379/2")
        self.assertEqual(config["KEY_PREFIX"], "famsecur")
        # Redis yanıt vermezse istek uzun süre kilitlenmemeli.
        self.assertLessEqual(config["OPTIONS"]["socket_connect_timeout"], 2)
        self.assertLessEqual(config["OPTIONS"]["socket_timeout"], 2)

    def test_redis_is_used_in_development_too(self):
        self.assertEqual(self.cache_config(DJANGO_DEBUG="1", REDIS_URL=TEST_REDIS_URL)["BACKEND"], REDIS)

    def test_tls_and_unix_socket_urls_are_accepted(self):
        for url in ("rediss://redis.example:6380/0", "unix:///run/redis/redis.sock?db=0"):
            self.assertEqual(self.cache_config(**PROD_KEYS, REDIS_URL=url)["LOCATION"], url)

    def test_invalid_redis_url_stops_startup(self):
        self.assert_refused("REDIS_URL ortam değişkeni redis://, rediss:// veya unix:// ile başlamalıdır",
                            **PROD_KEYS, REDIS_URL="127.0.0.1:6379")

    def test_development_without_redis_uses_local_memory(self):
        self.assertEqual(self.cache_config(DJANGO_DEBUG="1")["BACKEND"], LOCMEM)

    def test_production_without_redis_stops_startup(self):
        self.assert_refused("REDIS_URL ortam değişkeni üretimde (DJANGO_DEBUG=0) zorunludur", **PROD_KEYS)
        self.assert_refused("FAMSECUR_ALLOW_LOCAL_CACHE=1", **PROD_KEYS, REDIS_URL="  ")
        self.assert_refused("REDIS_URL ortam değişkeni üretimde", **PROD_KEYS, FAMSECUR_ALLOW_LOCAL_CACHE="true")

    def test_single_process_escape_hatch(self):
        config = self.cache_config(**PROD_KEYS, FAMSECUR_ALLOW_LOCAL_CACHE="1")
        self.assertEqual(config["BACKEND"], LOCMEM)

    def test_tests_always_use_local_memory(self):
        # Testler cache.clear() çağırır; Redis'te bu FLUSHDB demektir ve paylaşılan sayaçları silerdi.
        self.assertEqual(settings.CACHES["default"]["BACKEND"], LOCMEM)
        argv = ["manage.py", "test"]
        self.assertEqual(self.cache_config(argv, **PROD_KEYS)["BACKEND"], LOCMEM)
        self.assertEqual(self.cache_config(argv, **PROD_KEYS, REDIS_URL=TEST_REDIS_URL)["BACKEND"], LOCMEM)



class LoggingSettingsTests(SimpleTestCase):
    def test_level_defaults_to_info_and_can_be_changed(self):
        code = "import config.settings as s; print(s.LOGGING['loggers']['config']['level'], sorted(s.LOGGING['loggers']))"
        result = run_python(code, DJANGO_DEBUG="1")
        self.assertEqual(result.stdout.strip(), "INFO ['config', 'django.request', 'django.security', 'famsecur.audit', 'shield']", result.stderr)
        result = run_python(code, DJANGO_DEBUG="1", DJANGO_LOG_LEVEL=" warning ")
        self.assertTrue(result.stdout.startswith("WARNING "), result.stderr)

    def test_invalid_level_stops_startup(self):
        result = run_python(PRINT_CACHE, DJANGO_DEBUG="1", DJANGO_LOG_LEVEL="cok")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_LOG_LEVEL ortam değişkeni geçersiz", result.stderr)


class View:
    throttle_scope = "auth"


def throttle_request(ip):
    request = Request(APIRequestFactory().post("/api/auth/login/", REMOTE_ADDR=ip))
    request.user = AnonymousUser()
    return request


def random_ip():
    # Her çalıştırmada farklı bir adres: önceki çalıştırmanın sayacı sonucu etkilemez.
    return "10.{}.{}.{}".format(*uuid.uuid4().bytes[:3])


class FailOpenThrottleTests(BaseAPITest):
    """Redis erişilemezse istek 500 ile bitmemeli; sınırlanmadan geçmeli ve ERROR logu yazılmalı."""

    def login(self):
        return self.client.post("/api/auth/login/", {"email": "yok@example.com", "password": "Yanlis.123"},
                                format="json")

    def broken_cache(self, method, error):
        cache = mock.Mock()
        cache.get.return_value = []
        getattr(cache, method).side_effect = error
        return mock.patch.object(FailOpenScopedRateThrottle, "cache", cache)

    def test_default_and_contact_throttles_are_fail_open(self):
        self.assertEqual(settings.REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"],
                         ["config.throttling.FailOpenScopedRateThrottle"])
        from content.views import ContactRequestViewSet

        view = ContactRequestViewSet(action="create")
        self.assertIsInstance(view.get_throttles()[0], FailOpenScopedRateThrottle)

    def test_cache_errors_let_request_through_and_log(self):
        errors = (RedisConnectionError("Error 111 connecting"), RedisTimeoutError("Timeout reading"),
                  ConnectionError("baglanti koptu"), TimeoutError("zaman asimi"))
        for method in ("get", "add", "set"):
            for error in errors:
                with self.subTest(method=method, error=type(error).__name__), self.broken_cache(method, error):
                    request = throttle_request(random_ip())
                    with self.assertLogs("config.throttling", "ERROR") as logs:
                        if method == "add":
                            # DRF bugün add() kullanmıyor; ileride kullanırsa da hata yakalanmalı.
                            with mock.patch.object(ScopedRateThrottle, "throttle_success",
                                                   lambda throttle: throttle.cache.add("k", 1) or True):
                                self.assertTrue(FailOpenScopedRateThrottle().allow_request(request, View()))
                        else:
                            self.assertTrue(FailOpenScopedRateThrottle().allow_request(request, View()))
                    self.assertIn(type(error).__name__, logs.output[0])
                    self.assertIn("kapsam: auth", logs.output[0])

    def test_login_works_while_redis_is_down(self):
        # Hesap bazlı giriş sınırı (LoginFailureLimiter) da aynı önbelleği kullanır; o da hatada geçirir.
        broken = mock.Mock(**{"get.side_effect": RedisConnectionError("Error 111 connecting"),
                              "set.side_effect": RedisConnectionError("Error 111 connecting")})
        with self.broken_cache("get", RedisConnectionError("Error 111 connecting")), \
                mock.patch("config.throttling.cache", broken), \
                self.assertLogs("config.throttling", "ERROR"):
            for _ in range(25):  # sınır 20/dk; Redis düşükken sınır yok (bilinen, kabul edilen risk)
                self.assertEqual(self.login().status_code, 401)

    def test_other_errors_are_not_swallowed(self):
        with self.broken_cache("get", ValueError("beklenmeyen")), self.assertRaises(ValueError):
            FailOpenScopedRateThrottle().allow_request(throttle_request(random_ip()), View())

    def test_limit_still_applies_when_cache_works(self):
        with mock.patch.object(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "2/minute"}):
            results = [self.login().status_code for _ in range(3)]
        self.assertEqual(results, [401, 401, 429])


@skipUnless(os.environ.get("REDIS_URL"), "REDIS_URL tanımlı değil (çalışan Redis gerekir; CI'da servis olarak gelir)")
class SharedRedisThrottleTests(SimpleTestCase):
    """İki ayrı gunicorn worker'ının karşılığı: her hız sınırı örneği kendi bağlantı havuzuyla aynı Redis'e
    bağlanır ve sayacı paylaşır."""

    def test_two_throttles_share_the_counter(self):
        prefix = f"famsecur-test-{uuid.uuid4().hex}"
        first = FailOpenScopedRateThrottle()
        second = FailOpenScopedRateThrottle()
        first.cache = RedisCache(os.environ["REDIS_URL"], {"KEY_PREFIX": prefix})
        second.cache = RedisCache(os.environ["REDIS_URL"], {"KEY_PREFIX": prefix})
        self.assertIsNot(first.cache, second.cache)
        ip = random_ip()
        with mock.patch.object(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "3/minute"}):
            allowed = [throttle.allow_request(throttle_request(ip), View())
                       for throttle in (first, second, first, second, first)]
        self.assertEqual(allowed, [True, True, True, False, False])
        first.cache.delete(f"throttle_auth_{ip}")


class LocalMemoryCountsPerProcessTests(SimpleTestCase):
    """Kaçış yolunun (FAMSECUR_ALLOW_LOCAL_CACHE=1) bedeli: her süreç kendi sayacını tutar, gerçek sınır
    süreç (worker) sayısıyla çarpılır. Bu yüzden çok worker'lı kurulumda Redis zorunludur."""

    COUNT_ALLOWED = (
        "import os, django\n"
        "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')\n"
        "django.setup()\n"
        "from tests.test_cache import View, throttle_request\n"
        "from config.throttling import FailOpenScopedRateThrottle as T\n"
        "print(sum(T().allow_request(throttle_request(os.environ['FAMSECUR_TEST_IP']), View()) for _ in range(15)))"
    )

    def test_each_process_has_its_own_counter(self):
        env = {**PROD_KEYS, "FAMSECUR_ALLOW_LOCAL_CACHE": "1", "FAMSECUR_TEST_IP": random_ip()}
        for _ in range(2):  # iki "worker" ayrı ayrı 15 isteğin hepsini geçirir (sınır 20/dk)
            result = run_python(self.COUNT_ALLOWED, **env)
            self.assertEqual(result.stdout.strip().splitlines()[-1:], ["15"], result.stderr)
