from django.db import migrations

# shield/default_sources.py'deki listenin bu migration anındaki kopyası (migration'lar uygulama koduna bağlı olmamalı).
ADULT_SOURCES = [
    {
        "name": "Block List Project (yetişkin içerik)",
        "category": "adult",
        "description": "Block List Project'in yetişkin içerik listesi; yaklaşık 950 bin alan adıyla en kapsamlı açık "
                       "liste. Lisans: Unlicense (kamu malı).",
        "source_url": "https://raw.githubusercontent.com/blocklistproject/Lists/master/alt-version/porn-nl.txt",
    },
    {
        "name": "HaGeZi NSFW",
        "category": "adult",
        "description": "HaGeZi DNS engel listelerinin yetişkin içerik alt listesi (~100 bin alan adı); yanlış "
                       "pozitiflere karşı elle denetlenir, sık güncellenir. Lisans: GPL-3.0.",
        "source_url": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/nsfw-onlydomains.txt",
    },
    {
        "name": "OISD NSFW",
        "category": "adult",
        "description": "oisd.nl'nin yetişkin içerik listesi (~430 bin alan adı); her gün güncellenir, "
                       "\"engelle, bozma\" ilkesiyle derlenir. Lisans: GPL-3.0.",
        "source_url": "https://raw.githubusercontent.com/sjhgvr/oisd/main/domainswild2_nsfw.txt",
    },
    {
        "name": "StevenBlack Hosts (yetişkin içerik)",
        "category": "adult",
        "description": "StevenBlack birleşik hosts projesinin yetişkin içerik eklentisi (~77 bin alan adı, hosts "
                       "biçiminde). Lisans: MIT.",
        "source_url": "https://raw.githubusercontent.com/StevenBlack/hosts/master/alternates/porn-only/hosts",
    },
]


def add_sources(apps, schema_editor):
    """Kaynaklar boş eklenir; alan adları ilk güncellemede adresten indirilir."""
    ThreatSource = apps.get_model("shield", "ThreatSource")
    for data in ADULT_SOURCES:
        ThreatSource.objects.get_or_create(name=data["name"], defaults={**data, "auto_update": True, "is_active": True})


def remove_sources(apps, schema_editor):
    ThreatSource = apps.get_model("shield", "ThreatSource")
    ThreatSource.objects.filter(name__in=[d["name"] for d in ADULT_SOURCES]).delete()


class Migration(migrations.Migration):
    dependencies = [("shield", "0008_uc_paket_onaylar_ozet")]

    operations = [migrations.RunPython(add_sources, remove_sources)]
