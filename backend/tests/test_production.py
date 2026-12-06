"""Üretim (DEBUG kapalı) davranışı: API belgesinin erişimi, belgede demo şifresi olmaması,
demo verisi komutlarının korunması, gizli anahtarların ve JWT imza anahtarının doğrulanması, örnek nginx
ayarındaki güvenlik başlıkları.

Ayarlar modül yüklenirken ortam değişkenlerinden hesaplandığı için ortam değişkenine bağlı
kısımlar (DEBUG'a göre açıklama, FAMSECUR_API_DOCS'un varsayılanı ve doğrulaması) ayrı bir süreçte
manage.py ile denenir. Belge adreslerinin kuralı istek anında settings.FAMSECUR_API_DOCS'u okuduğundan
URL'leri yeniden yüklemeye gerek yoktur; override_settings yeterlidir.
"""

import io
import os
import re
import subprocess
import sys
from unittest import mock

import jwt
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.state import token_backend

from accounts.models import User
from content.models import ContactRequest

from .test_security import BACKEND_DIR, TEST_REDIS_URL, run_manage

DOC_URLS = ("/api/schema/", "/api/docs/", "/api/redoc/")
DEMO_PASSWORDS = ("Ebeveyn.12345", "Admin.12345")
PROD_ENV = {
    "DJANGO_DEBUG": "0",
    "DJANGO_SECRET_KEY": "test-icin-sahte-ama-yeterince-uzun-bir-anahtar-0123456789",
    "DJANGO_JWT_SIGNING_KEY": "test-icin-ayri-ve-yeterince-uzun-bir-jwt-imza-anahtari-9876543210",
    "REDIS_URL": TEST_REDIS_URL,
}
PRINT_DOCS_MODE = "from django.conf import settings; print(settings.FAMSECUR_API_DOCS)"


def env(**values):
    """Testi çalıştıran ortamdaki FAMSECUR_API_DOCS'u ezerek alt süreç ortamı kurar."""
    return {"FAMSECUR_API_DOCS": "", **values}


class ApiDescriptionTests(APITestCase):
    def test_production_description_has_no_demo_passwords(self):
        result = run_manage("spectacular", **env(**PROD_ENV))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FamSecur API", result.stdout)
        self.assertIn("kendi hesabınızın", result.stdout)
        for password in DEMO_PASSWORDS:
            self.assertNotIn(password, result.stdout)
        self.assertNotIn("ebeveyn@famsecur.com", result.stdout)

    def test_development_description_keeps_demo_accounts(self):
        result = run_manage("spectacular", **env(DJANGO_DEBUG="1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        for password in DEMO_PASSWORDS:
            self.assertIn(password, result.stdout)


class ApiDocsSettingTests(APITestCase):
    def mode(self, **values):
        result = run_manage("shell", "-c", PRINT_DOCS_MODE, **env(**values))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip().splitlines()[-1]

    def test_default_depends_on_debug(self):
        self.assertEqual(self.mode(DJANGO_DEBUG="1"), "public")
        self.assertEqual(self.mode(**PROD_ENV), "off")

    def test_explicit_values_are_used(self):
        self.assertEqual(self.mode(**PROD_ENV, FAMSECUR_API_DOCS="public"), "public")
        self.assertEqual(self.mode(**PROD_ENV, FAMSECUR_API_DOCS=" Admin "), "admin")
        self.assertEqual(self.mode(DJANGO_DEBUG="1", FAMSECUR_API_DOCS="off"), "off")

    def test_invalid_value_stops_startup(self):
        result = run_manage("check", **env(**PROD_ENV, FAMSECUR_API_DOCS="acik"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAMSECUR_API_DOCS", result.stderr)
        self.assertIn("public, admin, off", result.stderr)


class ApiDocsAccessTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(email="yonetici@example.com", password="Guclu.Sifre123",
                                              role=User.Role.ADMIN, is_staff=True)
        self.parent = User.objects.create_user(email="veli@example.com", password="Guclu.Sifre123")

    def assert_codes(self, expected):
        for url in DOC_URLS:
            self.assertEqual(self.client.get(url).status_code, expected, url)

    def jwt_login(self, email):
        response = self.client.post("/api/auth/login/", {"email": email, "password": "Guclu.Sifre123"}, format="json")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")

    @override_settings(FAMSECUR_API_DOCS="public")
    def test_public_is_open_to_everyone(self):
        self.assert_codes(200)

    @override_settings(FAMSECUR_API_DOCS="off")
    def test_off_returns_404_even_for_admin(self):
        self.assert_codes(404)
        self.client.force_login(self.admin)
        self.assert_codes(404)

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_admin_mode_rejects_anonymous_and_parents(self):
        self.assert_codes(403)
        page = self.client.get("/api/docs/")
        self.assertIn("/django-admin/login/?next=/api/docs/", page.content.decode())
        self.assertEqual(self.client.get("/api/schema/").json()["errors"], {})
        self.client.force_login(self.parent)  # Django oturumu
        self.assert_codes(403)
        self.client.logout()
        self.jwt_login("veli@example.com")
        self.assert_codes(403)

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_admin_mode_allows_admin_session(self):
        self.client.force_login(self.admin)  # /django-admin/ girişiyle açılan oturumun aynısı
        self.assert_codes(200)

    def admin_site_login(self, email):
        """Gerçek /django-admin/ giriş formunu kullanır (force_login değil)."""
        return self.client.post("/django-admin/login/?next=/api/docs/",
                                {"username": email, "password": "Guclu.Sifre123", "next": "/api/docs/"},
                                format="multipart")  # Django admin formu; API istemcisinin varsayılanı JSON

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_admin_mode_with_real_django_admin_login(self):
        response = self.admin_site_login("yonetici@example.com")
        self.assertRedirects(response, "/api/docs/", fetch_redirect_response=False)
        self.assert_codes(200)

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_admin_without_is_staff_cannot_open_docs_in_browser(self):
        User.objects.filter(pk=self.admin.pk).update(is_staff=False)
        response = self.admin_site_login("yonetici@example.com")
        self.assertEqual(response.status_code, 200)  # giriş formu hatayla yeniden gösterilir
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assert_codes(403)

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_admin_mode_allows_admin_jwt_for_schema(self):
        self.jwt_login("yonetici@example.com")
        self.assertEqual(self.client.get("/api/schema/").status_code, 200)

    @override_settings(FAMSECUR_API_DOCS="admin")
    def test_inactive_admin_is_rejected(self):
        self.admin.is_active = False
        self.admin.save()
        self.client.force_login(self.admin)
        self.assert_codes(403)


class SeedCommandTests(APITestCase):
    @override_settings(DEBUG=False)
    def test_seed_demo_refuses_without_force_in_production(self):
        with self.assertRaisesMessage(CommandError, "--force"):
            call_command("seed_demo", stdout=io.StringIO(), stderr=io.StringIO())
        self.assertFalse(User.objects.exists())

    @override_settings(DEBUG=False)
    def test_seed_demo_runs_with_force_and_warns(self):
        out, err = io.StringIO(), io.StringIO()
        call_command("seed_demo", "--force", stdout=out, stderr=err)
        self.assertIn("UYARI", err.getvalue())
        self.assertTrue(User.objects.filter(email="admin@famsecur.com", role=User.Role.ADMIN).exists())
        self.assertTrue(User.objects.filter(email="ebeveyn@famsecur.com").exists())

    @override_settings(DEBUG=False)
    def test_seed_families_refuses_without_force_in_production(self):
        with self.assertRaisesMessage(CommandError, "--force"):
            call_command("seed_families", stdout=io.StringIO(), stderr=io.StringIO())
        self.assertFalse(User.objects.exists())
        self.assertFalse(ContactRequest.objects.exists())

    @override_settings(DEBUG=False)
    def test_seed_families_runs_with_force(self):
        err = io.StringIO()
        call_command("seed_families", "--force", stdout=io.StringIO(), stderr=err)
        self.assertIn("UYARI", err.getvalue())
        self.assertEqual(User.objects.count(), 10)

    @override_settings(DEBUG=True)
    def test_development_needs_no_force(self):
        err = io.StringIO()
        call_command("seed_families", stdout=io.StringIO(), stderr=err)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(User.objects.count(), 10)


# "manage.py test" alt süreçlere DJANGO_DEBUG=1 geçirir; ayar doğrulaması bu değişkenler olmadan denenir.
KEY_ENV = ("DJANGO_DEBUG", "DJANGO_SECRET_KEY", "DJANGO_JWT_SIGNING_KEY", "DATABASE_URL", "REDIS_URL",
           "FAMSECUR_ALLOW_LOCAL_CACHE")
GOOD_SECRET = PROD_ENV["DJANGO_SECRET_KEY"]
GOOD_JWT = PROD_ENV["DJANGO_JWT_SIGNING_KEY"]


def import_settings(code="pass", **values):
    """config.settings'i yalnızca verilen ortam değişkenleriyle ayrı bir süreçte içe aktarır."""
    full_env = {key: value for key, value in os.environ.items() if key not in KEY_ENV}
    full_env.update(values)
    return subprocess.run(
        [sys.executable, "-c", f"import config.settings as s; {code}"],
        cwd=BACKEND_DIR, env=full_env, capture_output=True, text=True, timeout=60,
    )


class SecretKeySettingsTests(SimpleTestCase):
    def assert_refused(self, message, **values):
        result = import_settings(**values)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn(message, result.stderr)
        return result

    def assert_starts(self, code, **values):
        result = import_settings(code, **values)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_forgotten_debug_variable_means_production(self):
        # Değişken unutulursa geliştirme anahtarlarıyla açılmak yerine gerçek anahtar istenir.
        self.assert_refused("DJANGO_SECRET_KEY ortam değişkeni üretimde")
        self.assert_refused("DJANGO_SECRET_KEY ortam değişkeni üretimde", DJANGO_DEBUG="true")
        self.assertEqual(
            self.assert_starts("print(s.DEBUG)", DJANGO_SECRET_KEY=GOOD_SECRET, DJANGO_JWT_SIGNING_KEY=GOOD_JWT,
                               REDIS_URL=TEST_REDIS_URL),
            "False",
        )

    def test_development_uses_separate_dev_only_keys(self):
        code = (
            "print(s.DEBUG, s.SECRET_KEY == s.DEV_SECRET_KEY, "
            "s.SIMPLE_JWT['SIGNING_KEY'] == s.DEV_JWT_SIGNING_KEY, s.SECRET_KEY != s.SIMPLE_JWT['SIGNING_KEY'])"
        )
        self.assertEqual(self.assert_starts(code, DJANGO_DEBUG="1"), "True True True True")

    def test_secret_key_is_required_and_checked(self):
        prod = {"DJANGO_DEBUG": "0", "DJANGO_JWT_SIGNING_KEY": GOOD_JWT}
        self.assert_refused("DJANGO_SECRET_KEY ortam değişkeni üretimde", **prod)
        self.assert_refused("DJANGO_SECRET_KEY ortam değişkeni üretimde", **prod, DJANGO_SECRET_KEY="   ")
        self.assert_refused("DJANGO_SECRET_KEY depodaki geliştirme anahtarıyla aynı",
                            **prod, DJANGO_SECRET_KEY=settings.DEV_SECRET_KEY)
        short = "kisa-ama-gizli-anahtar-" + "k" * 26  # 49 karakter
        result = self.assert_refused("DJANGO_SECRET_KEY en az 50 karakter", **prod, DJANGO_SECRET_KEY=short)
        self.assertNotIn(short, result.stderr)  # hata mesajı anahtarı göstermez

    def test_jwt_signing_key_is_required_and_checked(self):
        prod = {"DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": GOOD_SECRET}
        self.assert_refused("DJANGO_JWT_SIGNING_KEY ortam değişkeni üretimde", **prod)
        for dev_key in (settings.DEV_JWT_SIGNING_KEY, settings.DEV_SECRET_KEY):
            self.assert_refused("DJANGO_JWT_SIGNING_KEY depodaki geliştirme anahtarıyla aynı",
                                **prod, DJANGO_JWT_SIGNING_KEY=dev_key)
        self.assert_refused("DJANGO_JWT_SIGNING_KEY en az 50 karakter", **prod, DJANGO_JWT_SIGNING_KEY="j" * 49)
        self.assert_refused("DJANGO_JWT_SIGNING_KEY, DJANGO_SECRET_KEY ile aynı olamaz",
                            **prod, DJANGO_JWT_SIGNING_KEY=GOOD_SECRET)

    def test_valid_production_keys_are_used(self):
        code = "print(s.DEBUG, s.SECRET_KEY == 's' * 50, s.SIMPLE_JWT['SIGNING_KEY'] == 'j' * 50)"
        result = self.assert_starts(code, DJANGO_DEBUG="0", DJANGO_SECRET_KEY="s" * 50, DJANGO_JWT_SIGNING_KEY="j" * 50,
                                    REDIS_URL=TEST_REDIS_URL)
        self.assertEqual(result, "False True True")

    def test_only_manage_py_test_turns_debug_on_by_default(self):
        full_env = {key: value for key, value in os.environ.items() if key not in KEY_ENV}
        result = subprocess.run([sys.executable, "manage.py", "check"], cwd=BACKEND_DIR, env=full_env,
                                capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY ortam değişkeni üretimde", result.stderr)


ISSUE_TOKEN = "from rest_framework_simplejwt.tokens import AccessToken; t = AccessToken(); t['user_id'] = '1'; print(t)"
VERIFY_TOKEN = (
    "import os\n"
    "from rest_framework_simplejwt.exceptions import TokenError\n"
    "from rest_framework_simplejwt.tokens import AccessToken\n"
    "try:\n    AccessToken(os.environ['FAMSECUR_TEST_TOKEN']); print('gecerli')\n"
    "except TokenError:\n    print('gecersiz')"
)


class JwtSigningKeyTests(APITestCase):
    def setUp(self):
        User.objects.create_user(email="veli@example.com", password="Guclu.Sifre123")
        self.admin = User.objects.create_user(email="yonetici@example.com", password="Guclu.Sifre123",
                                              role=User.Role.ADMIN, is_staff=True)

    def access_token(self):
        self.client.credentials()
        response = self.client.post("/api/auth/login/", {"email": "veli@example.com", "password": "Guclu.Sifre123"},
                                    format="json")
        return response.data["access"]

    def me(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return self.client.get("/api/auth/me/")

    def test_signing_key_is_not_secret_key(self):
        self.assertNotEqual(settings.SIMPLE_JWT["SIGNING_KEY"], settings.SECRET_KEY)
        self.assertEqual(token_backend.signing_key, settings.SIMPLE_JWT["SIGNING_KEY"])

    def test_admin_token_forged_with_secret_key_is_rejected(self):
        payload = jwt.decode(self.access_token(), options={"verify_signature": False})  # nosemgrep: unverified-jwt-decode (test: sahte anahtar denemesi için içerik okunuyor)
        payload["user_id"] = str(self.admin.pk)
        forged = jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")
        self.assertEqual(self.me(forged).status_code, 401)
        # Aynı içerik JWT imza anahtarıyla imzalanınca geçer: ret yalnızca anahtardan kaynaklanır.
        signed = jwt.encode(payload, settings.SIMPLE_JWT["SIGNING_KEY"], algorithm="HS256")
        self.assertEqual(self.me(signed).data["email"], "yonetici@example.com")

    def test_changing_secret_key_keeps_tokens_valid(self):
        token = self.access_token()
        with override_settings(SECRET_KEY="tamamen-baska-ve-yeni-bir-django-gizli-anahtari-0123456789"):
            self.assertEqual(self.me(token).status_code, 200)

    def test_changing_signing_key_rejects_old_tokens(self):
        token = self.access_token()
        self.assertEqual(self.me(token).status_code, 200)
        # Açılışta kurulan imza nesnesi, yeni anahtarla kurulmuş olanla değiştirilir (yeniden başlatmanın karşılığı).
        rotated = TokenBackend(token_backend.algorithm, "yeni-ve-yeterince-uzun-bir-jwt-imza-anahtari-0123456789")
        with mock.patch("rest_framework_simplejwt.state.token_backend", rotated):
            self.assertEqual(self.me(token).status_code, 401)
            self.assertEqual(self.me(self.access_token()).status_code, 200)  # yeni anahtarla verilen geçer

    def test_key_rotation_across_restarts(self):
        # Ayarlar ve imza anahtarı açılışta okunur; gerçek bir yeniden başlatma ayrı süreçlerle denenir.
        issued = run_manage("shell", "-c", ISSUE_TOKEN, **PROD_ENV)
        self.assertEqual(issued.returncode, 0, issued.stderr)
        token = issued.stdout.strip().splitlines()[-1]

        def verify(**changes):
            result = run_manage("shell", "-c", VERIFY_TOKEN, **{**PROD_ENV, **changes, "FAMSECUR_TEST_TOKEN": token})
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip().splitlines()[-1]

        self.assertEqual(verify(), "gecerli")
        self.assertEqual(verify(DJANGO_SECRET_KEY="tamamen-baska-ve-yeni-bir-django-gizli-anahtari-0123456789"), "gecerli")
        self.assertEqual(verify(DJANGO_JWT_SIGNING_KEY="yeni-ve-yeterince-uzun-bir-jwt-imza-anahtari-0123456789"), "gecersiz")


NGINX_EXAMPLE = BACKEND_DIR.parent / "deploy" / "nginx.conf.example"
SECURITY_HEADERS = ("Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy",
                    "X-Frame-Options", "Content-Security-Policy")


class NginxExampleTests(SimpleTestCase):
    """deploy/nginx.conf.example: ters vekil başlıkları, güvenlik başlıkları ve CSP (yorumlar hariç)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        lines = NGINX_EXAMPLE.read_text(encoding="utf-8").splitlines()
        cls.conf = "\n".join(line.split("#", 1)[0].rstrip() for line in lines)
        main = cls.conf[cls.conf.index("ssl_certificate "):]
        cls.server_level = re.sub(r"\n    location [^\n]*\{.*?\n    \}", "", main, flags=re.S)

    def location(self, prefix):
        match = re.search(rf"\n    location {re.escape(prefix)} \{{(.*?)\n    \}}", self.conf, re.S)
        self.assertIsNotNone(match, prefix)
        return match.group(1)

    def test_django_locations_forward_host_proto_and_overwrite_forwarded_for(self):
        self.assertNotIn("$proxy_add_x_forwarded_for", self.conf)
        for prefix in ("/api/", "/api/auth/", "= /api/analyze/", "= /api/contact-requests/", "/api/threat-sources/",
                       "/django-admin/"):
            block = self.location(prefix)
            self.assertIn("proxy_pass http://127.0.0.1:8000;", block)
            self.assertIn("proxy_set_header Host $host;", block)
            self.assertIn("proxy_set_header X-Forwarded-For $remote_addr;", block)
            self.assertIn("proxy_set_header X-Forwarded-Proto $scheme;", block)
            # Kendi add_header'ı olduğu için sunucu düzeyindeki başlıkları devralmaz; Django'nunkiler iki kez gitmez.
            self.assertIn('add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;', block)
            self.assertNotIn("Content-Security-Policy", block)
            self.assertNotIn("X-Frame-Options", block)

    def test_static_pages_get_all_security_headers(self):
        for header in SECURITY_HEADERS:
            self.assertRegex(self.server_level, rf'add_header {header} "[^"]+" always;')
        self.assertIn('add_header X-Frame-Options "DENY" always;', self.server_level)
        self.assertIn('add_header X-Content-Type-Options "nosniff" always;', self.server_level)
        self.assertIn('add_header Referrer-Policy "strict-origin-when-cross-origin" always;', self.server_level)

    def test_content_security_policy(self):
        csp = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', self.server_level).group(1)
        directives = {part.split()[0]: part.split()[1:] for part in csp.split(";") if part.strip()}
        self.assertEqual(directives["default-src"], ["'self'"])
        self.assertEqual(directives["script-src"], ["'self'", "$famsecur_csp_script_hash"])
        self.assertEqual(directives["style-src"], ["'self'"])
        self.assertEqual(directives["img-src"], ["'self'", "data:"])
        self.assertEqual(directives["font-src"], ["'self'"])
        self.assertEqual(directives["connect-src"], ["'self'", "$famsecur_api_origin"])
        for name, value in (("frame-ancestors", "'none'"), ("base-uri", "'self'"), ("form-action", "'self'"),
                            ("object-src", "'none'")):
            self.assertEqual(directives[name], [value])
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertIn("set $famsecur_csp_script_hash ", self.conf)

    def test_rate_limits_and_body_size(self):
        # Sertleştirme 7.4: Redis düşükken de çalışan vekil düzeyinde sınır ve küçük gövde sınırı.
        for zone in ("famsecur_auth", "famsecur_analyze", "famsecur_contact"):
            self.assertRegex(self.conf, rf"limit_req_zone \$\S+ zone={zone}:10m rate=\d+r/m;")
        self.assertIn("limit_req_status 429;", self.conf)
        self.assertIn("limit_req zone=famsecur_auth ", self.location("/api/auth/"))
        self.assertIn("limit_req zone=famsecur_analyze ", self.location("= /api/analyze/"))
        self.assertIn("limit_req zone=famsecur_contact ", self.location("= /api/contact-requests/"))
        self.assertIn("POST    $binary_remote_addr;", self.conf)  # iletişim formunda yalnızca gönderme
        self.assertIn("client_max_body_size 64k;", self.server_level)
        self.assertIn("client_max_body_size 16m;", self.location("/api/threat-sources/"))
        for prefix in ("/api/", "/api/auth/", "/django-admin/"):
            self.assertNotIn("client_max_body_size", self.location(prefix))

    def test_https_redirect_and_existing_routing_rules(self):
        self.assertIn("return 301 https://$host$request_uri;", self.conf)
        self.assertIn("ssl_certificate ", self.conf)
        self.assertIn("location ~ ^/(panel|yonetim)(/|$) { try_files /spa.html =404; }", self.conf)
        self.assertIn("location / { try_files $uri $uri/index.html =404; }", self.conf)
        self.assertIn("error_page 404 /404.html;", self.conf)
