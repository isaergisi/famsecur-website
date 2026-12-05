import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.throttling import ScopedRateThrottle

from accounts.models import User
from shield import scheduler
from shield.models import BlockEvent, Family, ThreatSource

from .test_api import BaseAPITest

BACKEND_DIR = Path(__file__).resolve().parent.parent
COOKIE = settings.REFRESH_COOKIE_NAME


class LogoutAndBlacklistTests(BaseAPITest):
    def setUp(self):
        super().setUp()
        self.register()
        self.login_as()

    def test_refresh_is_rejected_after_logout(self):
        token = self.client.cookies[COOKIE].value
        self.assertEqual(self.client.post("/api/auth/logout/", {}, format="json").status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.client.cookies[COOKIE].value, "")  # çerez silindi
        response = self.client.post("/api/auth/refresh/", {"refresh": token}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(set(response.data), {"detail", "errors"})
        self.assertIn("yeniden giriş", response.data["detail"])

    def test_logout_with_invalid_or_missing_token_returns_400(self):
        response = self.client.post("/api/auth/logout/", {"refresh": "gecersiz"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"], {})
        self.assertIn("geçersiz", response.data["detail"])
        self.client.cookies.clear()
        self.assertEqual(self.client.post("/api/auth/logout/", {}, format="json").status_code, status.HTTP_400_BAD_REQUEST)

    def test_logout_twice_returns_400(self):
        token = self.client.cookies[COOKIE].value
        self.assertEqual(self.client.post("/api/auth/logout/", {"refresh": token}, format="json").status_code, 204)
        self.assertEqual(self.client.post("/api/auth/logout/", {"refresh": token}, format="json").status_code, 400)

    def test_rotated_refresh_token_cannot_be_reused(self):
        old = self.client.cookies[COOKIE].value
        response = self.client.post("/api/auth/refresh/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn("refresh", response.data)
        self.assertNotEqual(self.client.cookies[COOKIE].value, old)
        self.client.cookies.clear()
        response = self.client.post("/api/auth/refresh/", {"refresh": old}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refresh_without_cookie_returns_401_in_turkish(self):
        self.client.cookies.clear()
        response = self.client.post("/api/auth/refresh/", {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn("Oturum bulunamadı", response.data["detail"])
        self.assertEqual(response.data["errors"], {})

    def test_password_change_blacklists_all_refresh_tokens(self):
        other_device = self.client.cookies[COOKIE].value
        self.login_as()  # ikinci oturum
        second = self.client.cookies[COOKIE].value
        response = self.client.post(
            "/api/auth/change-password/",
            {"current_password": "Guclu.Sifre123", "new_password": "Yeni.Guclu.456"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        current = self.client.cookies[COOKIE].value
        self.assertNotIn(current, {other_device, second})
        self.client.cookies.clear()
        for token in (other_device, second):
            self.assertEqual(self.client.post("/api/auth/refresh/", {"refresh": token}, format="json").status_code, 401)
        # Şifreyi değiştiren oturum yeni anahtarıyla sürer.
        self.assertEqual(self.client.post("/api/auth/refresh/", {"refresh": current}, format="json").status_code, 200)


class RefreshCookieTests(BaseAPITest):
    def assert_refresh_cookie(self, response, secure=False):
        self.assertNotIn("refresh", response.data)
        self.assertIn("access", response.data)
        cookie = response.cookies[COOKIE]
        self.assertTrue(cookie.value)
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(cookie["path"], "/api/auth/")
        self.assertEqual(bool(cookie["secure"]), secure)
        self.assertEqual(int(cookie["max-age"]), 7 * 24 * 3600)

    def test_register_login_and_refresh_set_httponly_cookie(self):
        response = self.register()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assert_refresh_cookie(response)
        self.assert_refresh_cookie(self.login_as())
        self.assert_refresh_cookie(self.client.post("/api/auth/refresh/", {}, format="json"))

    @override_settings(REFRESH_COOKIE_SECURE=True)
    def test_cookie_is_secure_when_configured(self):
        self.register()
        self.assert_refresh_cookie(self.login_as(), secure=True)

    def test_cors_allows_credentials_for_frontend_origin(self):
        origin = "http://localhost:5173"
        response = self.client.options(
            "/api/auth/refresh/", HTTP_ORIGIN=origin, HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST"
        )
        self.assertEqual(response["Access-Control-Allow-Origin"], origin)
        self.assertEqual(response["Access-Control-Allow-Credentials"], "true")


class ThrottleAndSearchTests(BaseAPITest):
    def setUp(self):
        super().setUp()
        User.objects.create_user("admin@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)
        self.register()
        ThreatSource.objects.create(name="Test USOM", category="phishing", domains="sahte-banka-giris.com")

    def test_rates_are_configured(self):
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        for scope in ("blocked_domains", "admin_blocked_domains", "threat_summary"):
            self.assertIn(scope, rates)

    def assert_throttled(self, path, scope):
        with mock.patch.object(ScopedRateThrottle, "THROTTLE_RATES", {scope: "2/minute"}):
            for _ in range(2):
                self.assertEqual(self.client.get(path).status_code, status.HTTP_200_OK)
            response = self.client.get(path)
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data["errors"], {})
        self.assertTrue(response.data["detail"])

    def test_parent_blocked_domains_is_throttled(self):
        self.login_as()
        self.assert_throttled("/api/blocked-domains/", "blocked_domains")

    def test_admin_blocked_domains_is_throttled(self):
        self.login_as("admin@example.com")
        self.assert_throttled("/api/admin/blocked-domains/", "admin_blocked_domains")

    def test_threat_source_summary_is_throttled(self):
        self.assert_throttled("/api/threat-sources/summary/", "threat_summary")

    def test_short_search_is_rejected(self):
        self.login_as("admin@example.com")
        for path in ("/api/admin/blocked-domains/", "/api/blocked-domains/"):
            response = self.client.get(path, {"search": " a "})
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("en az 2 karakter", response.data["detail"])
            self.assertIn("search", response.data["errors"])
            self.assertEqual(self.client.get(path, {"search": "sa"}).status_code, status.HTTP_200_OK)
            self.assertEqual(self.client.get(path, {"search": ""}).status_code, status.HTTP_200_OK)


class SchedulerLockTests(BaseAPITest):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(tempfile.mkdtemp(), "zamanlayici.lock")

    def test_only_one_holder_at_a_time(self):
        first = scheduler.try_lock(self.path)
        self.assertIsNotNone(first)
        self.assertIsNone(scheduler.try_lock(self.path))  # başka bir worker kilidi alamaz
        first.close()
        second = scheduler.try_lock(self.path)  # sahibi kapanınca kilit devralınır
        self.assertIsNotNone(second)
        second.close()

    def test_runs_without_lock_when_no_lock_module(self):
        with mock.patch.object(scheduler, "fcntl", None), mock.patch.object(scheduler, "msvcrt", None):
            self.assertIs(scheduler.try_lock(self.path), scheduler.NO_LOCK)
            self.assertIs(scheduler.try_lock(self.path), scheduler.NO_LOCK)

    def test_holds_lock_skips_tasks_in_second_process(self):
        other = scheduler.try_lock(self.path)
        try:
            with mock.patch.dict(os.environ, {"FAMSECUR_SCHEDULER_LOCK": self.path}), \
                    mock.patch.object(scheduler, "_lock_handle", None):
                self.assertFalse(scheduler.holds_lock())
                other.close()
                other = None
                self.assertTrue(scheduler.holds_lock())
                scheduler._lock_handle.close()
        finally:
            if other:
                other.close()

    def test_refresh_sources_command_also_prunes_expired_events(self):
        # Worker'larda zamanlayıcı kapalıyken (FAMSECUR_AUTO_UPDATE=0) cron/systemd yalnızca bu komutu çalıştırır.
        self.register()
        family = Family.objects.get(owner__email="veli@example.com")
        old = BlockEvent.objects.create(family=family, domain="a.com", category="gambling", score=90,
                                        reasons=[], enforcement_mode="silent")
        BlockEvent.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=family.policy.retention_days + 1)
        )
        ThreatSource.objects.update(auto_update=False)
        call_command("refresh_sources", "--no-prune", stdout=io.StringIO())
        self.assertEqual(family.events.count(), 1)
        out = io.StringIO()
        call_command("refresh_sources", stdout=out)
        self.assertEqual(family.events.count(), 0)
        self.assertIn("1 engel olayı silindi", out.getvalue())


def run_manage(*args, **env):
    """Ayarları verilen ortam değişkenleriyle ayrı bir süreçte yükler."""
    full_env = {key: value for key, value in os.environ.items() if key != "DATABASE_URL"}
    full_env.update(env)
    return subprocess.run(
        [sys.executable, "manage.py", *args], cwd=BACKEND_DIR, env=full_env, capture_output=True, text=True, timeout=120
    )


PRINT_DB = "from django.conf import settings; d = settings.DATABASES['default']; print(d['ENGINE'], d['NAME'], d.get('HOST', ''))"


class DatabaseSettingsTests(BaseAPITest):
    def test_database_url_selects_postgresql(self):
        result = run_manage("shell", "-c", PRINT_DB, DATABASE_URL="postgres://famsecur:gizli@db.example:5432/famsecur")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1].split(), ["django.db.backends.postgresql", "famsecur", "db.example"])

    def test_sqlite_is_default(self):
        result = run_manage("shell", "-c", PRINT_DB)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.splitlines()[-1].startswith("django.db.backends.sqlite3 "))


class DeploySettingsTests(BaseAPITest):
    def test_check_deploy_has_no_warnings(self):
        result = run_manage(
            "check", "--deploy", "--fail-level", "WARNING",
            DJANGO_DEBUG="0",
            DJANGO_SECRET_KEY="sahte-ama-uzun-ve-rastgele-gorunen-anahtar-Qx7!pL2#vN9$kR4^mW8&zT1",
            DJANGO_JWT_SIGNING_KEY="baska-bir-sahte-ama-uzun-jwt-imza-anahtari-Hd3!sK8#wB5$yN2^cF6&",
            DJANGO_ALLOWED_HOSTS="famsecur.example",
            CSRF_TRUSTED_ORIGINS="https://famsecur.example,https://www.famsecur.example",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no issues", result.stdout)

    def test_production_values(self):
        code = (
            "from django.conf import settings as s; "
            "print(s.SECURE_SSL_REDIRECT, s.SECURE_HSTS_SECONDS, s.SECURE_HSTS_INCLUDE_SUBDOMAINS, "
            "s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_CONTENT_TYPE_NOSNIFF, "
            "s.SECURE_PROXY_SSL_HEADER, s.CSRF_TRUSTED_ORIGINS, s.REFRESH_COOKIE_SECURE)"
        )
        result = run_manage(
            "shell", "-c", code,
            DJANGO_DEBUG="0", DJANGO_SECRET_KEY="x" * 60, DJANGO_JWT_SIGNING_KEY="y" * 60,
            DJANGO_SECURE_HSTS_SECONDS="31536000",
            DJANGO_SECURE_PROXY_SSL_HEADER="1", CSRF_TRUSTED_ORIGINS="https://famsecur.example",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines()[-1],
            "True 31536000 True True True True ('HTTP_X_FORWARDED_PROTO', 'https') ['https://famsecur.example'] True",
        )


PRINT_NUM_PROXIES = "from django.conf import settings; print(settings.REST_FRAMEWORK['NUM_PROXIES'])"


class ForwardedForThrottleTests(BaseAPITest):
    """Hız sınırı istemcinin gönderdiği X-Forwarded-For başlığıyla atlatılamamalı."""

    def login_from(self, forwarded_for):
        return self.client.post(
            "/api/auth/login/", {"email": "yok@example.com", "password": "Yanlis.123"},
            format="json", HTTP_X_FORWARDED_FOR=forwarded_for,
        )

    def test_spoofed_forwarded_for_does_not_bypass_login_limit(self):
        self.assertEqual(settings.REST_FRAMEWORK["NUM_PROXIES"], 0)
        cache.clear()  # hız sınırı sayaçları önbellekte tutulur
        codes = [self.login_from(f"203.0.113.{i}").status_code for i in range(21)]  # auth: 20/dk
        self.assertIn(status.HTTP_429_TOO_MANY_REQUESTS, codes)
        self.assertEqual(codes[-1], status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertNotIn(status.HTTP_429_TOO_MANY_REQUESTS, codes[:20])

    def test_behind_one_proxy_only_the_address_it_appends_counts(self):
        cache.clear()
        with override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}), \
                mock.patch.object(ScopedRateThrottle, "THROTTLE_RATES", {"auth": "2/minute"}):
            self.assertEqual(self.login_from("198.51.100.7").status_code, status.HTTP_401_UNAUTHORIZED)
            # İstemcinin başa eklediği sahte adres yok sayılır; vekilin eklediği son adres kimliktir.
            self.assertEqual(self.login_from("1.2.3.4, 198.51.100.7").status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(self.login_from("5.6.7.8, 198.51.100.7").status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            # Vekilin arkasındaki başka bir istemcinin sınırı ayrıdır.
            self.assertEqual(self.login_from("198.51.100.8").status_code, status.HTTP_401_UNAUTHORIZED)

    def num_proxies(self, value):
        return run_manage("shell", "-c", PRINT_NUM_PROXIES, DJANGO_NUM_PROXIES=value)

    def test_num_proxies_comes_from_environment(self):
        for value, expected in (("1", "1"), (" 2 ", "2"), ("", "0")):
            result = self.num_proxies(value)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip().splitlines()[-1], expected)

    def test_invalid_num_proxies_stops_startup(self):
        for value in ("-1", "iki", "1.5"):
            result = self.num_proxies(value)
            self.assertNotEqual(result.returncode, 0, value)
            self.assertIn("ImproperlyConfigured", result.stderr)
            self.assertIn("DJANGO_NUM_PROXIES", result.stderr)
