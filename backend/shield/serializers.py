import re
from urllib.error import URLError

from rest_framework import serializers

from .classifier import (
    ALL_CATEGORIES,
    CATEGORY_LABELS,
    OFFICIAL_SOURCE_NAME,
    normalize_domain,
    official_gambling_domains,
)
from .fetchers import UnsafeSourceURL, check_source_url
from .models import BlockEntry, BlockEvent, ConsentRecord, Device, Family, Policy, ThreatSource, WhitelistEntry

DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}$")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def clean_domain(value: str) -> str:
    domain = normalize_domain(value)
    if domain.startswith("*."):
        domain = domain[2:]
    if not DOMAIN_RE.match(domain):
        raise serializers.ValidationError("Geçerli bir alan adı girin (ör. ornek.com).")
    return domain


class PolicySerializer(serializers.ModelSerializer):
    enabled_categories = serializers.ListField(child=serializers.ChoiceField(choices=ALL_CATEGORIES))
    category_labels = serializers.SerializerMethodField()

    class Meta:
        model = Policy
        fields = [
            "risk_threshold", "enforcement_mode", "enabled_categories", "retention_days", "ai_auto_block",
            "updated_at", "category_labels",
        ]
        read_only_fields = ["updated_at"]
        extra_kwargs = {
            "risk_threshold": {"error_messages": {
                "min_value": "Risk eşiği en az 30 olmalı; daha düşük değerler masum siteleri engeller.",
                "max_value": "Risk eşiği en fazla 100 olabilir.",
            }},
        }

    def get_category_labels(self, obj) -> dict[str, str]:
        return CATEGORY_LABELS

    def validate_ai_auto_block(self, value):
        if value and self.instance is not None and not self.instance.family.auto_blocks:
            raise serializers.ValidationError(
                "Başlangıç paketinde otomatik engel yoktur. Bu özellik Ebeveyn ve Aile Plus paketlerindedir."
            )
        return value

    def validate_enabled_categories(self, value):
        value = list(dict.fromkeys(value))
        # İş kuralı: oltalama ve zararlı yazılım koruması tüm ailelerde zorunludur.
        missing = [c for c in ("phishing", "malware") if c not in value]
        if missing:
            raise serializers.ValidationError(
                "Oltalama ve zararlı yazılım koruması güvenliğiniz için kapatılamaz."
            )
        return value


class FamilySerializer(serializers.ModelSerializer):
    policy = PolicySerializer(read_only=True)
    device_count = serializers.IntegerField(source="devices.count", read_only=True)
    whitelist_count = serializers.IntegerField(source="whitelist.count", read_only=True)
    blocklist_count = serializers.IntegerField(source="blocklist.count", read_only=True)
    plan_label = serializers.CharField(source="get_plan_display", read_only=True)
    auto_blocks = serializers.BooleanField(read_only=True)
    shows_devices = serializers.BooleanField(read_only=True)
    daily_summary_enabled = serializers.BooleanField(read_only=True)

    class Meta:
        model = Family
        fields = [
            "id", "name", "plan", "plan_label", "billing_period", "cancel_requested_at", "created_at", "policy",
            "device_count", "whitelist_count", "blocklist_count", "auto_blocks", "shows_devices",
            "daily_summary_enabled",
        ]
        read_only_fields = ["id", "plan", "billing_period", "cancel_requested_at", "created_at"]


class DeviceSerializer(serializers.ModelSerializer):
    device_type_label = serializers.CharField(source="get_device_type_display", read_only=True)
    block_count = serializers.IntegerField(source="events.count", read_only=True)

    class Meta:
        model = Device
        fields = [
            "id", "name", "device_type", "device_type_label", "member_name",
            "mac_address", "is_protected", "in_daily_summary", "created_at", "block_count",
        ]
        read_only_fields = ["id", "created_at"]

    def validate_name(self, value):
        family = self.context["family"]
        qs = family.devices.filter(name__iexact=value.strip())
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Bu adla kayıtlı bir cihazınız zaten var.")
        return value.strip()

    def validate_mac_address(self, value):
        if value and not MAC_RE.match(value):
            raise serializers.ValidationError("MAC adresi AA:BB:CC:DD:EE:FF biçiminde olmalı.")
        return value.upper().replace("-", ":")


class WhitelistEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = WhitelistEntry
        fields = ["id", "domain", "note", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_domain(self, value):
        domain = clean_domain(value)
        family = self.context["family"]
        qs = family.whitelist.filter(domain=domain)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Bu alan adı zaten beyaz listede.")
        return domain


class BlockEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = BlockEntry
        fields = ["id", "domain", "note", "created_at"]
        read_only_fields = ["id", "created_at"]

    def validate_domain(self, value):
        domain = clean_domain(value)
        family = self.context["family"]
        qs = family.blocklist.filter(domain=domain)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Bu alan adı zaten engel listenizde.")
        if family.whitelist.filter(domain=domain).exists():
            raise serializers.ValidationError("Bu alan adı beyaz listenizde. Önce beyaz listeden çıkarın.")
        return domain


class ConsentSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = ConsentRecord
        fields = ["id", "kind", "kind_label", "version", "accepted_at", "withdrawn_at"]
        read_only_fields = fields


class BlockEventSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(source="device.name", read_only=True, default=None)
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    action_label = serializers.CharField(source="get_action_display", read_only=True)

    class Meta:
        model = BlockEvent
        fields = [
            "id", "domain", "category", "category_label", "action", "action_label", "score", "reasons",
            "enforcement_mode", "device", "device_name", "created_at",
        ]
        read_only_fields = fields


class CheckDomainSerializer(serializers.Serializer):
    domain = serializers.CharField(max_length=2048)
    device = serializers.IntegerField(required=False, allow_null=True)

    def validate_domain(self, value):
        return clean_domain(value)

    def validate_device(self, value):
        if value is None:
            return None
        try:
            return self.context["family"].devices.get(pk=value)
        except Device.DoesNotExist:
            raise serializers.ValidationError("Seçilen cihaz bu aileye ait değil.")


class PublicAnalyzeSerializer(serializers.Serializer):
    domain = serializers.CharField(max_length=2048)

    def validate_domain(self, value):
        return clean_domain(value)


class ThreatSourceSerializer(serializers.ModelSerializer):
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    domain_count = serializers.SerializerMethodField()

    class Meta:
        model = ThreatSource
        fields = [
            "id", "name", "category", "category_label", "description", "source_url",
            "domains", "domain_count", "is_active", "updated_at",
            "auto_update", "last_fetched_at", "last_fetch_count", "last_fetch_error",
        ]
        read_only_fields = ["id", "updated_at", "last_fetched_at", "last_fetch_count", "last_fetch_error"]

    def get_domain_count(self, obj) -> int:
        count = obj.domain_count()
        if obj.name == OFFICIAL_SOURCE_NAME and not obj.domains.strip():
            # Resmî havuzun alan adları veritabanında değil, sürümlenmiş dosyada tutulur.
            count += len(official_gambling_domains())
        return count

    def validate_source_url(self, value):
        """İndirmede uygulanan güvenlik denetiminin aynısı (bkz. fetchers.check_source_url); boş adres geçerlidir."""
        if not value:
            return value
        try:
            check_source_url(value)
        except UnsafeSourceURL as exc:
            raise serializers.ValidationError(str(exc))
        except URLError:
            pass  # sunucu adı şu an çözülemiyor (ör. internet yok); indirme sırasında yeniden denetlenir
        return value

    def validate_domains(self, value):
        cleaned, invalid = [], []
        for line in value.splitlines():
            parts = line.split()
            if not parts:
                continue
            try:
                domain = clean_domain(parts[0])
                if len(parts) > 2 or (len(parts) == 2 and parts[1].lower() not in CATEGORY_LABELS):
                    raise serializers.ValidationError("Geçersiz kategori.")
            except serializers.ValidationError:
                invalid.append(line.strip())
                continue
            # İsteğe bağlı kayda özel kategori: "ornek-bahis.com gambling"
            cleaned.append(f"{domain} {parts[1].lower()}" if len(parts) == 2 else domain)
        if invalid:
            raise serializers.ValidationError(f"Geçersiz alan adları: {', '.join(invalid[:5])}")
        return "\n".join(dict.fromkeys(cleaned))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        user = self.context["request"].user
        if not (user.is_authenticated and user.is_admin) or self.context.get("view_action") != "retrieve":
            # Alan adı listesi yalnızca yöneticilere ve tek kayıt isteğinde (GET /threat-sources/<id>/) gösterilir.
            # Yetişkin içerik listeleri yüz binlerce satır olduğundan liste, kaydetme ve "Şimdi güncelle"
            # yanıtlarına eklenmez (hepsi "Engellenen alan adları" sayfasında görünür).
            data.pop("domains")
        if not (user.is_authenticated and user.is_admin):
            # Teknik hata ayrıntıları yalnızca yöneticiye gösterilir.
            data.pop("last_fetch_error")
        return data
