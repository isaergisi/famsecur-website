import fs from "node:fs";
import path from "node:path";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import { PAGES, headHtml, jsonLd, normalizeSiteUrl, robotsTxt, sitemapXml } from "./src/seo.js";
import { PLANS, PLAN_ORDER, SUPPORT } from "./src/site.js";

// index.html'deki SEO etiketlerini ve JSON-LD'yi üretir; build'de robots.txt ve sitemap.xml'i dist'e yazar.
function seo(siteUrl) {
  let ssrBuild = false;
  return {
    name: "famsecur-seo",
    configResolved(config) {
      ssrBuild = Boolean(config.build.ssr);
    },
    transformIndexHtml(html) {
      const ld = JSON.stringify(jsonLd(siteUrl, PLANS, PLAN_ORDER, SUPPORT), null, 2).replace(/</g, "\\u003c");
      return html
        .replace(/<!--seo-head-->[\s\S]*?<!--\/seo-head-->/, `<!--seo-head-->\n    ${headHtml(PAGES["/"], "/", siteUrl)}\n    <!--/seo-head-->`)
        .replace("<!--json-ld-->", `<script type="application/ld+json">\n${ld}\n    </script>`);
    },
    generateBundle() {
      if (ssrBuild) return;
      this.emitFile({ type: "asset", fileName: "robots.txt", source: robotsTxt(siteUrl) });
      this.emitFile({ type: "asset", fileName: "sitemap.xml", source: sitemapXml(siteUrl) });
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
    // Geliştirmede /api istekleri Django sunucusuna yönlendirilir.
    server: {
      port: 5173,
      proxy: {
        "/api": "http://127.0.0.1:8000",
      },
    },
  };
});
