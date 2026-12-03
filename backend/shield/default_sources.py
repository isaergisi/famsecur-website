"""Varsayılan "Yetişkin içerik" kaynakları.

Hepsi açık lisanslı, düzenli güncellenen ve GitHub üzerinden düz metin olarak yayımlanan listelerdir;
fetchers.parse_list hem yalın alan adı hem de hosts ("0.0.0.0 alan-adi.com") biçimini okur.
Alan adları depoya kopyalanmaz, kurulumda kaynak adresinden indirilir (python manage.py refresh_sources
veya sunucu açıldıktan bir dakika sonra arka plandaki günlük güncelleme).

Aralık 2026 ölçümü: dört liste toplam ~1,13 milyon tekil alan adı; reddit, x/twitter, tumblr, imgur,
discord, youtube, blogspot gibi genel siteler hiçbirinde ana alan adı olarak yer almıyor.

Migration 0009 bu listenin o anki kopyasını içerir; burada yapılan değişiklik yeni bir migration gerektirir.
"""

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
