from django.db import migrations

# shield/default_sources.py'deki kumar listesinin bu migration anındaki kopyası (migration'lar uygulama koduna bağlı
# olmamalı).
GAMBLING_SOURCES = [
    {
        "name": "HaGeZi Gambling",
        "category": "gambling",
        "description": "HaGeZi DNS engel listelerinin kumar alt listesi, tam sürüm (~690 bin alan adı). Günde "
                       "birkaç kez güncellenir; Türk bahis sitelerinin numaralı aynalarını (jojobet, matbet, "
                       "grandpashabet, casibom vb.) izler. Lisans: GPL-3.0.",
        "source_url": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/gambling-onlydomains.txt",
    },
    {
        "name": "Turk-AdFilter Bahis Kalkanı",
        "category": "gambling",
        "description": "Türkiye'ye yönelik yasa dışı bahis ve kumar sitelerini hedefleyen yerli liste (Ömer Duran, "
                       "her gün güncellenir). Reklam engelleyici biçimindedir; yalnızca alan adının tamamını "
                       "engelleyen \"||alan-adi.com^\" kuralları alınır. Lisans: GPL-3.0.",
        "source_url": "https://raw.githubusercontent.com/omerdduran/turk-adfilter/main/turk-adfilter-bahis.txt",
    },
]


def add_sources(apps, schema_editor):
    """Kaynaklar boş eklenir; alan adları ilk güncellemede adresten indirilir."""
    ThreatSource = apps.get_model("shield", "ThreatSource")
    for data in GAMBLING_SOURCES:
        ThreatSource.objects.get_or_create(name=data["name"], defaults={**data, "auto_update": True, "is_active": True})


def remove_sources(apps, schema_editor):
    ThreatSource = apps.get_model("shield", "ThreatSource")
    ThreatSource.objects.filter(name__in=[d["name"] for d in GAMBLING_SOURCES]).delete()


class Migration(migrations.Migration):
    dependencies = [("shield", "0009_yetiskin_icerik_kaynaklari")]

    operations = [migrations.RunPython(add_sources, remove_sources)]
