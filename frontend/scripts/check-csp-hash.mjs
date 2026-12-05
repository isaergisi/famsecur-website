// Build'in son adımı: dist'teki her HTML sayfasındaki satır içi <script> içeriklerinin SHA-256 hash'ini
// hesaplar ve vite.config.js'teki seo() eklentisinin yazdığı dist/csp-script-hash.txt ile karşılaştırır.
// Hash'i dosyadakinden farklı bir satır içi betik varsa (ör. prerender JSON-LD'yi değiştirdiyse) build durur;
// böylece nginx'teki Content-Security-Policy'ye yazılan hash her sayfada geçerli kalır.
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const dist = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "dist");
const expected = fs.readFileSync(path.join(dist, "csp-script-hash.txt"), "utf8").trim();
// src özniteliği olmayan <script> etiketlerinin içi (dış betikler CSP'de 'self' ile izinlidir).
const INLINE_SCRIPT = /<script\b(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/gi;

function htmlFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return htmlFiles(full);
    return entry.name.endsWith(".html") ? [full] : [];
  });
}

const problems = [];
const pages = htmlFiles(dist);
for (const file of pages) {
  const html = fs.readFileSync(file, "utf8");
  const scripts = [...html.matchAll(INLINE_SCRIPT)].map((match) => match[1]);
  const name = path.relative(dist, file).replaceAll("\\", "/");
  if (scripts.length === 0) problems.push(`${name}: satır içi JSON-LD betiği bulunamadı`);
  for (const content of scripts) {
    const hash = `'sha256-${crypto.createHash("sha256").update(content, "utf8").digest("base64")}'`;
    if (hash !== expected) problems.push(`${name}: ${hash} (beklenen ${expected})`);
  }
}
if (problems.length) {
  console.error("CSP hash'i satır içi betiklerle eşleşmiyor:\n  " + problems.join("\n  "));
  process.exit(1);
}
console.log(`CSP hash'i ${pages.length} sayfadaki satır içi betikle eşleşiyor: ${expected}`);
