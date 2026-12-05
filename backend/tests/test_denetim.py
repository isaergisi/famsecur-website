"""Güvenlik denetimi (GUVENLIK_DENETIMI.md) bulgularının regresyon testleri.

Her sınıfın adı ve belge metni ilgili bulgu kimliğini (FS-xxx) taşır. Testler ağa çıkmaz.
"""

import unittest
from unittest import mock
from urllib.parse import urlencode

from django.test import TransactionTestCase, override_settings
from rest_framework import status

from .test_api import BaseAPITest
from .test_production import PROD_ENV
from .test_security import COOKIE, run_manage

LOGIN = "/api/auth/login/"
REGISTER = "/api/auth/register/"
REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
CREDENTIALS = {"email": "veli@example.com", "password": "Guclu.Sifre123"}


@override_settings(CORS_ALLOWED_ORIGINS=["https://famsecur.com"], CSRF_TRUSTED_ORIGINS=["https://www.famsecur.com"])
class LoginCsrfTests(BaseAPITest):
    """FS-002: kimlik doğrulama uçları form gövdesini kabul etmemeli ve yabancı Origin'i reddetmeli."""

    def setUp(self):
        super().setUp()
        self.register()
        self.client.cookies.clear()

    def post_form(self, path, data, **extra):
        return self.client.generic(
            "POST", path, urlencode(data), content_type="application/x-www-form-urlencoded", **extra
        )

    def test_form_encoded_login_is_rejected_without_cookie(self):
        response = self.post_form(LOGIN, CREDENTIALS)
        self.assertEqual(response.status_code, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)
        self.assertNotIn(COOKIE, response.cookies)
        self.assertEqual(set(response.data), {"detail", "errors"})

    def test_form_encoded_and_multipart_register_are_rejected(self):
        payload = {"email": "yeni@example.com", "password": "Guclu.Sifre123", "first_name": "Yeni",
                   "accept_contract": "true", "accept_privacy_notice": "true", "accept_trial_to_paid": "true",
                   "household_ack": "true"}
        self.assertEqual(self.post_form(REGISTER, payload).status_code, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)
        response = self.client.post(REGISTER, payload, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)
        self.assertNotIn(COOKIE, response.cookies)

    def test_foreign_origin_is_rejected_on_cookie_endpoints(self):
        for path in (LOGIN, REGISTER, REFRESH, LOGOUT):
            with self.subTest(path=path):
                response = self.client.post(path, CREDENTIALS, format="json", HTTP_ORIGIN="https://evil.example")
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
                self.assertNotIn(COOKIE, response.cookies)
                self.assertIn("kaynağından", response.data["detail"])
        response = self.client.post(LOGIN, CREDENTIALS, format="json", HTTP_ORIGIN="null")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_allowed_origins_and_missing_origin_are_accepted(self):
        for origin in ("https://famsecur.com", "https://www.famsecur.com", "http://testserver", None):
            with self.subTest(origin=origin):
                extra = {"HTTP_ORIGIN": origin} if origin else {}
                response = self.client.post(LOGIN, CREDENTIALS, format="json", **extra)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertTrue(response.cookies[COOKIE].value)
                refresh = self.client.post(REFRESH, {}, format="json", **extra)
                self.assertEqual(refresh.status_code, status.HTTP_200_OK)


RENDERERS = "from django.conf import settings; print(settings.REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES'])"
HTML_REQUEST = (
    "from django.test import Client; "
    "r = Client().get('/api/auth/refresh/', HTTP_ACCEPT='text/html', HTTP_HOST='localhost', secure=True); "
    "print(r.status_code, r['Content-Type'])"
)


class BrowsableApiTests(BaseAPITest):
    """FS-010: gezinilebilir API (HTML form arayüzü) yalnızca DEBUG açıkken."""

    def run_prod(self, code):
        result = run_manage("shell", "-c", code, **PROD_ENV, FAMSECUR_API_DOCS="")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip().splitlines()[-1]

    def test_production_renders_json_only(self):
        self.assertEqual(self.run_prod(RENDERERS), "['rest_framework.renderers.JSONRenderer']")
        code, content_type = self.run_prod(HTML_REQUEST).split(" ", 1)
        self.assertNotIn("text/html", content_type)

    def test_development_keeps_browsable_api(self):
        self.assertIn(
            "rest_framework.renderers.BrowsableAPIRenderer",
            run_manage("shell", "-c", RENDERERS, DJANGO_DEBUG="1").stdout,
        )

    @override_settings(FAMSECUR_API_DOCS="public")
    def test_api_docs_still_render(self):
        self.assertEqual(self.client.get("/api/schema/").status_code, status.HTTP_200_OK)
        for path in ("/api/docs/", "/api/redoc/"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn("text/html", response["Content-Type"])


class BruteForceTests(BaseAPITest):
    """FS-001: parola deneme koruması IPv6 /64 döndürmeyle ve dağıtık IP'lerle atlatılamamalı."""

    def setUp(self):
        super().setUp()
        self.register()
        self.client.cookies.clear()

    def login(self, email="veli@example.com", password="Yanlis.Sifre1", ip="203.0.113.1"):
        return self.client.post(LOGIN, {"email": email, "password": password}, format="json", REMOTE_ADDR=ip)

    def test_ipv6_addresses_in_same_64_share_the_limit(self):
        # Her denemede /64 içinde farklı adres ve farklı hesap: yalnızca IP sınırı (auth 20/dk) devrede.
        codes = [self.login(f"yok{i}@example.com", ip=f"2001:db8:1:2::{i + 1:x}").status_code for i in range(21)]
        self.assertNotIn(status.HTTP_429_TOO_MANY_REQUESTS, codes[:20])
        self.assertEqual(codes[20], status.HTTP_429_TOO_MANY_REQUESTS)
        # Başka bir /64 ayrı sayılır.
        self.assertEqual(self.login("baska@example.com", ip="2001:db8:1:3::1").status_code, status.HTTP_401_UNAUTHORIZED)

    def test_identity_normalization(self):
        from config.throttling import client_network

        self.assertEqual(client_network("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), "2001:db8:1:2::/64")
        self.assertEqual(client_network("::ffff:198.51.100.7"), "198.51.100.7")
        self.assertEqual(client_network("198.51.100.7"), "198.51.100.7")
        self.assertEqual(client_network("bozuk"), "bozuk")

    def assert_account_limit(self, email):
        codes = [self.login(email, ip=f"198.51.100.{i + 1}").status_code for i in range(11)]
        self.assertEqual(codes[:10], [status.HTTP_401_UNAUTHORIZED] * 10)
        self.assertEqual(codes[10], status.HTTP_429_TOO_MANY_REQUESTS)
        return self.login(email, ip="192.0.2.99")

    def test_distributed_attempts_on_one_account_are_limited(self):
        response = self.assert_account_limit("veli@example.com")
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data["errors"], {})
        # Büyük/küçük harf ve boşluk farkı ayrı hesap sayılmaz.
        self.assertEqual(self.login(" VELI@example.com ", ip="192.0.2.98").status_code, 429)

    def test_unknown_account_behaves_the_same(self):
        known = self.assert_account_limit("veli@example.com")
        unknown = self.assert_account_limit("olmayan@example.com")
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(set(known.data), set(unknown.data))
        self.assertEqual(known.data["detail"].split()[0], unknown.data["detail"].split()[0])

    def test_success_resets_and_window_expires(self):
        for i in range(9):
            self.assertEqual(self.login(ip=f"198.51.100.{i + 1}").status_code, 401)
        self.assertEqual(self.login(password="Guclu.Sifre123").status_code, status.HTTP_200_OK)
        codes = [self.login(ip=f"198.51.101.{i + 1}").status_code for i in range(11)]
        self.assertEqual(codes[:10], [401] * 10)
        self.assertEqual(codes[10], 429)
        # Kalıcı kilit yok: pencere (15 dk) geçince yeniden denenebilir.
        from config import throttling

        later = throttling.time.time() + 15 * 60 + 1
        with mock.patch.object(throttling.time, "time", return_value=later):
            self.assertEqual(self.login(password="Guclu.Sifre123").status_code, status.HTTP_200_OK)

    @override_settings(FAMSECUR_LOGIN_MAX_FAILURES=2)
    def test_limit_is_configurable(self):
        codes = [self.login(ip=f"198.51.100.{i + 1}").status_code for i in range(3)]
        self.assertEqual(codes, [401, 401, 429])

    def test_change_password_is_limited_per_user(self):
        self.login_as()
        codes = [
            self.client.post("/api/auth/change-password/",
                             {"current_password": f"Yanlis.{i}", "new_password": "Yeni.Guclu.456"},
                             format="json").status_code
            for i in range(6)
        ]
        self.assertEqual(codes[:5], [status.HTTP_400_BAD_REQUEST] * 5)
        self.assertEqual(codes[5], status.HTTP_429_TOO_MANY_REQUESTS)


class SessionRevocationTests(BaseAPITest):
    """FS-004: şifre değişince ve hesap pasifleştirilince bütün anahtarlar (erişim dâhil) hemen geçersiz olmalı;
    bu garanti kurulu simplejwt sürümüne bağlı olmamalı (5.3.0-5.4.x döndürülmüş anahtarı kara listeye almıyordu)."""

    def setUp(self):
        super().setUp()
        self.register()
        self.client.cookies.clear()

    def fresh_login(self):
        response = self.client.post(LOGIN, CREDENTIALS, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data["access"], response.cookies[COOKIE].value

    def refresh(self, token):
        self.client.cookies.clear()
        return self.client.post(REFRESH, {"refresh": token}, format="json")

    def me(self, access):
        return self.client.get("/api/auth/me/", HTTP_AUTHORIZATION=f"Bearer {access}")

    def change_password(self, access):
        response = self.client.post(
            "/api/auth/change-password/",
            {"current_password": "Guclu.Sifre123", "new_password": "Yeni.Guclu.456"},
            format="json", HTTP_AUTHORIZATION=f"Bearer {access}",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response

    def test_rotated_refresh_is_rejected_after_password_change(self):
        # Rapordaki akış: giriş → (başka cihazda) yenile → şifre değiştir → döndürülmüş anahtarla yenile.
        access, _ = self.fresh_login()
        _, other = self.fresh_login()
        rotated = self.refresh(other)
        self.assertEqual(rotated.status_code, status.HTTP_200_OK)
        self.change_password(access)
        response = self.refresh(rotated.cookies[COOKIE].value)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_old_access_token_is_rejected_after_password_change(self):
        access, _ = self.fresh_login()
        _, other = self.fresh_login()
        other_access = self.refresh(other).data["access"]
        new_access = self.change_password(access).data["access"]
        for token in (access, other_access):
            self.assertEqual(self.me(token).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.me(new_access).status_code, status.HTTP_200_OK)

    def test_deactivated_user_tokens_stay_invalid_after_reactivation(self):
        from accounts.models import User

        access, refresh = self.fresh_login()
        admin = User.objects.create_user("admin@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)
        user = User.objects.get(email="veli@example.com")
        admin_access = self.client.post(LOGIN, {"email": admin.email, "password": "Guclu.Sifre123"},
                                        format="json").data["access"]
        auth = {"HTTP_AUTHORIZATION": f"Bearer {admin_access}"}
        url = f"/api/admin/users/{user.pk}/"
        self.assertEqual(self.client.patch(url, {"is_active": False}, format="json", **auth).status_code, 200)
        self.assertEqual(self.me(access).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.patch(url, {"is_active": True}, format="json", **auth).status_code, 200)
        # Hesap yeniden açılınca pasifleştirmeden önceki anahtarlar geri gelmez.
        self.assertEqual(self.me(access).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.refresh(refresh).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.me(self.fresh_login()[0]).status_code, status.HTTP_200_OK)

    def test_tokens_without_version_claim_are_rejected(self):
        # token_version claim'i olmayan (bu düzeltmeden önce verilmiş) anahtarlar kabul edilmez.
        from rest_framework_simplejwt.tokens import RefreshToken

        from accounts.models import User

        legacy = RefreshToken.for_user(User.objects.get(email="veli@example.com"))
        self.assertEqual(self.me(str(legacy.access_token)).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.refresh(str(legacy)).status_code, status.HTTP_401_UNAUTHORIZED)


class RefreshReuseTests(BaseAPITest):
    """FS-005: yenileme anahtarının yeniden kullanımı bütün zinciri iptal etmeli, eşzamanlı yenilemede yalnızca
    bir istek kazanmalı ve oturumun mutlak bir ömrü olmalı."""

    def setUp(self):
        super().setUp()
        self.register()
        self.client.cookies.clear()
        response = self.client.post(LOGIN, CREDENTIALS, format="json")
        self.first = response.cookies[COOKIE].value

    def refresh(self, token, **extra):
        self.client.cookies.clear()
        return self.client.post(REFRESH, {"refresh": token}, format="json", **extra)

    def test_reuse_revokes_every_session_of_the_user(self):
        rotated = self.refresh(self.first)
        self.assertEqual(rotated.status_code, status.HTTP_200_OK)
        thief_refresh, thief_access = rotated.cookies[COOKIE].value, rotated.data["access"]
        other_device = self.client.post(LOGIN, CREDENTIALS, format="json").cookies[COOKIE].value
        with self.assertLogs("famsecur.audit", "WARNING") as logs:
            reused = self.refresh(self.first, REMOTE_ADDR="198.51.100.23")
        self.assertEqual(reused.status_code, status.HTTP_401_UNAUTHORIZED)
        # Hırsızın elindeki yeni zincir, kullanıcının diğer cihazı ve erişim anahtarları da düşer.
        self.assertEqual(self.refresh(thief_refresh).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.refresh(other_device).status_code, status.HTTP_401_UNAUTHORIZED)
        me = self.client.get("/api/auth/me/", HTTP_AUTHORIZATION=f"Bearer {thief_access}")
        self.assertEqual(me.status_code, status.HTTP_401_UNAUTHORIZED)
        from accounts.models import User

        user = User.objects.get(email="veli@example.com")
        self.assertEqual(len(logs.output), 1)
        self.assertIn(f"user_id={user.pk}", logs.output[0])
        self.assertIn("198.51.100.23", logs.output[0])
        self.assertNotIn(self.first, logs.output[0])  # anahtarın kendisi loglanmaz
        # Yeniden giriş çalışır.
        self.assertEqual(self.client.post(LOGIN, CREDENTIALS, format="json").status_code, status.HTTP_200_OK)

    def test_race_loser_gets_401_and_no_second_chain(self):
        # Eşzamanlı iki istekte ikincisi "kara listede mi" denetimini birinciyle aynı anda geçer ve kara listeye
        # yazarken benzersizlik kısıtına takılır. Bu durum burada sırayla taklit edilir.
        from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

        self.assertEqual(self.refresh(self.first).status_code, status.HTTP_200_OK)
        before = OutstandingToken.objects.count()
        exists = mock.patch("accounts.views.token_is_blacklisted", return_value=False)
        with exists:
            response = self.refresh(self.first)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(OutstandingToken.objects.count(), before)  # yeni anahtar verilmedi
        self.assertEqual(BlacklistedToken.objects.filter(token__jti__isnull=False).count(), 1)

    def test_session_has_absolute_lifetime(self):
        from accounts import tokens

        now = tokens.time.time()
        token = self.first
        # 29. günde yenileme çalışır, auth_time zincir boyunca taşınır.
        with mock.patch.object(tokens.time, "time", return_value=now + 29 * 86400):
            response = self.refresh(token)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            token = response.cookies[COOKIE].value
        from rest_framework_simplejwt.tokens import UntypedToken

        self.assertAlmostEqual(UntypedToken(token)["auth_time"], int(now), delta=5)
        # 30 günü (FAMSECUR_SESSION_MAX_DAYS) geçince reddedilir.
        with mock.patch.object(tokens.time, "time", return_value=now + 30 * 86400 + 60):
            self.assertEqual(self.refresh(token).status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(FAMSECUR_SESSION_MAX_DAYS=1)
    def test_session_lifetime_is_configurable(self):
        from accounts import tokens

        with mock.patch.object(tokens.time, "time", return_value=tokens.time.time() + 86400 + 60):
            self.assertEqual(self.refresh(self.first).status_code, status.HTTP_401_UNAUTHORIZED)


def postgres_url():
    import os

    url = os.environ.get("DATABASE_URL", "")
    return url if url.startswith(("postgres://", "postgresql://")) else ""


@unittest.skipUnless(postgres_url(), "Eşzamanlılık testi yalnızca DATABASE_URL PostgreSQL olduğunda çalışır.")
class ConcurrentRefreshTests(TransactionTestCase):
    """FS-005: aynı yenileme anahtarıyla eşzamanlı 10 istekten yalnızca biri yeni anahtar almalı (satır kilidi).
    SQLite satır kilidini desteklemediği için bu test PostgreSQL'de koşar; SQLite'ta yarışı kaybeden isteğin
    yolu RefreshReuseTests.test_race_loser_gets_401_and_no_second_chain ile denenir."""

    def test_only_one_concurrent_refresh_wins(self):
        import threading

        from django.core.cache import cache
        from django.db import connection
        from rest_framework.test import APIClient

        from accounts.models import User
        from accounts.tokens import VersionedRefreshToken

        cache.clear()
        user = User.objects.create_user("veli@example.com", "Guclu.Sifre123")
        token = str(VersionedRefreshToken.for_user(user))
        barrier = threading.Barrier(10)
        codes = []

        def worker():
            try:
                client = APIClient()
                barrier.wait()
                codes.append(client.post(REFRESH, {"refresh": token}, format="json").status_code)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(codes), [200] + [401] * 9)


class ResourceLimitTests(BaseAPITest):
    """FS-006: /api/check/ hız sınırlı olmalı; aile başına cihaz, beyaz liste ve engel listesi kaydı sınırlı olmalı."""

    def setUp(self):
        super().setUp()
        self.register()
        self.login_as()
        from shield.models import Family

        self.family = Family.objects.get(owner__email="veli@example.com")

    def test_check_is_throttled_per_user(self):
        from shield.models import BlockEvent

        codes = [self.client.post("/api/check/", {"domain": f"bet{i}x.com"}, format="json").status_code
                 for i in range(61)]
        self.assertNotIn(status.HTTP_429_TOO_MANY_REQUESTS, codes[:60])
        self.assertEqual(codes[60], status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertLessEqual(BlockEvent.objects.filter(family=self.family).count(), 60)

    def test_check_rate_comes_from_environment(self):
        from django.conf import settings

        self.assertEqual(settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["check"], "60/minute")
        result = run_manage("shell", "-c", "from django.conf import settings; "
                            "print(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['check'])",
                            DJANGO_DEBUG="1", FAMSECUR_CHECK_RATE="120/minute")
        self.assertEqual(result.stdout.strip().splitlines()[-1], "120/minute", result.stderr)
        result = run_manage("check", DJANGO_DEBUG="1", FAMSECUR_CHECK_RATE="çok")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAMSECUR_CHECK_RATE", result.stderr)

    def test_device_limit(self):
        from shield.models import Device

        Device.objects.bulk_create([Device(family=self.family, name=f"Cihaz {i}") for i in range(50)])
        response = self.client.post("/api/devices/", {"name": "Fazla"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("en fazla 50 cihaz", response.data["detail"])
        self.assertEqual(Device.objects.filter(family=self.family).count(), 50)

    @override_settings(FAMSECUR_MAX_WHITELIST=3, FAMSECUR_MAX_BLOCKLIST=2)
    def test_whitelist_and_blocklist_limits(self):
        for path, limit in (("/api/whitelist/", 3), ("/api/blocklist/", 2)):
            with self.subTest(path=path):
                codes = [self.client.post(path, {"domain": f"{path[5:10]}{i}.com"}, format="json").status_code
                         for i in range(limit + 1)]
                self.assertEqual(codes, [201] * limit + [400])
        response = self.client.post("/api/blocklist/", {"domain": "baska.com"}, format="json")
        self.assertIn("en fazla 2 kayıt", response.data["detail"])


class RegisterEnumerationTests(BaseAPITest):
    """FS-003: kayıt uç noktası sıkı sınırlı olmalı ve "zaten var" mesajı Türkçe olmalı. Mesaj hesabın varlığını
    söylemeye devam eder (e-posta doğrulamalı akış yok); bu kalan risk README'de yazılıdır."""

    def test_duplicate_email_message_is_turkish(self):
        self.register()
        response = self.register()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["errors"]["email"], ["Bu e-posta adresiyle zaten bir hesap var."])
        self.assertNotIn("user", str(response.data))

    def test_register_is_limited_to_five_per_hour(self):
        codes = [self.register(email=f"veli{i}@example.com").status_code for i in range(6)]
        self.assertEqual(codes[:5], [status.HTTP_201_CREATED] * 5)
        self.assertEqual(codes[5], status.HTTP_429_TOO_MANY_REQUESTS)
        # Kimlik FS-001'deki gibi IPv6'da /64: aynı ağdaki başka adres de sınıra takılır.
        self.client.cookies.clear()
        from django.core.cache import cache

        cache.clear()
        codes = [self.register(email=f"v6-{i}@example.com", REMOTE_ADDR=f"2001:db8::{i + 1}").status_code
                 for i in range(6)]
        self.assertEqual(codes[5], status.HTTP_429_TOO_MANY_REQUESTS)


class AdminHierarchyTests(BaseAPITest):
    """FS-007: süper kullanıcı olmayan bir API yöneticisi diğer yöneticilere ve süper kullanıcıya dokunamamalı,
    yönetici oluşturamamalı; yönetici işlemleri famsecur.audit'e yazılmalı."""

    def setUp(self):
        super().setUp()
        from accounts.models import User

        self.root = User.objects.create_superuser("root@example.com", "Guclu.Sifre123")
        self.admin = User.objects.create_user("admin@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)
        self.other_admin = User.objects.create_user("admin2@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)
        self.parent = User.objects.create_user("veli@example.com", "Guclu.Sifre123")

    def as_user(self, email):
        self.client.credentials()
        self.login_as(email)

    def new_user(self, role):
        return self.client.post("/api/admin/users/", {"email": f"yeni-{role}@example.com", "password": "Guclu.Sifre123",
                                                      "first_name": "Yeni", "role": role}, format="json")

    def test_plain_admin_cannot_touch_admins_or_superusers(self):
        self.as_user("admin@example.com")
        for target in (self.root, self.other_admin):
            with self.subTest(target=target.email):
                url = f"/api/admin/users/{target.pk}/"
                response = self.client.patch(url, {"is_active": False}, format="json")
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
                self.assertIn("süper kullanıcı", response.data["detail"])
                self.assertEqual(self.client.delete(url).status_code, status.HTTP_403_FORBIDDEN)
                target.refresh_from_db()
                self.assertTrue(target.is_active)
        response = self.new_user("admin")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("süper kullanıcı", response.data["detail"])

    def test_plain_admin_can_still_manage_parents(self):
        self.as_user("admin@example.com")
        self.assertEqual(self.new_user("parent").status_code, status.HTTP_201_CREATED)
        url = f"/api/admin/users/{self.parent.pk}/"
        self.assertEqual(self.client.patch(url, {"is_active": False}, format="json").status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_204_NO_CONTENT)

    def test_superuser_can_manage_admins(self):
        self.as_user("root@example.com")
        self.assertEqual(self.new_user("admin").status_code, status.HTTP_201_CREATED)
        url = f"/api/admin/users/{self.other_admin.pk}/"
        self.assertEqual(self.client.patch(url, {"is_active": False}, format="json").status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_204_NO_CONTENT)

    def test_admin_actions_are_audited(self):
        self.as_user("root@example.com")
        with self.assertLogs("famsecur.audit", "INFO") as logs:
            created = self.new_user("parent").data
            self.client.patch(f"/api/admin/users/{created['id']}/", {"is_active": False}, format="json")
            self.client.delete(f"/api/admin/users/{created['id']}/")
            source = self.client.post("/api/threat-sources/", {"name": "Denetim", "category": "phishing",
                                                               "domains": "kotu.example"}, format="json").data
            self.client.patch(f"/api/threat-sources/{source['id']}/", {"description": "x"}, format="json")
            with mock.patch("shield.views.refresh_source", return_value=1):
                self.client.post(f"/api/threat-sources/{source['id']}/refresh/")
            self.client.delete(f"/api/threat-sources/{source['id']}/")
        output = "\n".join(logs.output)
        for action in ("user.create", "user.update", "user.delete", "threat_source.create",
                       "threat_source.update", "threat_source.refresh", "threat_source.delete"):
            self.assertIn(f"action={action}", output)
        self.assertIn(f"actor_id={self.root.pk}", output)
        self.assertIn("actor_email=root@example.com", output)
        self.assertIn("target=user:", output)
        self.assertIn("yeni-parent@example.com", output)
        self.assertNotIn("Guclu.Sifre123", output)
        # Yetkisiz deneme de kaydedilir.
        self.as_user("admin@example.com")
        with self.assertLogs("famsecur.audit", "WARNING") as denied:
            self.client.delete(f"/api/admin/users/{self.root.pk}/")
        self.assertIn("reddedildi", denied.output[0])


class InputValidationTests(BaseAPITest):
    """FS-009: doğrulanmayan girdiler 500 değil 400 dönmeli; 500'ler (traceback) loglanmalı."""

    def setUp(self):
        super().setUp()
        self.register()
        self.login_as()
        self.client.raise_request_exception = False

    def test_invalid_device_filter_returns_400(self):
        for value in ("abc", "1.5", "9" * 30, "-1", "0"):
            with self.subTest(value=value):
                response = self.client.get("/api/events/", {"device": value})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("device", response.data["errors"])
        self.assertEqual(self.client.get("/api/events/", {"device": "5"}).status_code, status.HTTP_200_OK)

    def test_non_object_consent_body_returns_400(self):
        for body in ([1], "x", 5, {"kind": ["plus_ozet"], "give": True}, {"kind": {"a": 1}},
                     {"kind": "ticari_ileti", "give": "evet"}):
            with self.subTest(body=body):
                response = self.client.post("/api/consents/", body, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(set(response.data), {"detail", "errors"})
        response = self.client.post("/api/consents/", {"kind": "ticari_ileti", "give": True}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_null_character_in_query_returns_400(self):
        # PostgreSQL metin sorgusunda NUL karakterini reddeder (ValueError → 500); SQLite'ta da 400 olmalı.
        for path, param in (("/api/events/", "search"), ("/api/events/", "category"), ("/api/whitelist/", "search"),
                            ("/api/blocklist/", "search"), ("/api/admin/users/", "search")):
            with self.subTest(path=path, param=param):
                response = self.client.get(path, {param: "a\x00b"})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("geçersiz karakter", response.json()["detail"])

    def test_server_errors_are_logged(self):
        import logging

        logger = logging.getLogger("django.request")
        self.assertTrue(any(isinstance(h, logging.StreamHandler) for h in logger.handlers))
        self.assertLessEqual(logger.level, logging.ERROR)
        with mock.patch("shield.views.check_domain", side_effect=RuntimeError("beklenmeyen hata")), \
                self.assertLogs("django.request", "ERROR") as logs:
            response = self.client.post("/api/check/", {"domain": "ornek.com"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("RuntimeError", "\n".join(logs.output))


def ut1_archive(empty_members, domains=b"ornek-bahis.com\nikinci-bahis.com\n", domains_first=False):
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        def add_domains():
            info = tarfile.TarInfo("gambling/domains")
            info.size = len(domains)
            archive.addfile(info, io.BytesIO(domains))

        if domains_first:
            add_domains()
        for i in range(empty_members):
            archive.addfile(tarfile.TarInfo(f"gambling/bos{i}"), io.BytesIO(b""))
        if not domains_first:
            add_domains()
    return buffer.getvalue()


class Ut1ArchiveMemberLimitTests(BaseAPITest):
    """FS-008: UT1 arşivindeki üye sayısı sınırlı olmalı (akış hâlinde okunur, getmembers() yok)."""

    def fetch(self, data):
        from shield import fetchers

        with mock.patch.object(fetchers, "_get", return_value=data), \
                mock.patch.object(fetchers, "UT1_CATEGORIES", {"gambling": "gambling"}):
            return fetchers.fetch_ut1()

    def test_archive_with_too_many_members_is_rejected(self):
        from shield import fetchers

        self.assertEqual(fetchers.UT1_MAX_MEMBERS, 1000)
        with self.assertRaisesRegex(ValueError, r"beklenenden fazla dosya var \(en fazla 1000\); liste değiştirilmedi"):
            self.fetch(ut1_archive(1000))

    def test_normal_archive_works(self):
        expected = {"ornek-bahis.com": "gambling", "ikinci-bahis.com": "gambling"}
        self.assertEqual(self.fetch(ut1_archive(5)), expected)
        # domains dosyası bulununca okuma durur; arkasındaki üyeler sayılmaz.
        self.assertEqual(self.fetch(ut1_archive(5000, domains_first=True)), expected)

    def test_refresh_keeps_old_list_on_rejection(self):
        from shield import fetchers
        from shield.models import ThreatSource

        source = ThreatSource.objects.create(name="UT1 bahis", category="gambling", domains="eski.com",
                                             source_url=fetchers.UT1_DOWNLOAD.format(name="gambling"))
        with mock.patch.object(fetchers, "_get", return_value=ut1_archive(1500)), \
                mock.patch.object(fetchers, "UT1_CATEGORIES", {"gambling": "gambling"}), \
                self.assertRaises(ValueError):
            fetchers.refresh_source(source)
        source.refresh_from_db()
        self.assertEqual(source.domains, "eski.com")
        self.assertIn("beklenenden fazla dosya", source.last_fetch_error)


SSRF_ALLOWED = "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/gambling-onlydomains.txt"
CONFUSING_URLS = (
    "https://evil.example%2f@raw.githubusercontent.com/liste.txt",
    "https://evil.example\\@raw.githubusercontent.com/liste.txt",
    "https://kullanici@raw.githubusercontent.com/liste.txt",
    "https://kullanici:sifre@raw.githubusercontent.com/liste.txt",
    "https://raw.githubusercontent.com%2f@evil.example/liste.txt",
)


class SourceUrlParsingTests(BaseAPITest):
    """FS-011: denetlenen sunucu adı ile bağlanılan ad aynı olmalı; kullanıcı bilgisi ve netloc'ta %, \\, @ reddedilir."""

    def test_parser_differential_exists_for_these_urls(self):
        # Sorunun kaynağı: urlparse izinli adı görür, urllib başka bir "host"a bağlanmaya çalışır.
        from urllib.parse import urlparse
        from urllib.request import Request

        url = CONFUSING_URLS[0]
        self.assertEqual(urlparse(url).hostname, "raw.githubusercontent.com")
        self.assertEqual(Request(url).host, "evil.example/@raw.githubusercontent.com")

    def test_confusing_urls_are_rejected(self):
        from shield import fetchers

        for url in CONFUSING_URLS:
            with self.subTest(url=url), self.assertRaisesRegex(fetchers.UnsafeSourceURL, "kullanıcı adı|karakter"):
                fetchers.check_source_url(url, resolve=False)

    def test_allowed_url_still_passes(self):
        from shield import fetchers

        fetchers.check_source_url(SSRF_ALLOWED, resolve=False)
        fetchers.check_source_url(SSRF_ALLOWED.replace("https://raw.githubusercontent.com", "HTTPS://RAW.GITHUBUSERCONTENT.COM:443"),
                                  resolve=False)

    def test_serializer_and_fetcher_use_the_same_check(self):
        from shield import fetchers
        from accounts.models import User

        User.objects.create_user("admin@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)
        self.login_as("admin@example.com")
        for url in CONFUSING_URLS[:2]:
            response = self.client.post("/api/threat-sources/", {"name": f"Kaynak {url[-30:]}", "category": "gambling",
                                                                 "source_url": url}, format="json")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("source_url", response.data["errors"])
        # İndirme yolu da aynı denetimi yapar; ağa çıkmadan reddeder.
        with mock.patch.object(fetchers.socket, "create_connection", side_effect=AssertionError("ağa çıkıldı")):
            for url in CONFUSING_URLS:
                with self.subTest(url=url), self.assertRaises(fetchers.UnsafeSourceURL):
                    fetchers._download(url, timeout=1)

    def test_connection_host_is_the_checked_hostname(self):
        from shield import fetchers

        seen = []

        def fake_connect(self):
            seen.append(self.host)
            raise OSError("ağ yok")

        import os

        no_proxy = {key: "" for key in os.environ if key.lower() in ("https_proxy", "http_proxy", "all_proxy")}
        with mock.patch.dict(os.environ, no_proxy), \
                mock.patch.object(fetchers._PinnedHTTPSConnection, "connect", fake_connect), self.assertRaises(Exception):
            fetchers._download(SSRF_ALLOWED, timeout=1)
        self.assertEqual(seen, ["raw.githubusercontent.com"])
        # Son savunma: bağlantı sınıfı izin listesinde olmayan bir ada bağlanmaz.
        with mock.patch.object(fetchers.socket, "getaddrinfo", side_effect=AssertionError("ad çözüldü")), \
                self.assertRaises(fetchers.UnsafeSourceURL):
            fetchers._PinnedHTTPSConnection("evil.example/@raw.githubusercontent.com").connect()


PRINT_CORS = "from django.conf import settings; print(settings.CORS_ALLOWED_ORIGINS)"


class HardeningSettingsTests(BaseAPITest):
    """Sertleştirme (raporun 7. bölümü)."""

    def test_cors_default_is_empty_in_production(self):
        # 7.1: localhost kaynakları yalnızca DEBUG açıkken varsayılan.
        import os

        self.assertNotIn("CORS_ALLOWED_ORIGINS", os.environ)
        result = run_manage("shell", "-c", PRINT_CORS, **PROD_ENV)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "[]", result.stderr)
        result = run_manage("shell", "-c", PRINT_CORS, **PROD_ENV, CORS_ALLOWED_ORIGINS="https://famsecur.com")
        self.assertEqual(result.stdout.strip().splitlines()[-1], "['https://famsecur.com']", result.stderr)
        result = run_manage("shell", "-c", PRINT_CORS, DJANGO_DEBUG="1")
        self.assertIn("http://localhost:5173", result.stdout)


class SchedulerLockPathTests(BaseAPITest):
    """7.7: zamanlayıcı kilidi herkesin yazabildiği geçici klasörde değil, uygulamaya ait bir dizinde."""

    def test_default_lock_is_inside_application_directory(self):
        import os
        import tempfile

        from django.conf import settings

        from shield import scheduler

        with mock.patch.dict(os.environ, {"FAMSECUR_SCHEDULER_LOCK": ""}):
            path = scheduler.lock_path()
        self.assertEqual(path, os.path.join(settings.BASE_DIR, "var", "famsecur-scheduler.lock"))
        self.assertFalse(path.startswith(tempfile.gettempdir()))

    def test_default_directory_is_created(self):
        import os
        import tempfile

        from shield import scheduler

        base = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"FAMSECUR_SCHEDULER_LOCK": ""}), \
                override_settings(BASE_DIR=base), mock.patch.object(scheduler, "_lock_handle", None):
            self.assertTrue(scheduler.holds_lock())
            self.assertTrue(os.path.isfile(os.path.join(base, "var", "famsecur-scheduler.lock")))
            if os.name != "nt":
                self.assertEqual(os.stat(os.path.join(base, "var")).st_mode & 0o777, 0o700)
            scheduler._lock_handle.close()

    def test_missing_custom_directory_gives_clear_error(self):
        import os

        from shield import scheduler

        missing = "/olmayan-dizin-famsecur/zamanlayici.lock"
        with mock.patch.dict(os.environ, {"FAMSECUR_SCHEDULER_LOCK": missing}), \
                mock.patch.object(scheduler, "_lock_handle", None), \
                self.assertLogs("shield.scheduler", "ERROR") as logs:
            self.assertFalse(scheduler.holds_lock())
        self.assertIn("FAMSECUR_SCHEDULER_LOCK", logs.output[0])
        self.assertIn("/olmayan-dizin-famsecur", logs.output[0])


class UsomPagingTests(BaseAPITest):
    """7.10: fetch_usom sunucunun bildirdiği sayfa sayısına sınırsız güvenmemeli."""

    def fake_usom(self, page_count, calls):
        import json

        def get(url, timeout):
            calls.append(url)
            return json.dumps({"pageCount": page_count, "models": [
                {"url": "sahte-banka.com", "desc": "BP", "criticality_level": 3}]}).encode()
        return get

    def test_too_many_pages_is_rejected(self):
        from shield import fetchers

        calls = []
        with mock.patch.object(fetchers, "_get", self.fake_usom(10_000, calls)), \
                self.assertRaisesRegex(ValueError, "en fazla 200 sayfa"):
            fetchers.fetch_usom("phishing")
        self.assertEqual(len(calls), 1)  # ilk sayfadan sonra durur

    def test_normal_paging_works(self):
        from shield import fetchers

        calls = []
        with mock.patch.object(fetchers, "_get", self.fake_usom(3, calls)):
            self.assertEqual(fetchers.fetch_usom("phishing"), {"sahte-banka.com"})
        self.assertEqual(len(calls), 6)  # domain ve url türleri için 3'er sayfa


class GunicornBindingDocsTests(BaseAPITest):
    """7.3: örnek systemd unit'i ve belgeler gunicorn'un yalnızca 127.0.0.1'e bağlanmasını söylemeli."""

    def test_service_example_binds_to_loopback_only(self):
        from .test_security import BACKEND_DIR

        unit = (BACKEND_DIR.parent / "deploy" / "famsecur.service.example").read_text(encoding="utf-8")
        exec_start = unit[unit.index("ExecStart="):unit.index("Restart=")]
        self.assertIn("--bind 127.0.0.1:8000", exec_start)
        self.assertNotIn("0.0.0.0", exec_start)
        self.assertIn("Environment=FAMSECUR_SCHEDULER_LOCK=/run/famsecur/scheduler.lock", unit)
        self.assertIn("RuntimeDirectory=famsecur", unit)
        nginx = (BACKEND_DIR.parent / "deploy" / "nginx.conf.example").read_text(encoding="utf-8")
        self.assertIn("deploy/famsecur.service.example", nginx)
        self.assertIn("proxy_pass http://127.0.0.1:8000;", nginx)
