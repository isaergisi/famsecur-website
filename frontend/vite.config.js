import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { PAGES, headHtml, jsonLd, normalizeSiteUrl, robotsTxt, sitemapXml } from "./src/seo.js";
import { PLANS, PLAN_ORDER, SUPPORT } from "./src/site.js";

// index.html'deki SEO etiketlerini ve JSON-LD'yi üretir; build'de robots.txt, sitemap.xml ve
// csp-script-hash.txt'yi dist'e yazar.
function seo(siteUrl) {
  let ssrBuild = false;
  const ld = JSON.stringify(jsonLd(siteUrl, PLANS, PLAN_ORDER, SUPPORT), null, 2).replace(/</g, "\\u003c");
  // <script> etiketinin içi, boşluklarıyla birlikte: Content-Security-Policy hash'i tam olarak bu metinden
  // hesaplanır. Prerender (scripts/prerender.mjs) her sayfayı bu index.html'den ürettiği için hash bütün
  // sayfalarda aynıdır; fiyatlar (PLANS) ya da VITE_SITE_URL değişince değişir. nginx'e nasıl ekleneceği:
  // deploy/nginx.conf.example ve README, "SEO ve yayın".
  const ldScript = `\n${ld}\n    `;
  const cspScriptHash = `'sha256-${crypto.createHash("sha256").update(ldScript, "utf8").digest("base64")}'`;
  return {
    name: "famsecur-seo",
    configResolved(config) {
      ssrBuild = Boolean(config.build.ssr);
    },
    transformIndexHtml(html) {
      return html
        .replace(/<!--seo-head-->[\s\S]*?<!--\/seo-head-->/, `<!--seo-head-->\n    ${headHtml(PAGES["/"], "/", siteUrl)}\n    <!--/seo-head-->`)
        // Fonksiyonla değiştirilir: metindeki "$&", "$'" gibi diziler özel anlam taşımasın, hash'lenen metin aynen yazılsın.
        // ldScript depodaki sabit verilerden üretilen JSON-LD'dir; CSP hash'i de bu metinden hesaplanır.
        .replace("<!--json-ld-->", () => `<script type="application/ld+json">${ldScript}</script>`); // nosemgrep: html-in-template-string
    },
    generateBundle() {
      if (ssrBuild) return;
      this.emitFile({ type: "asset", fileName: "robots.txt", source: robotsTxt(siteUrl) });
      this.emitFile({ type: "asset", fileName: "sitemap.xml", source: sitemapXml(siteUrl) });
      this.emitFile({ type: "asset", fileName: "csp-script-hash.txt", source: `${cspScriptHash}\n` });
    },
  };
}

// "npm run preview" yayın sunucusu gibi davranır: /sss → dist/sss/index.html, /panel ve /yonetim → boş
// uygulama kabuğu (spa.html), bilinmeyen adresler → 404.html (HTTP 404). Ayrıntı: README, "SEO ve yayın".
function previewRouting() {
  return {
    name: "famsecur-preview-routing",
    configurePreviewServer(server) {
      const dist = path.resolve(server.config.root, server.config.build.outDir);
      server.middlewares.use((req, res, next) => {
        const url = new URL(req.url, "http://localhost");
        if (!["GET", "HEAD"].includes(req.method) || path.extname(url.pathname)) return next();
        const clean = url.pathname.replace(/\/+$/, "") || "/";
        const page = path.join(dist, clean, "index.html");
        if (fs.existsSync(page)) {
          req.url = `${clean === "/" ? "" : clean}/index.html${url.search}`;
          return next();
        }
        if (/^\/(panel|yonetim)(\/|$)/.test(clean)) {
          req.url = `/spa.html${url.search}`;
          return next();
        }
        res.statusCode = 404;
        res.setHeader("Content-Type", "text/html; charset=utf-8");
        res.end(fs.readFileSync(path.join(dist, "404.html")));
      });
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const siteUrl = normalizeSiteUrl(env.VITE_SITE_URL);
  return {
    plugins: [react(), seo(siteUrl), previewRouting()],
    build: {
      // Fontlar küçük olsa da CSS'e data: URI olarak gömülmez, ayrı dosya olarak çıkar; böylece
      // Content-Security-Policy'de font-src 'self' yeterli olur (bkz. deploy/nginx.conf.example).
      // Diğer dosyalarda Vite'ın varsayılan kuralı (4 KB altını gömme) geçerlidir.
      assetsInlineLimit: (file) => (/\.(woff2?|ttf|otf|eot)$/i.test(file) ? false : undefined),
    },
    // Geliştirmede /api istekleri Django sunucusuna yönlendirilir.
    server: {
      port: 5173,
      proxy: {
        "/api": "http://127.0.0.1:8000",
      },
    },
  };
});
