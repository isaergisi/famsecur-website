import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema, extend_schema_view, inline_serializer
from rest_framework import generics, serializers, status, viewsets
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, Throttled
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from config.audit import audit, user_target
from config.schema import AUTH_ERRORS, E400, E401, E404, E429
from config.throttling import LoginFailureLimiter

from .models import User
from .permissions import IsAdminRole, TrustedOrigin
from .serializers import (
    AdminUserSerializer,
    ChangePasswordSerializer,
    LoginSerializer,
    RegisterSerializer,
    UserSerializer,
)
from .tokens import RotatingRefreshToken, VersionedRefreshToken, session_expired, token_matches_user

audit_logger = logging.getLogger("famsecur.audit")

SUPERUSER_ONLY_MESSAGE = "Yöneticileri ve süper kullanıcıyı yalnızca süper kullanıcı oluşturabilir, kapatabilir veya silebilir."

TAG = "Kimlik doğrulama"
COOKIE_NOTE = (
    "Yenileme anahtarı (7 gün) yanıt gövdesinde dönmez; httpOnly `famsecur_refresh` çerezinde, "
    "yalnızca `/api/auth/` altındaki isteklerle gönderilecek şekilde saklanır."
)
AuthResponse = inline_serializer(
    name="OturumYaniti",
    fields={
        "user": UserSerializer(),
        "access": serializers.CharField(help_text="Erişim anahtarı (30 dk). Authorize düğmesine bu yapıştırılır."),
    },
)
RefreshRequest = inline_serializer(
    name="YenilemeIstegi",
    fields={
        "refresh": serializers.CharField(
            required=False,
            help_text="İsteğe bağlı. Boş bırakılırsa çerezdeki yenileme anahtarı kullanılır.",
        ),
    },
)


def set_refresh_cookie(response, refresh):
    """Yenileme anahtarını JavaScript'in okuyamadığı, yalnızca /api/auth/ altına giden bir çereze yazar."""
    response.set_cookie(
        settings.REFRESH_COOKIE_NAME,
        str(refresh),
        max_age=int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()),
        path=settings.REFRESH_COOKIE_PATH,
        secure=settings.REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )
    return response


def clear_refresh_cookie(response):
    response.delete_cookie(
        settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )
    return response


def refresh_from_request(request):
    """Yenileme anahtarını gövdedeki `refresh` alanından (Swagger, curl), yoksa çerezden okur."""
    token = request.data.get("refresh") if isinstance(request.data, dict) else None
    return token or request.COOKIES.get(settings.REFRESH_COOKIE_NAME) or None


def session_expired_response(detail="Oturumun süresi dolmuş veya oturum kapatılmış. Lütfen yeniden giriş yapın."):
    return clear_refresh_cookie(Response({"detail": detail, "errors": {}}, status=status.HTTP_401_UNAUTHORIZED))


def blacklist_user_tokens(user):
    """Kullanıcının kara listede olmayan bütün yenileme anahtarlarını kara listeye alır. Eşzamanlı bir
    yenileme aynı anahtarı kara listeye yazmışsa çakışma yok sayılır."""
    outstanding = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    BlacklistedToken.objects.bulk_create([BlacklistedToken(token=token) for token in outstanding], ignore_conflicts=True)


def token_is_blacklisted(outstanding):
    return BlacklistedToken.objects.filter(token=outstanding).exists()


def revoke_all_sessions(user, request):
    """Yeniden kullanım tespitinde: kullanıcının bütün yenileme anahtarlarını kara listeye alır ve
    token_version'ı artırarak erişim anahtarlarını da geçersiz kılar. Anahtarın kendisi loglanmaz."""
    blacklist_user_tokens(user)
    user.revoke_tokens()
    user.save(update_fields=["token_version"])
    audit_logger.warning(
        "Kara listedeki yenileme anahtarı yeniden kullanıldı; kullanıcının bütün oturumları kapatıldı "
        "(user_id=%s, ip=%s).", user.pk, BaseThrottle().get_ident(request),
    )


@extend_schema(
    tags=[TAG],
    summary="Kayıt ol",
    description="Yeni ebeveyn hesabı açar; aile ve varsayılan koruma politikası otomatik oluşturulur. "
                "Erişim anahtarı döner. " + COOKIE_NOTE,
    auth=[],
    responses={201: AuthResponse, 400: E400, 429: E429},
)
class RegisterView(generics.CreateAPIView):
    """POST /api/auth/register/ — yeni ebeveyn hesabı açar ve oturum anahtarlarını döndürür."""

    serializer_class = RegisterSerializer
    permission_classes = [TrustedOrigin]
    # Girişten daha sıkı (FS-003): "bu e-posta zaten var" yanıtıyla toplu hesap taraması yavaşlasın.
    throttle_scope = "register"

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = VersionedRefreshToken.for_user(user)
        response = Response(
            {"user": UserSerializer(user).data, "access": str(refresh.access_token)},
            status=status.HTTP_201_CREATED,
        )
        return set_refresh_cookie(response, refresh)


@extend_schema(
    tags=[TAG],
    summary="Giriş yap",
    description="E-posta ve şifreyle giriş yapar. Dönen `access` anahtarını sağ üstteki **Authorize** düğmesine yapıştırın. "
                + COOKIE_NOTE,
    auth=[],
    responses={200: AuthResponse, 400: E400, 401: E401, 429: E429},
)
class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    permission_classes = [TrustedOrigin]
    throttle_scope = "auth"

    def post(self, request, *args, **kwargs):
        # IP sınırına (auth) ek olarak hesap bazlı başarısız deneme sınırı (FS-001).
        email = request.data.get("email") if isinstance(request.data, dict) else None
        limiter = LoginFailureLimiter(email) if isinstance(email, str) and email.strip() else None
        if limiter is not None:
            wait = limiter.wait()
            if wait is not None:
                raise Throttled(wait=wait)
        try:
            response = super().post(request, *args, **kwargs)
        except AuthenticationFailed:
            if limiter is not None:
                limiter.record_failure()
            raise
        if limiter is not None:
            limiter.reset()
        refresh = response.data.pop("refresh", None)
        if refresh:
            set_refresh_cookie(response, refresh)
        return response


@extend_schema(
    tags=[TAG],
    summary="Oturumu yenile",
    description="Gövdede `refresh` verilirse onunla, verilmezse `famsecur_refresh` çerezindeki yenileme anahtarıyla "
                "yeni bir erişim anahtarı alır. Swagger'da gövdeyi `{}` bırakmanız yeterlidir. "
                "Kullanılan yenileme anahtarı kara listeye alınır, yenisi çereze yazılır.",
    auth=[],
    request=RefreshRequest,
    responses={200: inline_serializer("YenilemeYaniti", {"access": serializers.CharField()}), 401: E401},
)
class RefreshView(APIView):
    permission_classes = [TrustedOrigin]
    authentication_classes = []

    def post(self, request):
        raw = refresh_from_request(request)
        if not raw:
            return session_expired_response("Oturum bulunamadı. Lütfen giriş yapın.")
        try:
            token = RotatingRefreshToken(raw)  # imza, süre, tür; kara liste aşağıda kilit altında
        except TokenError:
            return session_expired_response()
        user = User.objects.filter(pk=token.payload.get(jwt_settings.USER_ID_CLAIM)).first()
        if user is None or not user.is_active or not token_matches_user(token, user) or session_expired(token):
            return session_expired_response()

        # Yenileme atomik (FS-005): aynı anahtarla eşzamanlı gelen isteklerden yalnızca biri yeni anahtar alır.
        # PostgreSQL'de OutstandingToken satırı select_for_update ile kilitlenir; diğer istekler bekler, sonra
        # anahtarı kara listede bulur. SQLite satır kilidini desteklemez (select_for_update etkisizdir); orada
        # da BlacklistedToken.token'ın benzersizliği güvenliği sağlar: kara listeye ikinci yazma
        # IntegrityError alır ve o istek 401 döner. Kara listeye get_or_create değil create ile yazılır.
        with transaction.atomic():
            # Modelin varsayılan sıralaması (user) dış birleşim ekler; PostgreSQL onu FOR UPDATE ile kilitlemez.
            outstanding = (
                OutstandingToken.objects.order_by().select_for_update(of=("self",))
                .filter(jti=token[jwt_settings.JTI_CLAIM]).first()
            )
            if outstanding is None:
                return session_expired_response()
            if token_is_blacklisted(outstanding):
                # Zaten kullanılmış (döndürülmüş ya da çıkışta kapatılmış) anahtar tekrar geldi: anahtar
                # çalınmış olabilir. Hangi kopyanın meşru olduğu bilinemediği için bütün zincir iptal edilir.
                revoke_all_sessions(user, request)
                return session_expired_response()
            try:
                with transaction.atomic():
                    BlacklistedToken.objects.create(token=outstanding)
            except IntegrityError:
                return session_expired_response()
            new = VersionedRefreshToken.for_user(user, auth_time=token["auth_time"])
        response = Response({"access": str(new.access_token)})
        return set_refresh_cookie(response, new)


@extend_schema(
    tags=[TAG],
    summary="Çıkış yap",
    description="Yenileme anahtarını (gövdedeki `refresh` alanından, yoksa çerezden) kara listeye alır ve çerezi siler. "
                "Anahtar yoksa veya geçersizse 400 döner.",
    auth=[],
    request=RefreshRequest,
    responses={204: None, 400: E400},
)
class LogoutView(APIView):
    permission_classes = [TrustedOrigin]
    authentication_classes = []

    def post(self, request):
        token = refresh_from_request(request)
        try:
            if not token:
                raise TokenError("anahtar yok")
            RefreshToken(token).blacklist()
        except TokenError:
            response = Response(
                {"detail": "Oturum anahtarı geçersiz veya oturum zaten kapatılmış.", "errors": {}},
                status=status.HTTP_400_BAD_REQUEST,
            )
            return clear_refresh_cookie(response)
        return clear_refresh_cookie(Response(status=status.HTTP_204_NO_CONTENT))


@extend_schema_view(
    get=extend_schema(tags=[TAG], summary="Profilimi getir", responses={200: UserSerializer, 401: E401}),
    put=extend_schema(tags=[TAG], summary="Profilimi güncelle", responses={200: UserSerializer, 400: E400, 401: E401}),
    patch=extend_schema(tags=[TAG], summary="Profilimi kısmen güncelle", responses={200: UserSerializer, 400: E400, 401: E401}),
)
class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


@extend_schema(
    tags=[TAG],
    summary="Şifre değiştir",
    description="Şifreyi değiştirir ve kullanıcının bütün yenileme anahtarlarını kara listeye alır; `token_version` "
                "arttığı için diğer cihazlardaki oturumlar, erişim anahtarları dâhil, hemen kapanır. Bu oturum için "
                "yeni anahtarlar verilir. Kullanıcı başına saatte 5 istekle sınırlıdır.",
    request=ChangePasswordSerializer,
    responses={200: inline_serializer("SifreYaniti", {"detail": serializers.CharField(), "access": serializers.CharField()}), 400: E400, 401: E401, 429: E429},
)
class ChangePasswordView(APIView):
    # Kullanıcı başına (erişim anahtarını ele geçiren biri mevcut şifreyi sınırsız deneyemesin).
    throttle_scope = "password_change"

    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        # new_password, ChangePasswordSerializer.validate_new_password içinde denetlendi.
        request.user.set_password(serializer.validated_data["new_password"])  # nosemgrep: unvalidated-password
        request.user.save(update_fields=["password", "token_version"])  # set_password token_version'ı artırdı
        blacklist_user_tokens(request.user)
        refresh = VersionedRefreshToken.for_user(request.user)
        response = Response({"detail": "Şifreniz güncellendi.", "access": str(refresh.access_token)})
        return set_refresh_cookie(response, refresh)


@extend_schema_view(
    list=extend_schema(summary="Kullanıcıları listele", description="`?search=` ile e-posta/ad araması, `?role=parent|admin` ile rol filtresi."),
    create=extend_schema(summary="Kullanıcı oluştur", description="Yönetici rolüyle hesabı yalnızca süper kullanıcı açabilir (403).", responses={201: AdminUserSerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Kullanıcı ayrıntısı", responses={200: AdminUserSerializer, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Hesabı aktif/pasif yap", description="Yönetici yalnızca `is_active` alanını değiştirebilir; diğer alanlar 400 döner. Yönetici ya da süper kullanıcı hesabını yalnızca süper kullanıcı değiştirebilir (403).", responses={200: AdminUserSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Kullanıcıyı sil", description="Yönetici kendi hesabını silemez (400). Yönetici ya da süper kullanıcı hesabını yalnızca süper kullanıcı silebilir (403).", responses={204: None, 400: E400, 404: E404, **AUTH_ERRORS}),
)
@extend_schema(tags=["Yönetim"])
class AdminUserViewSet(viewsets.ModelViewSet):
    """Yönetici: tüm kullanıcılar üzerinde CRUD."""

    serializer_class = AdminUserSerializer
    permission_classes = [IsAdminRole]
    # Var olan hesapta yalnızca aktiflik değişir (PATCH); tüm alanları değiştiren PUT kapalı.
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        qs = User.objects.select_related("family").all()
        search = self.request.query_params.get("search")
        role = self.request.query_params.get("role")
        if search:
            qs = qs.filter(Q(email__icontains=search) | Q(first_name__icontains=search) | Q(last_name__icontains=search))
        if role:
            qs = qs.filter(role=role)
        return qs

    def destroy(self, request, *args, **kwargs):
        if self.get_object() == request.user:
            return Response(
                {"detail": "Kendi hesabınızı silemezsiniz.", "errors": {}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    def require_superuser_for(self, action, target=None, role=None):
        """Yönetici hiyerarşisi (FS-007): yönetici ya da süper kullanıcı olan bir hesabı kapatmak, silmek ve
        yönetici rolüyle hesap açmak yalnızca süper kullanıcıya serbesttir. Ele geçirilmiş tek bir yönetici
        hesabı diğer yöneticileri kilitleyemesin."""
        actor = self.request.user
        if actor.is_superuser:
            return
        if (target is not None and (target.is_superuser or target.is_admin)) or role == User.Role.ADMIN:
            audit(self.request, f"{action}.denied", user_target(target) if target else f"role:{role}",
                  level=logging.WARNING, sonuc="reddedildi")
            raise PermissionDenied(SUPERUSER_ONLY_MESSAGE)

    def perform_create(self, serializer):
        self.require_superuser_for("user.create", role=serializer.validated_data.get("role", User.Role.PARENT))
        user = serializer.save()
        audit(self.request, "user.create", user_target(user), role=user.role)

    def perform_update(self, serializer):
        self.require_superuser_for("user.update", target=serializer.instance)
        user = serializer.save()
        audit(self.request, "user.update", user_target(user), is_active=user.is_active)

    def perform_destroy(self, instance):
        self.require_superuser_for("user.delete", target=instance)
        target = user_target(instance)
        instance.delete()
        audit(self.request, "user.delete", target)
