"""FamSecur web API ayarları.

Gizli değerler ortam değişkenlerinden okunur; geliştirme için güvenli olmayan
varsayılanlar yalnızca DEBUG açıkken kullanılır.
"""

import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

# DEBUG yalnızca açıkça DJANGO_DEBUG=1 verilince açılır; değişken unutulursa site üretim ayarlarıyla açılır
# (ya da gizli anahtarlar eksikse hiç açılmaz). Geliştirme için bkz. backend/.env.example ve README, "Kurulum".
DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"

# Depoda herkese açık duran geliştirme anahtarları: yalnızca DEBUG açıkken kullanılır, üretimde reddedilir.
DEV_SECRET_KEY = "dev-only-insecure-key-change-me-in-production-0123456789"  # nosec B105
DEV_JWT_SIGNING_KEY = "dev-only-insecure-jwt-signing-key-change-me-in-production-0123456789"
MIN_KEY_LENGTH = 50
KEY_HELP = 'Üretmek için: python -c "import secrets; print(secrets.token_urlsafe(64))"'


def secret_from_env(name, dev_value):
    """Gizli anahtarı ortam değişkeninden okur. DEBUG kapalıyken değişken zorunludur; geliştirme
    anahtarına eşit ya da MIN_KEY_LENGTH karakterden kısa bir değerle sunucu açılmaz. Hata mesajı
    anahtarın kendisini göstermez."""
    value = os.environ.get(name, "")
    if DEBUG:
        return value or dev_value
    if not value.strip():
        raise ImproperlyConfigured(
            f"{name} ortam değişkeni üretimde (DJANGO_DEBUG=0) zorunludur. {KEY_HELP}. "
            "Geliştirme yapıyorsanız DJANGO_DEBUG=1 verin (bkz. backend/.env.example)."
        )
    if value in (DEV_SECRET_KEY, DEV_JWT_SIGNING_KEY):
        raise ImproperlyConfigured(
            f"{name} depodaki geliştirme anahtarıyla aynı; bu anahtar herkese açıktır ve üretimde "
            f"kullanılamaz. {KEY_HELP}."
        )
    if len(value) < MIN_KEY_LENGTH:
        raise ImproperlyConfigured(f"{name} en az {MIN_KEY_LENGTH} karakter olmalıdır. {KEY_HELP}.")
    return value


SECRET_KEY = secret_from_env("DJANGO_SECRET_KEY", DEV_SECRET_KEY)
# JWT'ler SECRET_KEY ile değil ayrı bir anahtarla imzalanır: SECRET_KEY sızsa ya da değiştirilse bile
# oturumlar etkilenmez; JWT anahtarı değiştirilince verilmiş bütün erişim/yenileme anahtarları geçersiz olur.
JWT_SIGNING_KEY = secret_from_env("DJANGO_JWT_SIGNING_KEY", DEV_JWT_SIGNING_KEY)
if not DEBUG and JWT_SIGNING_KEY == SECRET_KEY:
    raise ImproperlyConfigured(
        f"DJANGO_JWT_SIGNING_KEY, DJANGO_SECRET_KEY ile aynı olamaz; ayrı bir anahtar üretin. {KEY_HELP}."
    )

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")


def env_list(name, default=""):
    """Virgülle ayrılmış ortam değişkenini boş öğeler olmadan listeye çevirir."""
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "accounts",
    "shield",
    "content",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# DATABASE_URL verilirse (ör. postgres://kullanici:sifre@sunucu:5432/famsecur) o veritabanı,
# verilmezse geliştirme için SQLite kullanılır.
if os.environ.get("DATABASE_URL"):
    import dj_database_url

    DATABASES = {
        "default": dj_database_url.parse(
            os.environ["DATABASE_URL"], conn_max_age=600, conn_health_checks=True
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("DJANGO_DB_PATH", BASE_DIR / "db.sqlite3"),
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "tr"
TIME_ZONE = "Europe/Istanbul"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Hız sınırında istemcinin kimliği (IP adresi) için önünde kaç ters vekil (nginx, Caddy) olduğu.
# Tanımsız bırakılırsa DRF istemcinin gönderdiği X-Forwarded-For başlığını olduğu gibi kimlik sayar ve
# her istekte farklı bir değer gönderen sınırı tamamen atlatır.
#   0 (varsayılan) → X-Forwarded-For yok sayılır, bağlantının adresi (REMOTE_ADDR) kullanılır
#   1              → tek bir ters vekil arkasında; vekil X-Forwarded-For'u $remote_addr ile ezmelidir
#                    (bkz. README, "Hız sınırları")
_num_proxies_env = os.environ.get("DJANGO_NUM_PROXIES", "").strip() or "0"
try:
    _num_proxies = int(_num_proxies_env)
except ValueError:
    _num_proxies = -1
if _num_proxies < 0:
    raise ImproperlyConfigured(
        f"DJANGO_NUM_PROXIES ortam değişkeni geçersiz: {_num_proxies_env!r}. "
        "Önünüzdeki ters vekil sayısını 0 veya pozitif bir tam sayı olarak verin (nginx arkasında 1)."
    )

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "EXCEPTION_HANDLER": "config.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "NUM_PROXIES": _num_proxies,
    "DEFAULT_THROTTLE_RATES": {
        "public_analyze": "30/minute",
        "contact": "5/hour",
        "auth": "20/minute",
        "blocked_domains": "60/minute",
        "admin_blocked_domains": "120/minute",
        "threat_summary": "30/minute",
    },
}

SIMPLE_JWT = {
    "SIGNING_KEY": JWT_SIGNING_KEY,
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
}

# Yenileme (refresh) anahtarı JavaScript'in okuyamadığı bir çerezde taşınır; yalnızca /api/auth/
# altındaki isteklerle gönderilir. Erişim (access) anahtarı istemcide yalnızca bellekte tutulur.
REFRESH_COOKIE_NAME = "famsecur_refresh"
REFRESH_COOKIE_PATH = "/api/auth/"
REFRESH_COOKIE_SAMESITE = "Strict"
REFRESH_COOKIE_SECURE = not DEBUG

# Demo hesap bilgileri yalnızca geliştirmede (DEBUG açıkken) API belgesinde görünür.
DEMO_LOGIN_HINT = (
    "demo hesabıyla giriş yapın "
    "(ebeveyn: `ebeveyn@famsecur.com` / `Ebeveyn.12345`, yönetici: `admin@famsecur.com` / `Admin.12345`)"
)
API_LOGIN_HINT = DEMO_LOGIN_HINT if DEBUG else "kendi hesabınızın e-posta adresi ve şifresiyle giriş yapın"

# API belgesi (/api/schema/, /api/docs/, /api/redoc/) kime açık:
#   tanımsız → DEBUG açıksa "public", kapalıysa "off"
#   public   → herkese açık
#   admin    → yalnızca yönetici (role=admin); tarayıcıda /django-admin/ girişiyle açılan Django oturumu
#              ya da JWT Bearer başlığı kabul edilir
#   off      → her durumda kapalı (404)
API_DOCS_MODES = ("public", "admin", "off")
FAMSECUR_API_DOCS = os.environ.get("FAMSECUR_API_DOCS", "").strip().lower() or ("public" if DEBUG else "off")
if FAMSECUR_API_DOCS not in API_DOCS_MODES:
    raise ImproperlyConfigured(
        f"FAMSECUR_API_DOCS ortam değişkeni geçersiz: {os.environ.get('FAMSECUR_API_DOCS')!r}. "
        "Geçerli değerler: public, admin, off (ya da tanımsız bırakın)."
    )

SPECTACULAR_SETTINGS = {
    "TITLE": "FamSecur API",
    "DESCRIPTION": (
        "FamSecur ebeveyn koruma sisteminin REST API belgesi.\n\n"
        "**Nasıl denenir?**\n"
        f"1. `POST /api/auth/login/` uç noktasını açın, *Try it out* ile {API_LOGIN_HINT}.\n"
        "2. Yanıttaki `access` değerini kopyalayın.\n"
        "3. Sağ üstteki **Authorize** düğmesine basıp yapıştırın. Artık kilitli uç noktaları deneyebilirsiniz.\n"
        "4. Erişim anahtarının süresi (30 dk) dolunca `POST /api/auth/refresh/` uç noktasını gövdesi boş "
        "(`{}`) gönderin: yenileme anahtarı girişte tarayıcıya httpOnly çerez olarak kaydedildiği için "
        "otomatik gider. Dönen yeni `access` değerini yeniden **Authorize**'a yapıştırın.\n\n"
        "Yenileme anahtarı yanıt gövdesinde dönmez; `famsecur_refresh` çerezinde taşınır. Tarayıcı dışı "
        "istemciler (curl, Postman) bu çerezi saklayıp göndermeli ya da anahtarı gövdede `refresh` alanıyla "
        "göndermelidir.\n\n"
        "Tüm hatalar `{\"detail\": \"...\", \"errors\": {alan: [mesaj]}}` biçiminde Türkçe döner."
    ),
    "VERSION": "1.0.0",
    "ENUM_NAME_OVERRIDES": {
        "EventActionEnum": "shield.models.BlockEvent.Action",
        "DecisionActionEnum": ["allow", "block"],
    },
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True, "filter": True},
    "TAGS": [
        {"name": "Kimlik doğrulama", "description": "Kayıt, giriş, oturum yenileme ve profil."},
        {"name": "Aile ve politika", "description": "Ebeveynin ailesi ve koruma politikası."},
        {"name": "Cihazlar", "description": "Ailenin cihazları (CRUD)."},
        {"name": "Beyaz liste", "description": "Ailenin her zaman izin verdiği alan adları (CRUD)."},
        {"name": "Engel olayları", "description": "Karar motorunun engellediği istekler: okuma, silme, istatistik."},
        {"name": "Karar motoru", "description": "Alan adını değerlendirme (ebeveyn) ve sitedeki canlı demo (herkese açık)."},
        {"name": "Tehdit kaynakları", "description": "Tüm ailelerde geçerli engel listeleri; yönetimi yöneticidedir."},
        {"name": "SSS", "description": "Sıkça sorulan sorular; yönetimi yöneticidedir."},
        {"name": "İletişim talepleri", "description": "Ziyaretçi talep gönderir, yönetici yönetir."},
        {"name": "Yönetim", "description": "Yalnızca yönetici: kullanıcı yönetimi ve platform istatistikleri."},
    ],
}

# Tehdit kaynaklarının indirilebileceği ek sunucular (virgülle ayrılmış alan adları, ör. "liste.ornek.org").
# Varsayılan kaynakların, USOM'un, UT1'in ve resmî kumar sicilinin sunucuları zaten izinlidir (shield/fetchers.py).
FAMSECUR_SOURCE_EXTRA_HOSTS = env_list("FAMSECUR_SOURCE_EXTRA_HOSTS")

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
# Yenileme çerezinin farklı adresteki arayüzden gelen isteklerle de gönderilebilmesi için.
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# Üretim güvenlik ayarları (DEBUG kapalıyken). Ters vekil (nginx, Caddy) arkasında HTTPS
# sonlandırılıyorsa DJANGO_SECURE_PROXY_SSL_HEADER=1 ile X-Forwarded-Proto başlığına güvenilir.
if os.environ.get("DJANGO_SECURE_PROXY_SSL_HEADER") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

if not DEBUG:
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SECURE_SSL_REDIRECT", "1") == "1"
    # HSTS kısa bir süreyle başlar; site HTTPS'te sorunsuz çalıştığı görülünce ortam değişkeniyle
    # artırılır (ör. 31536000 = 1 yıl). Tarayıcı bu süre boyunca siteye yalnızca HTTPS ile gider.
    SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_SECURE_HSTS_SECONDS", "3600"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = os.environ.get("DJANGO_SECURE_HSTS_PRELOAD") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    # HSTS preload listesine girmek geri alınması aylar süren bir karardır ve en az 1 yıllık HSTS
    # ister; bu yüzden varsayılan kapalıdır ve check --deploy'un bu konudaki uyarısı susturulur.
    if not SECURE_HSTS_PRELOAD:
        SILENCED_SYSTEM_CHECKS = ["security.W021"]
