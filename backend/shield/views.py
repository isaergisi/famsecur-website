from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view, inline_serializer
from rest_framework import generics, mixins, permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminOrReadOnly, IsAdminRole
from config.audit import audit
from config.schema import AUTH_ERRORS, E400, E404, E429

from .classifier import CATEGORY_LABELS, OFFICIAL_SOURCE_NAME, analyze_domain, official_gambling_domains
from .fetchers import refresh_source, uses_file_feed
from .models import BlockEvent, ConsentRecord, Device, Family, ThreatSource
from .serializers import (
    BlockEntrySerializer,
    BlockEventSerializer,
    ConsentSerializer,
    CheckDomainSerializer,
    DeviceSerializer,
    FamilySerializer,
    PolicySerializer,
    PublicAnalyzeSerializer,
    ThreatSourceSerializer,
    WhitelistEntrySerializer,
)
from .services import ai_prediction, check_domain
from .summary import build_summary


def decision_fields() -> dict:
    return {
        "domain": serializers.CharField(),
        "action": serializers.ChoiceField(choices=["allow", "block"]),
        "category": serializers.CharField(allow_null=True),
        "category_label": serializers.CharField(allow_null=True),
        "score": serializers.IntegerField(help_text="0-100 risk puanı"),
        "reasons": serializers.ListField(child=serializers.CharField(), help_text="Kararın gerekçeleri"),
        "source": serializers.ChoiceField(
            choices=["threat_list", "official_list", "signals", "whitelist", "none", "device_off"],
            help_text="Kararın dayanağı: tehdit listesi, resmî kumar sicili, alan adı işaretleri, beyaz liste",
        ),
    }


AI_FIELD_HELP = "Yapay zekâ risk tahmini (yalnızca listelerde olmayan alan adları için)"
DECISION = inline_serializer("Karar", decision_fields())
DEMO_DECISION = inline_serializer("DemoKarari", {
    **decision_fields(), "ai": serializers.DictField(allow_null=True, help_text=AI_FIELD_HELP),
})
OpenApiResponse_CHECK = inline_serializer("DegerlendirmeYaniti", {
    "decision": DECISION,
    "message": serializers.CharField(),
    "ai": serializers.DictField(allow_null=True, help_text=AI_FIELD_HELP),
    "event": BlockEventSerializer(allow_null=True),
})


# Veritabanındaki tam sayı kimliklerin (BigAutoField) üst sınırı; daha büyük değer SQLite'ta OverflowError verir.
MAX_ID = 2**63 - 1


def positive_int_param(value, name, label):
    """Sorgu parametresini pozitif tam sayıya çevirir; olmazsa 500 yerine alan bazlı 400 (FS-009)."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    if not 0 < number <= MAX_ID:
        raise ValidationError({name: [f"{label} pozitif bir tam sayı olmalı."]})
    return number


def family_of(user) -> Family:
    try:
        return user.family
    except Family.DoesNotExist:
        # Ör. createsuperuser ile açılan hesaplar: aile ilk kullanımda oluşturulur.
        return Family.create_with_defaults(owner=user, name=f"{user.first_name or user.email} Ailesi")


class FamilyScopedMixin:
    """Her kullanıcı yalnızca kendi ailesinin verilerini görür ve değiştirir."""

    related_name: str
    # Aile başına kayıt sınırı (FS-006): ayarın adı ve sınır aşılınca dönen mesaj ({limit} yerine sayı gelir).
    max_items_setting: str | None = None
    max_items_message = ""

    @property
    def family(self) -> Family:
        return family_of(self.request.user)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            # API belgesi üretilirken oturum yoktur; yalnızca modelin türü gerekir.
            return self.get_serializer_class().Meta.model.objects.none()
        return getattr(self.family, self.related_name).all()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.user.is_authenticated:
            context["family"] = self.family
        return context

    def perform_create(self, serializer):
        if self.max_items_setting is None:
            serializer.save(family=self.family)
            return
        limit = getattr(settings, self.max_items_setting)
        with transaction.atomic():
            # Aile satırı kilitlenir; PostgreSQL'de aynı ailenin eşzamanlı eklemeleri sırayla sayılır. SQLite
            # satır kilidini desteklemez; orada eşzamanlı isteklerle sınır 1-2 kayıt aşılabilir.
            family = Family.objects.select_for_update().get(pk=self.family.pk)
            if getattr(family, self.related_name).count() >= limit:
                raise ValidationError(self.max_items_message.format(limit=limit))
            serializer.save(family=family)


@extend_schema_view(
    get=extend_schema(summary="Ailemi getir", description="Aile bilgisi ve özet sayılar."),
    put=extend_schema(summary="Aile bilgisini güncelle", responses={200: FamilySerializer, 400: E400, **AUTH_ERRORS}),
    patch=extend_schema(summary="Aile bilgisini kısmen güncelle", responses={200: FamilySerializer, 400: E400, **AUTH_ERRORS}),
)
@extend_schema(tags=["Aile ve politika"])
class FamilyView(generics.RetrieveUpdateAPIView):
    """GET/PATCH /api/family/"""

    serializer_class = FamilySerializer

    def get_object(self):
        return family_of(self.request.user)


@extend_schema_view(
    get=extend_schema(summary="Koruma politikasını getir"),
    put=extend_schema(summary="Koruma politikasını güncelle", description="Risk eşiği 30-100 arasında olmalı; oltalama ve zararlı yazılım kategorileri kapatılamaz.", responses={200: PolicySerializer, 400: E400, **AUTH_ERRORS}),
    patch=extend_schema(summary="Koruma politikasını kısmen güncelle", description="Risk eşiği 30-100 arasında olmalı; oltalama ve zararlı yazılım kategorileri kapatılamaz.", responses={200: PolicySerializer, 400: E400, **AUTH_ERRORS}),
)
@extend_schema(tags=["Aile ve politika"])
class PolicyView(generics.RetrieveUpdateAPIView):
    """GET/PUT/PATCH /api/policy/"""

    serializer_class = PolicySerializer

    def get_object(self):
        return family_of(self.request.user).policy


@extend_schema_view(
    list=extend_schema(summary="Cihaz listele"),
    create=extend_schema(summary="Cihaz ekle", responses={201: DeviceSerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Cihaz ayrıntısı", responses={200: DeviceSerializer, 404: E404, **AUTH_ERRORS}),
    update=extend_schema(summary="Cihaz güncelle", responses={200: DeviceSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Cihaz kısmen güncelle", responses={200: DeviceSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Cihaz sil", responses={204: None, 404: E404, **AUTH_ERRORS}),
)
@extend_schema(tags=["Cihazlar"])
class DeviceViewSet(FamilyScopedMixin, viewsets.ModelViewSet):
    serializer_class = DeviceSerializer
    related_name = "devices"
    max_items_setting = "FAMSECUR_MAX_DEVICES"
    max_items_message = "Bir ailede en fazla {limit} cihaz olabilir."


@extend_schema_view(
    list=extend_schema(summary="Beyaz liste kaydı listele", parameters=[OpenApiParameter("search", str, description="Alan adında arama")]),
    create=extend_schema(summary="Beyaz liste kaydı ekle", responses={201: WhitelistEntrySerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Beyaz liste kaydı ayrıntısı", responses={200: WhitelistEntrySerializer, 404: E404, **AUTH_ERRORS}),
    update=extend_schema(summary="Beyaz liste kaydı güncelle", responses={200: WhitelistEntrySerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Beyaz liste kaydı kısmen güncelle", responses={200: WhitelistEntrySerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Beyaz liste kaydı sil", responses={204: None, 404: E404, **AUTH_ERRORS}),
)
@extend_schema(tags=["Beyaz liste"])
class WhitelistViewSet(FamilyScopedMixin, viewsets.ModelViewSet):
    serializer_class = WhitelistEntrySerializer
    related_name = "whitelist"
    max_items_setting = "FAMSECUR_MAX_WHITELIST"
    max_items_message = "Beyaz listede en fazla {limit} kayıt olabilir."

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search")
        return qs.filter(domain__icontains=search) if search else qs


@extend_schema_view(
    list=extend_schema(summary="Engel listemi getir", parameters=[OpenApiParameter("search", str, description="Alan adında arama")]),
    create=extend_schema(summary="Engel listesine site ekle", responses={201: BlockEntrySerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Engel listesi kaydı ayrıntısı", responses={200: BlockEntrySerializer, 404: E404, **AUTH_ERRORS}),
    update=extend_schema(summary="Engel listesi kaydı güncelle", responses={200: BlockEntrySerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Engel listesi kaydı kısmen güncelle", responses={200: BlockEntrySerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Engel listesinden çıkar", responses={204: None, 404: E404, **AUTH_ERRORS}),
)
@extend_schema(tags=["Engel listesi"])
class BlockListViewSet(FamilyScopedMixin, viewsets.ModelViewSet):
    """Ailenin elle engellediği siteler. Her pakette çalışır; beyaz liste her zaman önceliklidir."""

    serializer_class = BlockEntrySerializer
    related_name = "blocklist"
    max_items_setting = "FAMSECUR_MAX_BLOCKLIST"
    max_items_message = "Engel listesinde en fazla {limit} kayıt olabilir."

    def get_queryset(self):
        qs = super().get_queryset()
        search = self.request.query_params.get("search")
        return qs.filter(domain__icontains=search) if search else qs


@extend_schema_view(
    list=extend_schema(
        summary="Engel olaylarını listele",
        parameters=[
            OpenApiParameter("category", str, description="Kategori (ör. gambling, adult, phishing, manual)"),
            OpenApiParameter("action", str, description="blocked (engellendi) veya observed (Başlangıç paketinde kaydedildi)"),
            OpenApiParameter("device", int, description="Cihaz kimliği"),
            OpenApiParameter("search", str, description="Alan adında arama (en az 2 karakter)"),
        ],
    ),
    retrieve=extend_schema(summary="Engel olayı ayrıntısı", responses={200: BlockEventSerializer, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Engel olayını sil", responses={204: None, 404: E404, **AUTH_ERRORS}),
    clear=extend_schema(
        summary="Tüm engel olaylarını sil",
        request=None,
        responses={200: inline_serializer("TemizlemeYaniti", {"detail": serializers.CharField(), "deleted": serializers.IntegerField()})},
    ),
    stats=extend_schema(
        summary="Engel istatistikleri",
        description="Kategori, cihaz ve gün bazında sayılar, en çok engellenen alan adları ve haftalık özet.",
        responses={200: inline_serializer("OlayIstatistikleri", {
            "total": serializers.IntegerField(),
            "last_7_days": serializers.IntegerField(),
            "by_category": serializers.ListField(child=serializers.DictField()),
            "by_device": serializers.ListField(child=serializers.DictField()),
            "by_day": serializers.ListField(child=serializers.DictField()),
            "top_domains": serializers.ListField(child=serializers.DictField()),
            "weekly": serializers.DictField(),
        })},
    ),
)
@extend_schema(tags=["Engel olayları"])
class BlockEventViewSet(
    FamilyScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Olaylar yalnızca karar motoru tarafından üretilir; ebeveyn okuyabilir ve silebilir."""

    serializer_class = BlockEventSerializer
    related_name = "events"

    def get_queryset(self):
        qs = super().get_queryset().select_related("device")
        params = self.request.query_params
        if params.get("category"):
            qs = qs.filter(category=params["category"])
        if params.get("action"):
            qs = qs.filter(action=params["action"])
        if params.get("device"):
            qs = qs.filter(device_id=positive_int_param(params["device"], "device", "Cihaz kimliği"))
        if params.get("search"):
            qs = qs.filter(domain__icontains=params["search"])
        return qs

    @action(detail=False, methods=["delete"])
    def clear(self, request):
        deleted, _ = self.family.events.all().delete()
        return Response({"detail": f"{deleted} olay silindi.", "deleted": deleted})

    @action(detail=False, methods=["get"])
    def stats(self, request):
        events = self.family.events.all()
        since = timezone.now() - timedelta(days=7)
        by_day = (
            events.filter(created_at__gte=since)
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
            .order_by("day")
        )
        return Response({
            "total": events.count(),
            "last_7_days": events.filter(created_at__gte=since).count(),
            "by_category": list(events.values("category").annotate(count=Count("id")).order_by("-count")),
            "by_device": list(
                events.exclude(device=None).values("device__name").annotate(count=Count("id")).order_by("-count")[:5]
            ),
            "by_day": [{"day": row["day"].isoformat(), "count": row["count"]} for row in by_day],
            "top_domains": list(events.values("domain").annotate(count=Count("id")).order_by("-count")[:5]),
            "weekly": self._weekly_summary(events),
        })

    @staticmethod
    def _weekly_summary(events):
        """Son 7 günün özeti: gün gün engel sayısı (boş günler 0), önceki haftayla kıyas, öne çıkan kategori/cihaz."""
        today = timezone.localdate()
        start = today - timedelta(days=6)
        week = events.filter(created_at__date__gte=start)
        previous = events.filter(created_at__date__gte=start - timedelta(days=7), created_at__date__lt=start)
        counts = {
            row["day"]: row["count"]
            for row in week.annotate(day=TruncDate("created_at")).values("day").annotate(count=Count("id"))
        }
        top_category = week.values("category").annotate(count=Count("id")).order_by("-count").first()
        top_device = (
            week.exclude(device=None).values("device__name").annotate(count=Count("id")).order_by("-count").first()
        )
        return {
            "start": start.isoformat(),
            "end": today.isoformat(),
            "total": week.count(),
            "previous_total": previous.count(),
            "days": [
                {"day": (start + timedelta(days=i)).isoformat(), "count": counts.get(start + timedelta(days=i), 0)}
                for i in range(7)
            ],
            "top_category": top_category,
            "top_device": {"name": top_device["device__name"], "count": top_device["count"]} if top_device else None,
        }


@extend_schema(
    tags=["Karar motoru"],
    summary="Alan adını aile politikasıyla değerlendir",
    description=(
        "Sıra: cihaz koruması → beyaz liste → tehdit kaynakları → resmî kumar havuzu → sinyal puanlaması. "
        "Engellenirse olay kaydedilir ve **201**, izin verilirse hiçbir şey kaydedilmez ve **200** döner. "
        "Alan adı hiçbir listede yoksa `ai` alanında yapay zekâ risk tahmini de gelir (kararı değiştirmez). "
        "Kullanıcı başına dakikada 60 istekle sınırlıdır (`FAMSECUR_CHECK_RATE`)."
    ),
    request=CheckDomainSerializer,
    responses={
        200: OpenApiResponse_CHECK,
        201: OpenApiResponse_CHECK,
        400: E400,
        429: E429,
        **AUTH_ERRORS,
    },
)
class CheckDomainView(APIView):
    """POST /api/check/ — bir cihazdan gelen DNS sorgusunu aile politikasıyla değerlendirir."""

    # Kullanıcı başına (FS-006): her riskli istek kalıcı bir BlockEvent satırı yazar.
    throttle_scope = "check"

    def post(self, request):
        family = family_of(request.user)
        serializer = CheckDomainSerializer(data=request.data, context={"family": family})
        serializer.is_valid(raise_exception=True)
        result = check_domain(family, serializer.validated_data["domain"], serializer.validated_data.get("device"))
        event = result["event"]
        return Response(
            {
                "decision": result["decision"],
                "message": result["message"],
                "ai": result["ai"],
                "event": BlockEventSerializer(event).data if event else None,
            },
            status=status.HTTP_201_CREATED if event else status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Karar motoru"],
    summary="Canlı demo: alan adını analiz et",
    description="Tanıtım sitesindeki demo. Giriş gerekmez, hiçbir şey kaydedilmez. Dakikada 30 istekle sınırlıdır. Alan adı hiçbir listede yoksa `ai` alanında yapay zekâ risk tahmini de gelir.",
    auth=[],
    request=PublicAnalyzeSerializer,
    responses={200: DEMO_DECISION, 400: E400, 429: E429},
)
class PublicAnalyzeView(APIView):
    """POST /api/analyze/ — tanıtım sitesindeki canlı demo. Hiçbir şey kaydetmez."""

    permission_classes = [permissions.AllowAny]
    throttle_scope = "public_analyze"

    def post(self, request):
        serializer = PublicAnalyzeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        decision = analyze_domain(
            serializer.validated_data["domain"], blocked_domains=ThreatSource.active_domain_map()
        )
        return Response({**decision.to_dict(), "ai": ai_prediction(None, decision)})


@extend_schema_view(
    list=extend_schema(summary="Tehdit kaynağı listele", description="Herkes aktif kaynakları görür; yönetici tümünü görür. Ekleme, güncelleme ve silme yalnızca yöneticidir."),
    create=extend_schema(summary="Tehdit kaynağı ekle", responses={201: ThreatSourceSerializer, 400: E400, **AUTH_ERRORS}),
    retrieve=extend_schema(summary="Tehdit kaynağı ayrıntısı", responses={200: ThreatSourceSerializer, 404: E404, **AUTH_ERRORS}),
    update=extend_schema(summary="Tehdit kaynağı güncelle", responses={200: ThreatSourceSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    partial_update=extend_schema(summary="Tehdit kaynağı kısmen güncelle", responses={200: ThreatSourceSerializer, 400: E400, 404: E404, **AUTH_ERRORS}),
    destroy=extend_schema(summary="Tehdit kaynağı sil", responses={204: None, 404: E404, **AUTH_ERRORS}),
)
@extend_schema(tags=["Tehdit kaynakları"])
class ThreatSourceViewSet(viewsets.ModelViewSet):
    serializer_class = ThreatSourceSerializer
    permission_classes = [IsAdminOrReadOnly]
    throttle_scope = None  # yalnızca özet uç noktası sınırlanır (bkz. summary)

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "view_action": self.action}

    @staticmethod
    def audit_target(source):
        return f"threat_source:{source.pk}:{source.name}"

    def perform_create(self, serializer):
        source = serializer.save()
        audit(self.request, "threat_source.create", self.audit_target(source))

    def perform_update(self, serializer):
        source = serializer.save()
        audit(self.request, "threat_source.update", self.audit_target(source), fields=",".join(sorted(self.request.data)))

    def perform_destroy(self, instance):
        target = self.audit_target(instance)
        instance.delete()
        audit(self.request, "threat_source.delete", target)

    @extend_schema(
        summary="Kaynağı adresinden şimdi güncelle",
        description="Kaynak adresinden (USOM API, UT1 arşivleri, düz metin liste veya XML sicil) alan adlarını çeker. "
                    "Başarısız olursa eski liste korunur ve 502 döner.",
        request=None,
        responses={200: ThreatSourceSerializer, 502: E400, **AUTH_ERRORS},
    )
    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        source = self.get_object()
        try:
            count = refresh_source(source)
        except Exception:
            audit(self.request, "threat_source.refresh", self.audit_target(source), sonuc="basarisiz")
            return Response(
                {"detail": f"Kaynak güncellenemedi, eski liste korundu. {source.last_fetch_error}", "errors": {}},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        audit(self.request, "threat_source.refresh", self.audit_target(source), sonuc="basarili", alan_adi=count)
        data = self.get_serializer(source).data
        data["detail"] = f"{count} alan adı alındı."
        return Response(data)

    @extend_schema(
        summary="Engel listesi özeti",
        description="Tüm aktif kaynaklar ve resmî havuz tekilleştirildikten sonraki benzersiz alan adı sayısı.",
        responses={200: inline_serializer("EngelListesiOzeti", {
            "unique_domains": serializers.IntegerField(),
            "source_total": serializers.IntegerField(),
        }), 429: E429},
    )
    @action(detail=False, methods=["get"], throttle_scope="threat_summary")
    def summary(self, request):
        rows, sources = blocked_domain_rows()
        return Response({"unique_domains": len(rows), "source_total": sum(s["count"] for s in sources)})

    def get_queryset(self):
        qs = ThreatSource.objects.all()
        if self.action == "list":
            qs = qs.defer("domains")  # sayım önbellekten gelir; büyük metin yalnızca gerekirse okunur
        user = self.request.user
        if not (user.is_authenticated and user.is_admin):
            qs = qs.filter(is_active=True)
        return qs


@extend_schema(
    tags=["Yönetim"],
    summary="Platform istatistikleri",
    responses={200: inline_serializer("PlatformIstatistikleri", {
        "users": serializers.IntegerField(),
        "parents": serializers.IntegerField(),
        "families": serializers.IntegerField(),
        "devices": serializers.IntegerField(),
        "block_events": serializers.IntegerField(),
        "block_events_7d": serializers.IntegerField(),
        "open_contact_requests": serializers.IntegerField(),
        "threat_sources": serializers.IntegerField(),
        "events_by_category": serializers.ListField(child=serializers.DictField()),
    }), **AUTH_ERRORS},
)
class AdminStatsView(APIView):
    """GET /api/admin/stats/ — yönetici paneli özet sayıları."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        from accounts.models import User
        from content.models import ContactRequest

        since = timezone.now() - timedelta(days=7)
        return Response({
            "users": User.objects.count(),
            "parents": User.objects.filter(role=User.Role.PARENT).count(),
            "families": Family.objects.count(),
            "devices": Device.objects.count(),
            "block_events": BlockEvent.objects.count(),
            "block_events_7d": BlockEvent.objects.filter(created_at__gte=since).count(),
            "open_contact_requests": ContactRequest.objects.exclude(status=ContactRequest.Status.RESOLVED).count(),
            "threat_sources": ThreatSource.objects.filter(is_active=True).count(),
            "events_by_category": list(
                BlockEvent.objects.values("category").annotate(count=Count("id")).order_by("-count")
            ),
        })


class BlockedDomainPagination(PageNumberPagination):
    page_size = 50


@extend_schema(
    tags=["Yönetim"],
    summary="Engellenen alan adları",
    description=(
        "Karar motorunun doğrudan engellediği tüm liste kayıtları: resmî kumar alan adı havuzu ve aktif "
        "tehdit kaynakları. Birden fazla kaynakta geçen alan adı tek satırdır; `sources` hangi kaynaklardan "
        "geldiğini gösterir. `?search=` alan adında arar, `?category=` ve `?source=` (kaynak adı) filtreler. "
        "Sayfa başına 50 kayıt."
    ),
    parameters=[
        OpenApiParameter("search", str, description="Alan adında arama (en az 2 karakter)"),
        OpenApiParameter("category", str, description="Kategori (ör. gambling, phishing)"),
        OpenApiParameter("source", str, description="Kaynak adı"),
        OpenApiParameter("page", int, description="Sayfa numarası"),
    ],
    responses={200: inline_serializer("EngellenenAlanAdlari", {
        "count": serializers.IntegerField(),
        "next": serializers.CharField(allow_null=True),
        "previous": serializers.CharField(allow_null=True),
        "page_size": serializers.IntegerField(),
        "sources": serializers.ListField(child=serializers.DictField()),
        "results": serializers.ListField(child=serializers.DictField()),
    }), 400: E400, 429: E429, **AUTH_ERRORS},
)
class BlockedDomainsView(APIView):
    """GET /api/admin/blocked-domains/ — listelerdeki tüm engelli alan adları, aranabilir ve sayfalı."""

    permission_classes = [IsAdminRole]
    throttle_scope = "admin_blocked_domains"
    MIN_SEARCH_LENGTH = 2

    def get(self, request):
        params = request.query_params
        search = params.get("search", "").strip().lower()
        if 0 < len(search) < self.MIN_SEARCH_LENGTH:
            message = f"Arama için en az {self.MIN_SEARCH_LENGTH} karakter girin."
            return Response({"detail": message, "errors": {"search": [message]}}, status=status.HTTP_400_BAD_REQUEST)
        rows, sources = blocked_domain_rows()
        category = params.get("category")
        source_name = params.get("source")
        if search or category or source_name:
            rows = [
                r for r in rows
                if (not search or search in r[0]) and (not category or r[1] == category)
                and (not source_name or source_name in r[2])
            ]

        paginator = BlockedDomainPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        response = paginator.get_paginated_response([
            {"domain": d, "category": c, "category_label": CATEGORY_LABELS.get(c, c), "source": ", ".join(s), "sources": list(s)}
            for d, c, s in page
        ])
        response.data["page_size"] = paginator.page_size
        response.data["sources"] = sources
        return response


_rows_cache: tuple = (None, [], [])


def blocked_domain_rows() -> tuple[list[tuple[str, str, tuple[str, ...]]], list[dict]]:
    """Tekilleştirilmiş engel listesi: (alan adı, kategori, kaynak adları) satırları alan adına göre sıralı,
    ve kaynak başına kayıt sayıları. Birden fazla listede geçen alan adı tek satırdır, tüm kaynakları korunur;
    kategori ada göre ilk kaynaktan gelir (karar motoruyla aynı). Kaynaklar değişmedikçe bellekten döner."""
    global _rows_cache
    groups = []
    official = ThreatSource.objects.filter(name=OFFICIAL_SOURCE_NAME).first()
    if official is None or uses_file_feed(official):
        groups.append((OFFICIAL_SOURCE_NAME, None, official_gambling_domains()))
    for source, entries in ThreatSource.active_sources_with_entries():
        groups.append((source.name, source.updated_at, entries))
    key = tuple((name, updated, len(entries)) for name, updated, entries in groups)
    if _rows_cache[0] == key:
        return _rows_cache[1], _rows_cache[2]

    merged: dict[str, tuple[str, tuple[str, ...]]] = {}
    shared: dict[tuple[str, ...], tuple[str, ...]] = {}  # aynı kaynak birleşimi tek demet nesnesini paylaşır
    for name, _, entries in groups:
        if isinstance(entries, frozenset):  # resmî havuz dosyası: yalnızca alan adları
            entries = [(d, "gambling") for d in entries]
        for domain, category in entries:
            hit = merged.get(domain)
            if hit is None:
                names = (name,)
                merged[domain] = (category, shared.setdefault(names, names))
            elif name not in hit[1]:
                names = hit[1] + (name,)
                merged[domain] = (hit[0], shared.setdefault(names, names))
    rows = [(domain, category, names) for domain, (category, names) in sorted(merged.items())]
    counts: dict[str, int] = {}
    for name, _, entries in groups:
        counts[name] = counts.get(name, 0) + len(entries)
    sources = [{"name": n, "count": c} for n, c in sorted(counts.items())]
    _rows_cache = (key, rows, sources)
    return rows, sources


@extend_schema(
    tags=["Aile ve politika"],
    summary="Engellenen alan adları (salt okunur)",
    description="Yönetim panelindeki listenin ebeveynler için salt okunur hâli; aynı arama, filtre ve sayfalama.",
)
class ParentBlockedDomainsView(BlockedDomainsView):
    """GET /api/blocked-domains/ — giriş yapmış her kullanıcı görebilir, yalnızca okuma."""

    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "head", "options"]
    throttle_scope = "blocked_domains"


# Kullanıcının panelden verip geri alabildiği onaylar. Sözleşme ve aydınlatma kayıtları geri alınamaz
# (bunlar bir rıza değil, bilgilendirme ve sözleşme kanıtıdır).
REVOCABLE_CONSENTS = {ConsentRecord.Kind.PLUS_SUMMARY, ConsentRecord.Kind.MARKETING}


@extend_schema(tags=["Abonelik ve onaylar"])
class ConsentView(APIView):
    """GET /api/consents/ — onay geçmişi. POST {kind, give: true|false} — açık rızayı ver veya geri al."""

    @extend_schema(summary="Onaylarımı listele", responses={200: ConsentSerializer(many=True), **AUTH_ERRORS})
    def get(self, request):
        return Response(ConsentSerializer(request.user.consents.all(), many=True).data)

    @extend_schema(
        summary="Açık rıza ver veya geri al",
        description="Yalnızca `plus_ozet` (Aile Plus günlük özeti) ve `ticari_ileti` değiştirilebilir. "
                    "Günlük özet rızası geri alınınca o ana kadarki özet verileri hemen silinir.",
        request=inline_serializer("OnayIstegi", {"kind": serializers.CharField(), "give": serializers.BooleanField()}),
        responses={200: ConsentSerializer(many=True), 400: E400, **AUTH_ERRORS},
    )
    def post(self, request):
        from accounts.serializers import LEGAL_VERSION

        if not isinstance(request.data, dict):
            raise ValidationError("İstek gövdesi bir JSON nesnesi olmalı.")
        kind = request.data.get("kind")
        give = request.data.get("give", False)
        if not isinstance(give, bool):
            raise ValidationError({"give": ["true veya false olmalı."]})
        if not isinstance(kind, str) or kind not in REVOCABLE_CONSENTS:
            return Response({"detail": "Bu onay panelden değiştirilemez.", "errors": {}}, status=status.HTTP_400_BAD_REQUEST)
        family = family_of(request.user)
        active = request.user.consents.filter(kind=kind, withdrawn_at__isnull=True)
        if give:
            if kind == ConsentRecord.Kind.PLUS_SUMMARY and family.plan != Family.Plan.PLUS:
                return Response({"detail": "Günlük özet yalnızca Aile Plus paketinde vardır.", "errors": {}}, status=status.HTTP_400_BAD_REQUEST)
            if not active.exists():
                ConsentRecord.objects.create(user=request.user, kind=kind, version=LEGAL_VERSION)
        else:
            active.update(withdrawn_at=timezone.now())
            if kind == ConsentRecord.Kind.PLUS_SUMMARY:
                # Rıza geri alınınca işleme durur ve o ana kadar toplanan özet verileri silinir.
                family.daily_stats.all().delete()
        return Response(ConsentSerializer(request.user.consents.all(), many=True).data)


@extend_schema(tags=["Abonelik ve onaylar"])
class SubscriptionCancelView(APIView):
    """Aboneliği panelden iptal et (kaydolduğu kadar kolay). Hizmet ödenmiş dönemin sonuna kadar sürer."""

    @extend_schema(summary="Aboneliği iptal et", request=None, responses={200: FamilySerializer, **AUTH_ERRORS})
    def post(self, request):
        family = family_of(request.user)
        if family.cancel_requested_at is None:
            family.cancel_requested_at = timezone.now()
            family.save(update_fields=["cancel_requested_at"])
        return Response(FamilySerializer(family).data)

    @extend_schema(summary="İptal talebini geri al", request=None, responses={200: FamilySerializer, **AUTH_ERRORS})
    def delete(self, request):
        family = family_of(request.user)
        family.cancel_requested_at = None
        family.save(update_fields=["cancel_requested_at"])
        return Response(FamilySerializer(family).data)


@extend_schema(
    tags=["Günlük özet"],
    summary="Aile Plus günlük özeti",
    description="Seçilen günün (varsayılan: bugün) en çok girilen siteleri, kategori ve cihaz dağılımı, gece kullanımı "
                "ve ilk kez görülen siteler. Yalnızca Aile Plus paketinde ve açık rıza verilmişse döner; aksi hâlde 403.",
    parameters=[OpenApiParameter("day", str, description="YYYY-AA-GG")],
    responses={200: inline_serializer("GunlukOzet", {"day": serializers.CharField(), "top_sites": serializers.ListField()}), **AUTH_ERRORS},
)
class DailySummaryView(APIView):
    def get(self, request):
        from datetime import date

        family = family_of(request.user)
        if family.plan != Family.Plan.PLUS:
            return Response({"detail": "Günlük özet Aile Plus paketinde vardır.", "code": "plan"}, status=status.HTTP_403_FORBIDDEN)
        if not family.daily_summary_enabled:
            return Response(
                {"detail": "Günlük özet için açık rızanız yok veya geri alındı. Hesabım sayfasından yeniden verebilirsiniz.", "code": "consent"},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            day = date.fromisoformat(request.query_params["day"]) if request.query_params.get("day") else timezone.localdate()
        except ValueError:
            return Response({"detail": "Tarih YYYY-AA-GG biçiminde olmalı."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(build_summary(family, day))
