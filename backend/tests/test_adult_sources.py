from unittest import mock

from accounts.models import User
from shield.default_sources import ADULT_SOURCES
from shield.fetchers import parse_list, refresh_source
from shield.models import ThreatSource

from .test_api import BaseAPITest

HOSTS = """# Title: StevenBlack/hosts extension porn
127.0.0.1 localhost
::1 localhost
0.0.0.0 0.0.0.0
0.0.0.0 Yetiskin-Ornek.example   # yorum
0.0.0.0 www.ikinci-ornek.example
"""


class AdultSourceTests(BaseAPITest):
    def setUp(self):
        super().setUp()
        User.objects.create_user("admin@example.com", "Guclu.Sifre123", role=User.Role.ADMIN)

    def test_migration_adds_adult_sources(self):
        sources = ThreatSource.objects.filter(category="adult")
        self.assertEqual(set(sources.values_list("name", flat=True)), {s["name"] for s in ADULT_SOURCES})
        self.assertTrue(all(s.auto_update and s.is_active and s.source_url.startswith("https://") for s in sources))

    def test_parse_list_reads_hosts_plain_wildcard_and_url_lines(self):
        self.assertEqual(parse_list(HOSTS), {"yetiskin-ornek.example", "www.ikinci-ornek.example"})
        plain = "# yorum\n! adblock yorumu\nduz-liste.example\n*.joker.example\nhttps://Url-Ornek.example/yol\nhatali\n"
        self.assertEqual(parse_list(plain), {"duz-liste.example", "joker.example", "url-ornek.example"})

    def test_refresh_adult_source_blocks_subdomains_and_lists_in_admin(self):
        source = ThreatSource.objects.get(name="StevenBlack Hosts (yetişkin içerik)")
        with mock.patch("shield.fetchers._get", return_value=HOSTS.encode()):
            self.assertEqual(refresh_source(source), 2)
        other = ThreatSource.objects.get(name="OISD NSFW")
        with mock.patch("shield.fetchers._get", return_value=b"ucuncu.example\nyetiskin-ornek.example\n"):
            self.assertEqual(refresh_source(other), 2)

        result = self.client.post("/api/analyze/", {"domain": "cdn.yetiskin-ornek.example"}, format="json").data
        self.assertEqual((result["action"], result["category"]), ("block", "adult"))

        self.login_as("admin@example.com")
        data = self.client.get("/api/admin/blocked-domains/", {"category": "adult"}).data
        # Kaynaklar ada göre sıralı: önce OISD, sonra StevenBlack; aynı alan adı her kaynağında görünür.
        self.assertEqual(data["count"], 4)
        self.assertEqual([(r["domain"], r["source"]) for r in data["results"]], [
            ("ucuncu.example", "OISD NSFW"), ("yetiskin-ornek.example", "OISD NSFW"),
            ("www.ikinci-ornek.example", "StevenBlack Hosts (yetişkin içerik)"),
            ("yetiskin-ornek.example", "StevenBlack Hosts (yetişkin içerik)"),
        ])
        counts = {s["name"]: s["count"] for s in data["sources"]}
        self.assertEqual(counts["OISD NSFW"], 2)

        # Kaynak listesi ve "Şimdi güncelle" yanıtı büyük alan adı metnini taşımaz; tek kayıt isteği taşır.
        listed = next(s for s in self.client.get("/api/threat-sources/").data["results"] if s["id"] == source.id)
        self.assertEqual(listed["domain_count"], 2)
        self.assertNotIn("domains", listed)
        with mock.patch("shield.fetchers._get", return_value=HOSTS.encode()):
            self.assertNotIn("domains", self.client.post(f"/api/threat-sources/{source.id}/refresh/").data)
        self.assertIn("yetiskin-ornek.example", self.client.get(f"/api/threat-sources/{source.id}/").data["domains"])

    def test_blocked_domains_pagination_spans_sources(self):
        from shield.views import _ChainedRows

        rows = _ChainedRows([("A", [("a1", "adult"), ("a2", "adult")]), ("B", [("b1", "adult")]), ("C", [("c1", "drugs")])])
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[1:3], [("a2", "adult", "A"), ("b1", "adult", "B")])
        self.assertEqual(rows[3:50], [("c1", "drugs", "C")])
        self.assertEqual(rows[10:20], [])
