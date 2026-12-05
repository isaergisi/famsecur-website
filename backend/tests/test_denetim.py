"""Güvenlik denetimi (GUVENLIK_DENETIMI.md) bulgularının regresyon testleri.

Her sınıfın adı ve belge metni ilgili bulgu kimliğini (FS-xxx) taşır. Testler ağa çıkmaz.
"""

from unittest import mock
from urllib.parse import urlencode

from django.test import override_settings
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
