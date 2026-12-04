"""Varsayılan açık engel listeleri: "Yetişkin içerik" ve "Kumar / bahis" kaynakları.

Hepsi açık lisanslı, düzenli güncellenen ve GitHub üzerinden düz metin olarak yayımlanan listelerdir;
fetchers.parse_list yalın alan adı, hosts ("0.0.0.0 alan-adi.com") ve reklam engelleyici ("||alan-adi.com^")
biçimlerini okur. Alan adları depoya kopyalanmaz, kurulumda kaynak adresinden indirilir (python manage.py
refresh_sources veya sunucu açıldıktan bir dakika sonra arka plandaki günlük güncelleme).

Yetişkin içerik, Aralık 2026 ölçümü: üç liste tekilleştirilince ~520 bin benzersiz alan adı (~74 bini birden fazla
listede). reddit, x/twitter, tumblr, imgur, discord, youtube, blogspot gibi genel siteler hiçbirinde ana
alan adı olarak yer almıyor. Block List Project'in ~950 binlik listesi bilinçli olarak eklenmedi:
Temmuz 2026'dan beri güncellenmiyor, getirdiği ~600 bin ek kaydı başka hiçbir liste doğrulamıyor ve
anahtar kelimeyle derlendiği için Türkçe meşru siteleri de içeriyor ("gay" geçtiği için 400'ü aşkın
"gayrimenkul" emlak sitesi, bir k12.tr okul sitesi). Türkçe yetişkin sitelerdeki boşluk listeyle değil
classifier'daki Türkçe kalıplarla (turkifsa, ifsa, escort + şehir/bayan) kapatılır.

Kumar / bahis, Aralık 2026 ölçümü: Türk yasa dışı bahis siteleri numaralı aynalarla sürekli adres değiştirir
(jojobet1100009.com, 10001bets10.com). HaGeZi'nin tam listesi ~687 bin alan adıyla bu aynaları günde birkaç kez
izler (~19 bin kayıt bilinen Türk bahis markalarına ait); orta ve mini sürümleri yalnızca popüler site
listelerinde görünen alan adlarını içerdiği için bu aynaların çoğunu kaçırır. Turk-AdFilter Bahis Kalkanı
Türkiye'ye özgü küçük bir tamamlayıcıdır. Yasal bayiler (nesine, bilyoner, misli, oley, tuttur) da HaGeZi'de
yer alır; aile korumasında kumar kategorisinin tamamı engellenir, isteyen ebeveyn beyaz listeyle açar.
Eklenmeyen adaylar ve gerekçeleri README'deki "Tehdit kaynaklarını otomatik güncellemek" bölümündedir.

Migration 0009 yetişkin, 0010 kumar listesinin o anki kopyasını içerir; burada yapılan değişiklik yeni bir
migration gerektirir.
"""

ADULT_SOURCES = [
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
