// Build sonrası: herkese açık sayfaları react-dom/server ile statik HTML'e çevirir.
// Çalıştırma sırası (package.json "build"): vite build → vite build --ssr src/entry-server.jsx → bu betik.
// Çıktılar: dist/index.html (ana sayfa), dist/<yol>/index.html (diğer sayfalar), dist/404.html,
// dist/spa.html (panel ve yönetim için içeriksiz, noindex uygulama kabuğu).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dist = path.join(root, "dist");
const ssrDir = path.join(root, "dist-ssr");
const ssrEntry = path.join(ssrDir, "entry-server.js");

const { render, PAGES, PUBLIC_PATHS, NOT_FOUND, headHtml, SITE_URL } = await import(pathToFileURL(ssrEntry).href);

const template = fs.readFileSync(path.join(dist, "index.html"), "utf8");
const SEO_BLOCK = /<!--seo-head-->[\s\S]*?<!--\/seo-head-->/;
const ROOT = '<div id="root"></div>';
if (!SEO_BLOCK.test(template) || !template.includes(ROOT)) {
  throw new Error("dist/index.html içinde <!--seo-head--> bloğu veya boş #root bulunamadı.");
}

// Render sırasında React'in yazdığı her uyarı build'i durdurur.
const warnings = [];
const originalError = console.error;
console.error = (...args) => warnings.push(args.map(String).join(" "));

function page(meta, urlPath, body, prerenderedPath) {
  const attr = prerenderedPath ? ` data-prerendered="${prerenderedPath}"` : "";
  return template
    .replace(SEO_BLOCK, `<!--seo-head-->\n    ${headHtml(meta, urlPath, SITE_URL)}\n    <!--/seo-head-->`)
    // body React'in renderToString çıktısıdır (kaçırılmış), attr build'in kendi yoludur; kullanıcı girdisi yok.
    .replace(ROOT, `<div id="root"${attr}>${body}</div>`); // nosemgrep: html-in-template-string
}

function write(file, html) {
  const target = path.join(dist, file);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, html);
  console.log(`  ${path.relative(root, target).replaceAll("\\", "/")}`);
}

console.log("Statik sayfalar üretiliyor:");
// Panel ve yönetim için boş kabuk: index.html ana sayfayla değiştirilmeden önce üretilir.
write("spa.html", page({ ...PAGES["/"], index: false, canonical: false }, "/", "", null));
write("404.html", page(NOT_FOUND, "/404", render("/__bulunamadi__"), null));
for (const urlPath of PUBLIC_PATHS) {
  const file = urlPath === "/" ? "index.html" : `${urlPath.slice(1)}/index.html`;
  write(file, page(PAGES[urlPath], urlPath, render(urlPath), urlPath));
}

console.error = originalError;
fs.rmSync(ssrDir, { recursive: true, force: true });
if (warnings.length) {
  console.error(warnings.join("\n"));
  process.exit(1);
}
