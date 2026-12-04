"""Tehdit kaynaklarını kaynak adresinden (source_url) otomatik günceller.

Desteklenen adresler:
- USOM / Siber Güvenlik Başkanlığı (usom.gov.tr, siberguvenlik.gov.tr): resmî
  API'den kaynağın kategorisine uyan kayıtlar alınır, eski kayıtlara eklenir.
- Diğer her adres: düz metin liste (satır başına bir alan adı, "0.0.0.0 alan-adi.com"
  biçiminde hosts dosyası, URL veya AdGuard/uBlock "||alan-adi.com^" kuralı) ya da XML sicil
  (ör. Polonya Maliye Bakanlığı kumar sicili, <AdresDomeny> etiketleri). Gelen liste eskisinin yerine geçer.

Çekme başarısız olursa eski liste olduğu gibi korunur, hata kaynağa yazılır.
"""

import io
import json
import re
import socket
import ssl
import tarfile
import time
from datetime import timedelta
from functools import lru_cache
from urllib.parse import urlencode, urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import tldextract
from django.utils import timezone

from .classifier import OFFICIAL_SOURCE_NAME, normalize_domain

USOM_API = "https://siberguvenlik.gov.tr/api/address/index"
USOM_HOSTS = {"usom.gov.tr", "www.usom.gov.tr", "siberguvenlik.gov.tr", "www.siberguvenlik.gov.tr"}
USOM_CODES = {"phishing": {"PH", "BP"}, "malware": {"MD", "MU", "MC"}}
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
# UT1 (Toulouse Capitole Üniversitesi) kara listeleri: kategori başına tar.gz, içinde "<kategori>/domains".
# UT1'in yetişkin arşivi milyonlarca kayıt içerdiği için burada alınmaz (bellekte tek başına gigabaytlarca yer tutar). Yetişkin içerik
# kategorisi daha derli toplu açık listelerden beslenir (bkz. shield/default_sources.py).
UT1_HOSTS = {"dsi.ut-capitole.fr", "dsi.univ-tlse1.fr"}
UT1_DOWNLOAD = "https://dsi.ut-capitole.fr/blacklists/download/{name}.tar.gz"
UT1_CATEGORIES = {"gambling": "gambling", "drogue": "drugs", "phishing": "phishing", "malware": "malware"}
XML_DOMAIN_RE = re.compile(r"<AdresDomeny>\s*([^<\s]+)\s*</AdresDomeny>", re.IGNORECASE)
# Reklam engelleyici listelerinde DNS'e karşılık gelen tek kural: alan adının tamamını engelleyen "||alan-adi.com^".
ADBLOCK_DOMAIN_RE = re.compile(r"^\|\|([a-z0-9.-]+)\^$")
MAX_BYTES = 50 * 1024 * 1024
# Resmî kumar sicili ~60.000 kayıtlık büyük bir XML; yavaş yanıt verebilir.
DEFAULT_TIMEOUT = 180
RETRY_DELAY = 5


def hostname(address: str) -> str:
    address = address.strip()
    parsed = urlparse(address if "://" in address else "//" + address)
    return normalize_domain(parsed.hostname or "")


def _ssl_context():
    # Windows'ta Python'un sertifika deposu eksik olabildiğinden varsa certifi paketi kullanılır.
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _download(url: str, timeout: int) -> bytes:
    request = Request(url, headers={"User-Agent": "FamSecur/1.0", "Accept": "*/*"})
    with urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        # Yarıda kesilen bir liste son satırı bozuk okur (ör. "ornek.com.tr" → "ornek.co"); hiç almamak daha güvenli.
        raise ValueError(f"Liste {MAX_BYTES // (1024 * 1024)} MB sınırını aşıyor; liste değiştirilmedi.")
    return data


def _get(url: str, timeout: int) -> bytes:
    """İndirir; zaman aşımı veya bağlantı hatasında bir kez daha dener (HTTP hata kodlarında denemez).
    Hata olursa denenen adres hataya eklenir, panelde gösterilir."""
    try:
        try:
            return _download(url, timeout)
        except HTTPError:
            raise
        except (URLError, TimeoutError, socket.timeout, ConnectionError):
            time.sleep(RETRY_DELAY)
            return _download(url, timeout)
    except Exception as exc:
        exc.famsecur_url = url
        raise



def fetch_usom(category: str, days: int = 30, max_criticality: int = 4, timeout: int = DEFAULT_TIMEOUT) -> set[str]:
    """USOM API'sinden kategoriye uyan kayıtların alan adlarını sayfa sayfa okur."""
    codes = USOM_CODES.get(category)
    if not codes:
        raise ValueError("USOM yalnızca oltalama (phishing) ve zararlı yazılım (malware) kategorileri yayımlar.")
    since = (timezone.now() - timedelta(days=days)).date().isoformat()
    found = set()
    for address_type in ("domain", "url"):
        page = 1
        while True:
            query = urlencode({"type": address_type, "per-page": 9999, "page": page, "date_gte": since})
            payload = json.loads(_get(f"{USOM_API}?{query}", timeout).decode("utf-8"))
            for item in payload.get("models") or []:
                level = item.get("criticality_level")
                if str(item.get("desc", "")) not in codes or not isinstance(level, int) or level > max_criticality:
                    continue
                domain = hostname(str(item.get("url", "")))
                if DOMAIN_RE.match(domain) and not is_public_suffix(domain):
                    found.add(domain)
            if page >= int(payload.get("pageCount") or 0):
                break
            page += 1
    return found


def _is_page_rule(line: str) -> bool:
    """Reklam engelleyici (AdGuard/uBlock) listesinde DNS karşılığı olmayan bir kural mı?

    Bilinçli olarak atlananlar:
    - "@@" istisnaları (izin verir, engellemez),
    - "##", "#$#", "#@#", "$$" gibi görünüm/betik kuralları: adı geçen siteyi engellemez, o sitedeki reklamı
      gizler. Ör. "nesine.com#$#.modal { ... }" alan adı sayılsaydı reklamı temizlenen haber ve spor siteleri
      de engellenirdi,
    - "|", "/", "^" ile başlayan adres/yol kuralları ve "[$domain=...]" gibi seçenekli kurallar.
    "*", yol veya seçenek ("$third-party") taşıyan "||" kuralları da ADBLOCK_DOMAIN_RE'ye uymadığı için atlanır:
    DNS tek bir alan adına karar verir, genişletilmeye çalışılırsa ilgisiz siteler yakalanır.
    """
    if line.startswith(("@@", "[", "|", "/", "^")):
        return True
    head = line.split(None, 1)[0]
    return "#" in head or "$$" in head


@lru_cache(maxsize=1)
def _suffix_extractor():
    # Paketle gelen Public Suffix List anlık görüntüsü (internetten indirilmez); yalnızca ICANN sonekleri.
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=False)


def is_public_suffix(domain: str) -> bool:
    """"com.tr", "gov.tr", "co.uk" gibi bir sonek mi? Böyle bir kayıt alt alan adı eşleşmesiyle o uzantıdaki
    bütün siteleri engellerdi; bozuk ya da hatalı güncellenen bir listede bile kabul edilmez."""
    return not _suffix_extractor()(domain).domain


def parse_list(text: str) -> set[str]:
    """Düz metin, hosts dosyası ("0.0.0.0 alan-adi.com"), reklam engelleyici listesi ("||alan-adi.com^")
    veya XML sicilden alan adlarını çıkarır.

    Yetişkin içerik listeleri bir milyona yakın satır içerdiğinden yalın alan adı satırları URL
    ayrıştırıcısına sokulmadan işlenir; yalnızca "/" veya ":" içeren değerler URL olarak çözülür.
    """
    xml_domains = XML_DOMAIN_RE.findall(text)
    if xml_domains:
        candidates = xml_domains
    else:
        candidates = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith(("!", ";", "#")):
                continue
            if line.startswith("||"):
                rule = ADBLOCK_DOMAIN_RE.match(line.lower())
                if rule:
                    candidates.append(rule.group(1))
                continue
            if _is_page_rule(line):
                continue
            parts = line.split("#", 1)[0].split()
            if parts:
                # hosts satırında alan adı son sütundadır; yalın listede tek sütun vardır.
                candidates.append(parts[-1])
    domains = set()
    match = DOMAIN_RE.match
    for value in candidates:
        if "/" in value or ":" in value:
            try:
                domain = hostname(value)
            except ValueError:  # ör. "http://[bozuk" gibi çözülemeyen adres; tek satır tüm listeyi düşürmesin
                continue
        else:
            domain = value.strip().lower().rstrip(".")
        if domain.startswith("*."):
            domain = domain[2:]
        if match(domain) and not is_public_suffix(domain):
            domains.add(domain)
    return domains


def fetch_ut1(timeout: int = DEFAULT_TIMEOUT) -> dict[str, str]:
    """UT1 listelerini indirir; alan adı → FamSecur kategorisi döndürür."""
    found: dict[str, str] = {}
    for name, category in UT1_CATEGORIES.items():
        data = _get(UT1_DOWNLOAD.format(name=name), timeout)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            member = next((m for m in archive.getmembers() if m.isfile() and m.name.endswith("/domains")), None)
            if member is None:
                raise ValueError(f"UT1 '{name}' arşivinde domains dosyası yok.")
            text = archive.extractfile(member).read().decode("utf-8", errors="replace")
        for domain in parse_list(text):
            found.setdefault(domain, category)
    return found


def explain_error(exc: Exception) -> str:
    """Hatayı panelde gösterilecek anlaşılır Türkçe bir cümleye çevirir (teknik ayrıntı parantez içinde)."""
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, HTTPError):
        text = f"Sunucu isteği reddetti (HTTP {exc.code})."
    elif isinstance(reason, ssl.SSLCertVerificationError) or isinstance(exc, ssl.SSLError):
        text = "Sitenin SSL sertifikası doğrulanamadı. Python'un sertifika deposu eksik olabilir: pip install -r requirements.txt"
    elif isinstance(reason, (socket.timeout, TimeoutError)) or isinstance(exc, (socket.timeout, TimeoutError)):
        text = "Sunucu zamanında yanıt vermedi (iki deneme de zaman aşımına uğradı). Biraz sonra tekrar deneyin."
    elif isinstance(exc, URLError):
        text = "Sunucuya bağlanılamadı (internet bağlantısı, güvenlik duvarı veya site erişilemez)."
    elif isinstance(exc, ValueError):
        return str(exc)
    else:
        text = "Beklenmeyen hata."
    url = getattr(exc, "famsecur_url", None)
    tried = f" Denenen adres: {url}" if url else ""
    return f"{text} ({type(exc).__name__}: {reason}).{tried}"[:500]


def refresh_source(source, timeout: int = DEFAULT_TIMEOUT) -> int:
    """Kaynağı adresinden günceller; gelen alan adı sayısını döndürür. Hata olursa eski liste korunur."""
    try:
        if not source.source_url:
            raise ValueError("Kaynak adresi (URL) girilmemiş.")
        if urlparse(source.source_url).hostname in UT1_HOSTS:
            # Kayıt bazlı kategori: "alan-adi.com gambling"
            entries = fetch_ut1(timeout=timeout)
            if not entries:
                raise ValueError("UT1 listelerinden alan adı gelmedi; liste değiştirilmedi.")
            fetched = set(entries)
            lines = [f"{domain} {category}" for domain, category in sorted(entries.items())]
        elif urlparse(source.source_url).hostname in USOM_HOSTS:
            fetched = fetch_usom(source.category, timeout=timeout)
            existing = source.domains.splitlines()
            known = {line.split()[0].lower() for line in existing if line.strip()}
            lines = [line for line in existing if line.strip()] + sorted(fetched - known)
        else:
            url = source.source_url
            parsed = urlparse(url)
            if parsed.hostname in ("hazard.mf.gov.pl", "www.hazard.mf.gov.pl") and parsed.path in ("", "/"):
                # Sitenin ana sayfası verilmişse sicilin indirme adresi kullanılır.
                url = "https://hazard.mf.gov.pl/api/Register"
            text = _get(url, timeout).decode("utf-8", errors="replace")
            if text.lstrip()[:200].lower().startswith(("<!doctype html", "<html")):
                raise ValueError(
                    "Adres bir web sayfası döndürdü, alan adı listesi değil. Kaynak adresine listenin kendisini "
                    "yazın (resmî kumar havuzu için: https://hazard.mf.gov.pl/api/Register)."
                )
            fetched = parse_list(text)
            if not fetched:
                raise ValueError("Adresten okunabilir alan adı gelmedi; liste değiştirilmedi.")
            lines = sorted(fetched)
    except Exception as exc:  # ağ, zaman aşımı, biçim hatası: eski liste kalır
        source.last_fetch_error = explain_error(exc)
        source.save(update_fields=["last_fetch_error"])
        raise
    source.domains = "\n".join(lines)
    source.last_fetched_at = timezone.now()
    source.last_fetch_count = len(fetched)
    source.last_fetch_error = ""
    source.save(update_fields=["domains", "last_fetched_at", "last_fetch_count", "last_fetch_error", "updated_at"])
    return len(fetched)


def uses_file_feed(source) -> bool:
    """Resmî havuz kaynağı henüz adresinden güncellenmediyse alan adları sürümlenmiş dosyadan gelir."""
    return source.name == OFFICIAL_SOURCE_NAME and not source.domains.strip()
