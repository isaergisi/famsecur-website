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
        # Aynı alan adı tek satırdır, geldiği tüm kaynaklar korunur.
        self.assertEqual(data["count"], 3)
        self.assertEqual([(r["domain"], r["sources"]) for r in data["results"]], [
            ("ucuncu.example", ["OISD NSFW"]),
            ("www.ikinci-ornek.example", ["StevenBlack Hosts (yetişkin içerik)"]),
            ("yetiskin-ornek.example", ["OISD NSFW", "StevenBlack Hosts (yetişkin içerik)"]),
        ])
        source_filter = {"category": "adult", "source": "StevenBlack Hosts (yetişkin içerik)"}
        self.assertEqual(self.client.get("/api/admin/blocked-domains/", source_filter).data["count"], 2)
        summary = self.client.get("/api/threat-sources/summary/").data
        self.assertEqual(summary["source_total"] - summary["unique_domains"], 1)
        counts = {s["name"]: s["count"] for s in data["sources"]}
        self.assertEqual(counts["OISD NSFW"], 2)

        # Kaynak listesi ve "Şimdi güncelle" yanıtı büyük alan adı metnini taşımaz; tek kayıt isteği taşır.
        listed = next(s for s in self.client.get("/api/threat-sources/").data["results"] if s["id"] == source.id)
        self.assertEqual(listed["domain_count"], 2)
        self.assertNotIn("domains", listed)
        with mock.patch("shield.fetchers._get", return_value=HOSTS.encode()):
            self.assertNotIn("domains", self.client.post(f"/api/threat-sources/{source.id}/refresh/").data)
        self.assertIn("yetiskin-ornek.example", self.client.get(f"/api/threat-sources/{source.id}/").data["domains"])
