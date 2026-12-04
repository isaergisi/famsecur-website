import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { NOT_FOUND, PAGES, applyHead, normalizePath, normalizeSiteUrl } from "../seo";

export const SITE_URL = normalizeSiteUrl(import.meta.env.VITE_SITE_URL);

// Sayfanın başlığını, açıklamasını, canonical adresini, og/twitter etiketlerini ve robots
// (index/noindex) bilgisini ayarlar. Herkese açık sayfalar bilgilerini seo.js'teki PAGES'ten
// adreslerine göre alır; override ile değiştirilebilir (ör. paneller: { title, index: false }).
// Aynı bilgiler build sırasında statik HTML'e de yazılır (scripts/prerender.mjs).
export default function usePageMeta(override) {
  const { pathname } = useLocation();
  const path = normalizePath(pathname);
  const base = PAGES[path] ?? NOT_FOUND;
  const meta = override ? { ...base, canonical: false, ...override } : base;
  const key = JSON.stringify(meta);
  useEffect(() => {
    applyHead(JSON.parse(key), path, SITE_URL);
  }, [key, path]);
}
