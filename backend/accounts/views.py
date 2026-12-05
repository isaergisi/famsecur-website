from django.conf import settings
from django.db.models import Q
from drf_spectacular.utils import extend_schema, extend_schema_view, inline_serializer
from rest_framework import generics, serializers, status, viewsets
from rest_framework.exceptions import AuthenticationFailed, Throttled
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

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
from .tokens import VersionedRefreshToken, token_matches_user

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


class VersionedTokenRefreshSerializer(TokenRefreshSerializer):
    """Yenilemeden önce kullanıcının aktif olduğunu ve anahtarın token_version'ının güncel olduğunu
    denetler (FS-004); simplejwt 5.3.x yenilemede is_active'e de bakmıyordu."""

    token_class = VersionedRefreshToken

    def validate(self, attrs):
        refresh = self.token_class(attrs["refresh"])
        user = User.objects.filter(pk=refresh.payload.get(jwt_settings.USER_ID_CLAIM)).first()
        if user is None or not user.is_active or not token_matches_user(refresh, user):
            raise AuthenticationFailed("Oturum geçersiz.", code="token_revoked")
        return super().validate(attrs)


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


def session_expired(detail="Oturumun süresi dolmuş veya oturum kapatılmış. Lütfen yeniden giriş yapın."):
    return clear_refresh_cookie(Response({"detail": detail, "errors": {}}, status=status.HTTP_401_UNAUTHORIZED))


def blacklist_user_tokens(user):
    """Kullanıcının kara listede olmayan bütün yenileme anahtarlarını kara listeye alır."""
    outstanding = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    BlacklistedToken.objects.bulk_create([BlacklistedToken(token=token) for token in outstanding])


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
    throttle_scope = "auth"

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
        token = refresh_from_request(request)
        if not token:
            return session_expired("Oturum bulunamadı. Lütfen giriş yapın.")
        serializer = VersionedTokenRefreshSerializer(data={"refresh": token})
        try:
            serializer.is_valid(raise_exception=True)
        except (TokenError, AuthenticationFailed, User.DoesNotExist):
            return session_expired()
        response = Response({"access": serializer.validated_data["access"]})
        return set_refresh_cookie(response, serializer.validated_data["refresh"])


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
    create=extend_schema(summary="Kullanıcı oluştur", responses={201: AdminUserSerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Kullanıcı ayrıntısı", responses={200: AdminUserSerializer, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Hesabı aktif/pasif yap", description="Yönetici yalnızca `is_active` alanını değiştirebilir; diğer alanlar 400 döner.", responses={200: AdminUserSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Kullanıcıyı sil", description="Yönetici kendi hesabını silemez (400).", responses={204: None, 400: E400, 404: E404, **AUTH_ERRORS}),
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
