"""Güvenlik denetimi (GUVENLIK_DENETIMI.md) bulgularının regresyon testleri.

Her sınıfın adı ve belge metni ilgili bulgu kimliğini (FS-xxx) taşır. Testler ağa çıkmaz.
"""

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
