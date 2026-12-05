"""Tehdit kaynaklarını kaynak adresinden (source_url) otomatik günceller.

Desteklenen adresler:
- USOM / Siber Güvenlik Başkanlığı (usom.gov.tr, siberguvenlik.gov.tr): resmî
  API'den kaynağın kategorisine uyan kayıtlar alınır, eski kayıtlara eklenir.
- Diğer her adres: düz metin liste (satır başına bir alan adı, "0.0.0.0 alan-adi.com"
  biçiminde hosts dosyası, URL veya AdGuard/uBlock "||alan-adi.com^" kuralı) ya da XML sicil
  (ör. Polonya Maliye Bakanlığı kumar sicili, <AdresDomeny> etiketleri). Gelen liste eskisinin yerine geçer.

Çekme başarısız olursa eski liste olduğu gibi korunur, hata kaynağa yazılır.

Sunucu tarafı istek sahteciliğine (SSRF) karşı her indirme (bkz. check_source_url):
- yalnızca https ve varsayılan bağlantı noktasıyla (443) yapılır; adreste kullanıcı bilgisi ve sunucu
  kısmında %, \\, @ olamaz, bağlantı denetlenen sunucu adıyla kurulur,
- yalnızca izin listesindeki sunuculara gider (varsayılan kaynaklar, USOM, UT1, resmî kumar sicili ve
  FAMSECUR_SOURCE_EXTRA_HOSTS ile eklenenler),
- sunucunun adı bağlanmadan önce çözülür; adreslerden biri bile iç ağ, loopback, link-local, multicast,
  ayrılmış ya da genel olmayan bir adresse istek gönderilmez,
- bağlantı doğrulanan adrese sabitlenir (DNS rebinding'e karşı) ve her yönlendirmede (en fazla
  MAX_REDIRECTS) aynı denetim baştan yapılır.
Reddedilen istekler UnsafeSourceURL (ValueError) fırlatır; mesajda çözülen iç adres gösterilmez.
"""

import http.client
import io
import ipaddress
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
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPRedirectHandler,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
    UnknownHandler,
)

import tldextract
from django.conf import settings
from django.utils import timezone

from .classifier import OFFICIAL_SOURCE_NAME, normalize_domain
from .default_sources import ADULT_SOURCES, GAMBLING_SOURCES

USOM_API = "https://siberguvenlik.gov.tr/api/address/index"
USOM_HOSTS = {"usom.gov.tr", "www.usom.gov.tr", "siberguvenlik.gov.tr", "www.siberguvenlik.gov.tr"}
USOM_CODES = {"phishing": {"PH", "BP"}, "malware": {"MD", "MU", "MC"}}
# Sunucunun bildirdiği sayfa sayısı bu sınırı aşarsa güncelleme durur (sayfa başına 9999 kayıt istenir; 30 günlük
# kayıtlar birkaç sayfadır). Bozuk ya da ele geçirilmiş bir yanıt sınırsız istek döngüsüne sokamasın.
USOM_MAX_PAGES = 200
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
# UT1 (Toulouse Capitole Üniversitesi) kara listeleri: kategori başına tar.gz, içinde "<kategori>/domains".
# UT1'in yetişkin arşivi milyonlarca kayıt içerdiği için burada alınmaz (bellekte tek başına gigabaytlarca yer tutar). Yetişkin içerik
# kategorisi daha derli toplu açık listelerden beslenir (bkz. shield/default_sources.py).
UT1_HOSTS = {"dsi.ut-capitole.fr", "dsi.univ-tlse1.fr"}
UT1_DOWNLOAD = "https://dsi.ut-capitole.fr/blacklists/download/{name}.tar.gz"
UT1_CATEGORIES = {"gambling": "gambling", "drogue": "drugs", "phishing": "phishing", "malware": "malware"}
# Polonya Maliye Bakanlığı resmî kumar sicili.
HAZARD_HOSTS = {"hazard.mf.gov.pl", "www.hazard.mf.gov.pl"}
HAZARD_REGISTER = "https://hazard.mf.gov.pl/api/Register"
# İndirmeye izin verilen sunucular; ek sunucular FAMSECUR_SOURCE_EXTRA_HOSTS ile eklenir (bkz. allowed_source_hosts).
DEFAULT_SOURCE_HOSTS = frozenset(
    {urlparse(source["source_url"]).hostname for source in ADULT_SOURCES + GAMBLING_SOURCES}
    | USOM_HOSTS | UT1_HOSTS | HAZARD_HOSTS
)
MAX_REDIRECTS = 5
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


class UnsafeSourceURL(ValueError):
    """Güvenlik nedeniyle istek gönderilmeyen kaynak adresi. Mesajı panelde olduğu gibi gösterilir."""


def allowed_source_hosts() -> set[str]:
    return set(DEFAULT_SOURCE_HOSTS) | {
        host.strip().lower().rstrip(".") for host in settings.FAMSECUR_SOURCE_EXTRA_HOSTS if host.strip()
    }


def _is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # IPv6 bölge kimliği (fe80::1%eth0) atılır
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped  # ::ffff:10.0.0.5 → 10.0.0.5
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
        or ip.is_unspecified
        # 100.64.0.0/10 (paylaşılan adres alanı; bazı bulutlarda meta veri servisi) gibi yukarıdakilere
        # girmeyen ama internette yönlendirilmeyen bloklar da reddedilir.
        or not ip.is_global
    )


def public_addresses(host: str, port: int = 443) -> list[str]:
    """Sunucunun adını çözer; çözülen adreslerin hepsi genel (internette yönlendirilen) adres değilse
    UnsafeSourceURL fırlatır. Ad çözülemezse URLError fırlatır (bağlantı hatası gibi gösterilir)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise URLError(exc) from exc
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses or not all(_is_public_ip(address) for address in addresses):
        # Çözülen adres mesaja yazılmaz: iç ağın yapısı panelde ya da API yanıtında görünmesin.
        raise UnsafeSourceURL(
            f"Kaynak sunucusu ({host}) iç ağdaki ya da özel kullanıma ayrılmış bir adrese çözülüyor; "
            "güvenlik nedeniyle bu adrese istek gönderilmez."
        )
    return addresses


def check_source_url(url: str, resolve: bool = True) -> None:
    """Kaynak adresini indirmeden önce denetler: yalnızca https, varsayılan bağlantı noktası ve izin
    listesindeki sunucular. resolve=True ise sunucunun adı çözülür ve çözülen adresler de denetlenir."""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise UnsafeSourceURL("Kaynak adresi https:// ile başlamalıdır; listeler yalnızca şifreli bağlantıyla indirilir.")
    # urlparse ile urllib sunucu adını farklı ayrıştırabilir: "https://evil.example%2f@izinli/" adresinde denetim
    # izinli adı görür, urllib ise "evil.example/@izinli" adına bağlanmaya çalışır (FS-011). Kullanıcı bilgisi
    # ve sunucu kısmında %, \ ya da @ olan adres reddedilir; liste adreslerinde bunlara gerek yoktur.
    if parsed.username is not None or parsed.password is not None or any(c in parsed.netloc for c in "%\\@"):
        raise UnsafeSourceURL(
            "Kaynak adresinde kullanıcı adı ya da şifre olamaz; sunucu adında %, \\ veya @ karakteri kullanılamaz."
        )
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if port not in (None, 443):
        raise UnsafeSourceURL("Kaynak adresinde bağlantı noktası belirtilemez; yalnızca HTTPS'in varsayılanı (443) kullanılır.")
    host = parsed.hostname or ""
    if host not in allowed_source_hosts():
        raise UnsafeSourceURL(
            f"Kaynak sunucusu ({host or 'boş'}) izin verilen sunucular arasında değil. Yeni bir liste sunucusu "
            "eklemek için sunucu adını FAMSECUR_SOURCE_EXTRA_HOSTS ortam değişkenine ekleyin."
        )
    if resolve:
        public_addresses(host)


def _connect_first(addresses: list[str], port: int, timeout, source_address):
    error = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout, source_address)
        except OSError as exc:
            error = exc
    raise error


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Bağlanırken sunucunun adını kendisi çözer, adresleri denetler ve TCP bağlantısını denetlenen
    adrese sabitler; ad ikinci kez çözülmediği için denetimle bağlantı arasında DNS kaydı değiştirilerek
    (DNS rebinding) iç adrese yönlendirilemez. TLS sertifikası ve SNI yine sunucu adına göre doğrulanır."""

    def connect(self):
        # Son savunma: bağlanılacak ad (vekil varsa tünelin hedefi) izin listesinde olmalı.
        target = (self._tunnel_host or self.host or "").lower()
        if target not in allowed_source_hosts():
            raise UnsafeSourceURL(f"Kaynak sunucusu ({target or 'boş'}) izin verilen sunucular arasında değil.")
        if self._tunnel_host:
            # HTTPS_PROXY tanımlıysa bağlantı vekile gider ve hedefin adını vekil çözer; adres burada
            # denetlenir ama vekilin bağlandığı adrese sabitlenemez (README, "Üretim notları").
            public_addresses(self._tunnel_host, self._tunnel_port)
        else:
            addresses = public_addresses(self.host, self.port)
            self._create_connection = lambda address, timeout, source: _connect_first(
                addresses, address[1], timeout, source
            )
        super().connect()


class _PinnedHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PinnedHTTPSConnection, req, context=self._context)


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Her yönlendirme hedefinde şema, izin listesi ve adres denetimini yeniden yapar."""

    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if sum(getattr(req, "redirect_dict", {}).values()) >= MAX_REDIRECTS:
            fp.close()
            raise UnsafeSourceURL(f"Adres {MAX_REDIRECTS} kereden fazla yönlendirdi; liste indirilmedi.")
        try:
            check_source_url(newurl)
        except UnsafeSourceURL as exc:
            fp.close()
            raise UnsafeSourceURL(f"Yönlendirme reddedildi. {exc}") from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ssl_context():
    # Windows'ta Python'un sertifika deposu eksik olabildiğinden varsa certifi paketi kullanılır.
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _open(request: Request, timeout: int):
    """urllib.request.urlopen yerine: yalnızca HTTPS işleyicisi olan, bağlantıyı denetlenen adrese sabitleyen
    ve yönlendirmeleri denetleyen bir açıcıyla ister (file://, ftp://, http:// işleyicisi yoktur)."""
    opener = OpenerDirector()
    for handler in (ProxyHandler(), UnknownHandler(), _PinnedHTTPSHandler(context=_ssl_context()),
                    _SafeRedirectHandler(), HTTPDefaultErrorHandler(), HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener.open(request, timeout=timeout)


def _download(url: str, timeout: int) -> bytes:
    # Bağlanmadan hemen önce denetlenir; bağlantı kurulurken ve her yönlendirmede denetim yinelenir.
    check_source_url(url)
    request = Request(url, headers={"User-Agent": "FamSecur/1.0", "Accept": "*/*"})
    # Bağlantı urllib'in kendi ayrıştırdığı ad (Request.host) ile değil, denetlenen adla kurulur (FS-011).
    request.host = urlparse(url).hostname
    with _open(request, timeout) as response:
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
            time.sleep(RETRY_DELAY)  # nosemgrep: arbitrary-sleep (indirme yeniden denemesi arasında bekleme)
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
            page_count = int(payload.get("pageCount") or 0)
            if page_count > USOM_MAX_PAGES:
                raise ValueError(
                    f"USOM yanıtı {page_count} sayfa bildiriyor; en fazla {USOM_MAX_PAGES} sayfa okunur, liste değiştirilmedi."
                )
            if page >= page_count:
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


# Bir UT1 kategori arşivinde birkaç dosya bulunur (domains, urls, usage...); bu sınır çok üstündedir.
UT1_MAX_MEMBERS = 1000


def fetch_ut1(timeout: int = DEFAULT_TIMEOUT) -> dict[str, str]:
    """UT1 listelerini indirir; alan adı → FamSecur kategorisi döndürür."""
    found: dict[str, str] = {}
    for name, category in UT1_CATEGORIES.items():
        data = _get(UT1_DOWNLOAD.format(name=name), timeout)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            # Üyeler akış hâlinde ve sayılarak okunur (FS-008): getmembers() bütün arşivi açıp her üye için bir
            # TarInfo tutuyordu; boş üyeler çok iyi sıkıştığı için 2 MB'lık bir arşiv 300.000 üye taşıyabilir.
            member = None
            for count, candidate in enumerate(archive, 1):
                if count > UT1_MAX_MEMBERS:
                    raise ValueError(
                        f"UT1 '{name}' arşivinde beklenenden fazla dosya var (en fazla {UT1_MAX_MEMBERS}); "
                        "liste değiştirilmedi."
                    )
                if candidate.isfile() and candidate.name.endswith("/domains"):
                    member = candidate
                    break
            if member is None:
                raise ValueError(f"UT1 '{name}' arşivinde domains dosyası yok.")
            # Sıkıştırma bombasına karşı açılan dosya da MAX_BYTES ile sınırlanır: önce başlıktaki boyut,
            # sonra gerçekten okunan bayt sayısı denetlenir.
            too_big = ValueError(
                f"UT1 '{name}' listesi açıldığında {MAX_BYTES // (1024 * 1024)} MB sınırını aşıyor; liste değiştirilmedi."
            )
            if member.size > MAX_BYTES:
                raise too_big
            data = archive.extractfile(member).read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise too_big
            text = data.decode("utf-8", errors="replace")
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
            if parsed.hostname in HAZARD_HOSTS and parsed.path in ("", "/"):
                # Sitenin ana sayfası verilmişse sicilin indirme adresi kullanılır.
                url = HAZARD_REGISTER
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
