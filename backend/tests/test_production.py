"""Üretim (DEBUG kapalı) davranışı: API belgesinin erişimi, belgede demo şifresi olmaması ve
demo verisi komutlarının korunması.

Ayarlar modül yüklenirken ortam değişkenlerinden hesaplandığı için ortam değişkenine bağlı
kısımlar (DEBUG'a göre açıklama, FAMSECUR_API_DOCS'un varsayılanı ve doğrulaması) ayrı bir süreçte
manage.py ile denenir. Belge adreslerinin kuralı istek anında settings.FAMSECUR_API_DOCS'u okuduğundan
URL'leri yeniden yüklemeye gerek yoktur; override_settings yeterlidir.
"""

import io

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from rest_framework.test import APITestCase

from accounts.models import User
from content.models import ContactRequest

from .test_security import run_manage

DOC_URLS = ("/api/schema/", "/api/docs/", "/api/redoc/")
DEMO_PASSWORDS = ("Ebeveyn.12345", "Admin.12345")
PROD_ENV = {"DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": "test-icin-sahte-ama-yeterince-uzun-bir-anahtar-0123456789"}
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
                                {"username": email, "password": "Guclu.Sifre123", "next": "/api/docs/"})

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
