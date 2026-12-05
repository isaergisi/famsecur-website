"""Kumar kaynakları (HaGeZi Gambling, Turk-AdFilter Bahis Kalkanı), liste ayrıştırıcının güvenlik kuralları ve
Türkçe yetişkin/bahis kalıpları."""

from unittest import mock

from django.test import SimpleTestCase

from shield import fetchers
from shield.classifier import analyze_domain
from shield.default_sources import GAMBLING_SOURCES
from shield.fetchers import parse_list, refresh_source
from shield.models import ThreatSource

from .test_api import BaseAPITest

# Turk-AdFilter Bahis Kalkanı dosyasından kısaltılmış gerçek satırlar.
TURK_ADFILTER = r"""! Title: Turk-AdFilter — Bahis/Kumar Kalkanı
! Expires: 1 day
||axbet20.com^
||www.1505bet10.com^
||5201casibom.com^
||partner.superbahisaffiliates*.com^
||bahisanaliz*.com/js_xd/
||casinoportali*.com/wp-content/html-tables/$third-party
||exsvc.nesine.com/*/coupon/MostPlayedCoupons
@@||iddaaorantahmin.com/cm-site/tema/iddaa/js/adsby.js
iddaaorantahmin.com#$#.reklam-alan-tam { position: absolute!important; }
iddaaorantahmin.com##+js(set-constant, canRunAds, true)
nesine.com#$##mod-base { display: none !important; }
bahiskilavuz4.com###widget_455
jukeduke.com,stargamescasinoonline.com##img[height="250"][width="300"]
[$domain=/(^\|.+\.)kuponuna\d+\.top/]###xbetpu
^wp-content/uploads*/betpas
/rombahis-*.
"""


class ListParserTests(SimpleTestCase):
    def test_adblock_list_yields_only_whole_domain_rules(self):
        # Görünüm kuralları (nesine.com#$#...) siteyi engellemez, reklamını gizler; alan adı sayılmamalı.
        self.assertEqual(parse_list(TURK_ADFILTER), {"axbet20.com", "www.1505bet10.com", "5201casibom.com"})

    def test_public_suffix_entries_are_dropped(self):
        # "com.tr" alt alan adı eşleşmesiyle bütün .com.tr sitelerini engellerdi.
        text = "com.tr\ngov.tr\nbet.br\n0.0.0.0 co.uk\nornek.com.tr\nkacak.bet.br\n"
        self.assertEqual(parse_list(text), {"ornek.com.tr", "kacak.bet.br"})

    def test_malformed_url_line_does_not_break_the_list(self):
        self.assertEqual(parse_list("dogru.example\nhttp://[bozuk\n0.0.0.0 https://[x/y\n"), {"dogru.example"})

    def test_hosts_inline_comment_still_works(self):
        self.assertEqual(parse_list("0.0.0.0 hosts-ornek.example # yorum\n"), {"hosts-ornek.example"})

    def test_oversized_download_is_rejected_not_truncated(self):
        class Response:
            def __init__(self, body):
                self.body = body

            def read(self, size):
                return self.body[:size]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        # Adres denetimi (SSRF) test_security.SourceUrlCheckTests'te denenir; burada yalnızca boyut sınırı.
        with mock.patch("shield.fetchers.MAX_BYTES", 10), mock.patch("shield.fetchers.check_source_url"):
            with mock.patch("shield.fetchers._open", return_value=Response(b"ornek.com.tr\n")):
                with self.assertRaisesRegex(ValueError, "sınırını aşıyor"):
                    fetchers._download("https://liste.example/l.txt", timeout=1)
            with mock.patch("shield.fetchers._open", return_value=Response(b"a.example\n")):
                self.assertEqual(fetchers._download("https://liste.example/l.txt", timeout=1), b"a.example\n")


class TurkishPatternTests(SimpleTestCase):
    def assertBlocked(self, domain, category):
        decision = analyze_domain(domain)
        self.assertEqual((decision.action, decision.category), ("block", category), decision.reasons)

    def assertAllowed(self, domain):
        decision = analyze_domain(domain)
        self.assertEqual(decision.action, "allow", decision.reasons)

    def test_turkish_betting_brands_without_bet_word(self):
        self.assertBlocked("5201casibom.com", "gambling")
        self.assertBlocked("meritking3201.com", "gambling")

    def test_turkish_leak_mirrors(self):
        self.assertBlocked("turkifsa31.lat", "adult")
        self.assertBlocked("ifsatube65.lat", "adult")
        # "ifsa" İngilizce adların içinde de geçer; tek başına engellemez.
        self.assertAllowed("secure.aifsabroad.com")
        self.assertAllowed("gifsandthelike.com")

    def test_escort_with_turkish_context(self):
        self.assertBlocked("atasehirescortbayan.com", "adult")
        self.assertBlocked("ankaraescorthot.com", "adult")
        decision = analyze_domain("istanbulescortgirl.org")
        self.assertIn("escort + istanbul", " ".join(decision.reasons))
        # Türkçe bağlam yoksa "escort" belirsiz kalır (araç, traktör, çocuk etkinliği).
        self.assertAllowed("escortkids.mcdonalds.fr")
        self.assertAllowed("suppliers.escorts.co.in")
        self.assertAllowed("fordescort.com")


class GamblingSourceTests(BaseAPITest):
    def test_migration_adds_gambling_sources(self):
        names = {s["name"] for s in GAMBLING_SOURCES}
        sources = ThreatSource.objects.filter(name__in=names)
        self.assertEqual(set(sources.values_list("name", flat=True)), names)
        self.assertTrue(all(
            s.category == "gambling" and s.auto_update and s.is_active
            and s.source_url.startswith("https://raw.githubusercontent.com/")
            for s in sources
        ))

    def test_refresh_turk_adfilter_blocks_rule_domains_only(self):
        source = ThreatSource.objects.get(name="Turk-AdFilter Bahis Kalkanı")
        with mock.patch("shield.fetchers._get", return_value=TURK_ADFILTER.encode()):
            self.assertEqual(refresh_source(source), 3)
        self.assertEqual(source.last_fetch_error, "")

        result = self.client.post("/api/analyze/", {"domain": "m.5201casibom.com"}, format="json").data
        self.assertEqual((result["action"], result["category"], result["source"]), ("block", "gambling", "threat_list"))
        # Yalnızca görünüm kuralında adı geçen site listeden engellenmez.
        result = self.client.post("/api/analyze/", {"domain": "nesine.com"}, format="json").data
        self.assertNotEqual(result["source"], "threat_list")
