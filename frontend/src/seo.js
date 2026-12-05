// Sayfa bazlı SEO bilgileri. Bu dosya hem tarayıcıda (usePageMeta) hem de build sırasında
// (vite.config.js: sitemap/robots/JSON-LD, scripts/prerender.mjs: statik HTML) kullanılır;
// bu yüzden import.meta.env okumaz, site adresi parametre olarak verilir.
// Rotalar App.jsx ile aynı tutulmalıdır.

export const DEFAULT_SITE_URL = "https://famsecur.com";
export const SITE_NAME = "FamSecur";
export const OG_IMAGE = { path: "/images/og-famsecur.jpg", width: 1200, height: 630, alt: "Evde kanepede birlikte sohbet edip gülümseyen anne, baba ve iki genç" };

const HOME_TITLE = "FamSecur | Ev ağı için gizlilik odaklı aile internet koruması";

// Herkese açık sayfalar. index: false olanlar "noindex" alır ve sitemap'e girmez.
export const PAGES = {
  "/": {
    title: HOME_TITLE,
    description:
      "FamSecur, ev ağınızdaki tüm cihazlarda zararlı siteleri açılmadan engelleyen, gözetlemeyen aile internet koruması. Çocuğun cihazına uygulama gerekmez.",
    ogDescription: "Zararlı siteleri açılmadan engeller; mesajları, ekranı ve gezinme geçmişini görmez. Müdahale etmeden aileni koru.",
    index: true,
  },
  "/sss": {
    title: "Sıkça sorulan sorular",
    description:
      "FamSecur kurulumu, paketler, ücretsiz deneme, iptal, gizlilik ve engellenen siteler hakkında sıkça sorulan soruların cevapları.",
    index: true,
  },
  "/iletisim": {
    title: "İletişim",
    description: "FamSecur destek ekibine e-posta, WhatsApp veya iletişim formuyla ulaşın. Talebinize en geç 1 iş günü içinde dönüş yapılır.",
    index: true,
  },
  "/gizlilik": {
    title: "Gizlilik Politikası",
    description:
      "FamSecur'un hangi kişisel verileri hangi amaçla, ne kadar süre işlediği ve hiçbir zaman toplamadığı veriler. KVKK kapsamındaki haklarınız.",
    index: true,
  },
  "/kullanim-kosullari": {
    title: "Kullanım Koşulları",
    description: "FamSecur aile internet koruması hizmetinin kullanım koşulları: paketler, deneme süresi, abonelik, iptal ve sorumluluklar.",
    index: true,
  },
  "/mesafeli-satis": {
    title: "Ön Bilgilendirme Formu ve Mesafeli Satış Sözleşmesi",
    description: "FamSecur aboneliği için ön bilgilendirme formu ve mesafeli satış sözleşmesi: fiyatlar, ödeme, cayma hakkı ve iptal koşulları.",
    index: true,
  },
  "/acik-riza": {
    title: "Aile Plus Açık Rıza Metni",
    description: "Aile Plus paketindeki günlük site özeti için açık rıza metni: hangi verilerin işlendiği, saklama süresi ve rızanın geri alınması.",
    index: true,
  },
  "/kaynaklar": {
    title: "Kaynaklar ve lisanslar",
    description:
      "FamSecur'un kullandığı engel listelerinin ve yapay zekâ eğitim verisinin sahipleri, bağlantıları, lisansları ve ne için kullanıldıkları.",
    index: true,
  },
  "/kayit": {
    title: "Kayıt ol",
    description: "FamSecur hesabınızı oluşturun, paketinizi seçin ve 7 gün ücretsiz deneyin.",
    index: false,
  },
  "/giris": {
    title: "Giriş",
    description: "FamSecur ebeveyn paneline giriş yapın.",
    index: false,
  },
};

export const NOT_FOUND = {
  title: "Sayfa bulunamadı",
  description: "Aradığınız sayfa bulunamadı.",
  index: false,
  canonical: false,
};

// Prerender edilen ve sitemap'e giren yollar.
export const PUBLIC_PATHS = Object.keys(PAGES);
export const INDEXED_PATHS = PUBLIC_PATHS.filter((p) => PAGES[p].index);
// robots.txt'de taranması engellenen yollar (App.jsx: /panel, /yonetim; backend: /api/, /django-admin/).
export const DISALLOWED_PATHS = ["/panel", "/yonetim", "/api/", "/django-admin/"];

export const normalizeSiteUrl = (url) => (url || DEFAULT_SITE_URL).trim().replace(/\/+$/, "");
export const normalizePath = (path) => (path.length > 1 ? path.replace(/\/+$/, "") : path) || "/";
export const absoluteUrl = (siteUrl, path) => `${normalizeSiteUrl(siteUrl)}${path === "/" ? "/" : path}`;

export const fullTitle = (title) => (!title || title === HOME_TITLE ? HOME_TITLE : `${title} | ${SITE_NAME}`);

// Bir sayfanın <head> içinde bulunması gereken etiketleri düz bir liste olarak döndürür.
// meta: PAGES'teki bir kayıt veya { title, description, index }; path: canonical için yol.
export function headTags(meta, path, siteUrl) {
  const title = fullTitle(meta.title);
  const description = meta.description || PAGES["/"].description;
  const ogDescription = meta.ogDescription || description;
  const url = meta.canonical === false ? null : absoluteUrl(siteUrl, path);
  const image = absoluteUrl(siteUrl, OG_IMAGE.path);
  const tags = [
    { tag: "meta", attrs: { name: "description", content: description } },
    { tag: "meta", attrs: { name: "robots", content: meta.index ? "index, follow" : "noindex, follow" } },
    url && { tag: "link", attrs: { rel: "canonical", href: url } },
    { tag: "meta", attrs: { property: "og:type", content: "website" } },
    { tag: "meta", attrs: { property: "og:locale", content: "tr_TR" } },
    { tag: "meta", attrs: { property: "og:site_name", content: SITE_NAME } },
    { tag: "meta", attrs: { property: "og:title", content: title } },
    { tag: "meta", attrs: { property: "og:description", content: ogDescription } },
    url && { tag: "meta", attrs: { property: "og:url", content: url } },
    { tag: "meta", attrs: { property: "og:image", content: image } },
    { tag: "meta", attrs: { property: "og:image:width", content: String(OG_IMAGE.width) } },
    { tag: "meta", attrs: { property: "og:image:height", content: String(OG_IMAGE.height) } },
    { tag: "meta", attrs: { property: "og:image:alt", content: OG_IMAGE.alt } },
    { tag: "meta", attrs: { name: "twitter:card", content: "summary_large_image" } },
    { tag: "meta", attrs: { name: "twitter:title", content: title } },
    { tag: "meta", attrs: { name: "twitter:description", content: ogDescription } },
    { tag: "meta", attrs: { name: "twitter:image", content: image } },
    { tag: "meta", attrs: { name: "twitter:image:alt", content: OG_IMAGE.alt } },
  ].filter(Boolean);
  return { title, tags };
}

const escapeHtml = (s) => String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

// Build sırasında HTML'e yazılacak hâli. data-seo işareti, tarayıcıda usePageMeta'nın bu etiketleri bulup güncellemesini sağlar.
export function headHtml(meta, path, siteUrl) {
  const { title, tags } = headTags(meta, path, siteUrl);
  const lines = tags.map(({ tag, attrs }) => {
    const a = Object.entries(attrs).map(([k, v]) => `${k}="${escapeHtml(v)}"`).join(" ");
    return `<${tag} ${a} data-seo />`;
  });
  // Build sırasında depodaki sabit sayfa bilgilerinden üretilir; her değer escapeHtml'den geçer.
  // nosemgrep: html-in-template-string, raw-html-join
  return [`<title>${escapeHtml(title)}</title>`, ...lines].join("\n    ");
}

// Tarayıcıda, sayfa değiştikçe <head>'i günceller: önceki data-seo etiketlerini kaldırıp yenilerini ekler.
export function applyHead(meta, path, siteUrl) {
  const { title, tags } = headTags(meta, path, siteUrl);
  document.title = title;
  document.head.querySelectorAll("[data-seo]").forEach((el) => el.remove());
  for (const { tag, attrs } of tags) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    el.setAttribute("data-seo", "");
    document.head.appendChild(el);
  }
}

// Ürün ve fiyat bilgisini (JSON-LD) site.js'teki PLANS'tan üretir.
export function jsonLd(siteUrl, plans, planOrder, support) {
  const site = normalizeSiteUrl(siteUrl);
  const offers = planOrder.flatMap((id) => {
    const plan = plans[id];
    return [
      ["aylik", "Aylık", plan.monthly, "MON"],
      ["yillik", "Yıllık", plan.yearly, "ANN"],
    ].map(([period, label, price, unit]) => ({
      "@type": "Offer",
      name: `${plan.name} (${label})`,
      price: String(price),
      priceCurrency: "TRY",
      url: `${site}/kayit?paket=${id}&donem=${period}`,
      priceSpecification: {
        "@type": "UnitPriceSpecification",
        price: String(price),
        priceCurrency: "TRY",
        valueAddedTaxIncluded: true,
        referenceQuantity: { "@type": "QuantitativeValue", value: 1, unitCode: unit },
      },
    }));
  });
  return {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "@id": `${site}/#organization`,
        name: SITE_NAME,
        url: `${site}/`,
        logo: `${site}/famsecur-logo.jpg`,
        email: support.email,
        contactPoint: {
          "@type": "ContactPoint",
          contactType: "customer support",
          telephone: "+90-553-453-20-19",
          email: support.email,
          availableLanguage: "Turkish",
        },
      },
      {
        "@type": "WebSite",
        "@id": `${site}/#website`,
        name: SITE_NAME,
        url: `${site}/`,
        inLanguage: "tr",
        publisher: { "@id": `${site}/#organization` },
      },
      {
        "@type": "SoftwareApplication",
        name: SITE_NAME,
        url: `${site}/`,
        applicationCategory: "SecurityApplication",
        operatingSystem: "Ev ağına bağlanan tüm cihazlar (DNS tabanlı)",
        description: "Ev ağınızdaki tüm cihazlarda zararlı siteleri açılmadan engelleyen, gözetlemeyen aile internet koruması.",
        inLanguage: "tr",
        image: absoluteUrl(site, OG_IMAGE.path),
        publisher: { "@id": `${site}/#organization` },
        offers,
      },
    ],
  };
}

export function sitemapXml(siteUrl) {
  const urls = INDEXED_PATHS.map((p) => `  <url>\n    <loc>${absoluteUrl(siteUrl, p)}</loc>\n  </url>`).join("\n");
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`;
}

export function robotsTxt(siteUrl) {
  return [
    "User-agent: *",
    ...DISALLOWED_PATHS.map((p) => `Disallow: ${p}`),
    "Allow: /",
    "",
    `Sitemap: ${absoluteUrl(siteUrl, "/sitemap.xml")}`,
    "",
  ].join("\n");
}
