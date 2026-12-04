// Build sonrası statik HTML üretimi (scripts/prerender.mjs) için sunucu tarafı giriş noktası.
// Tarayıcıdaki main.jsx ile aynı ağacı render eder; useEffect'ler sunucuda çalışmadığı için
// API'den veri çeken bölümler (SSS, tehdit kaynakları) yükleniyor/boş hâliyle çıkar ve tarayıcıda dolar.
import { StrictMode } from "react";
import { renderToString } from "react-dom/server";
import { StaticRouter } from "react-router-dom";
import App from "./App";
import { AuthProvider } from "./auth";
import { ToastProvider } from "./components/Toast";
import { SITE_URL } from "./components/usePageMeta";

export { NOT_FOUND, PAGES, PUBLIC_PATHS, headHtml } from "./seo";
export { SITE_URL };

export function render(path) {
  return renderToString(
    <StrictMode>
      <StaticRouter location={path}>
        <AuthProvider>
          <ToastProvider>
            <App />
          </ToastProvider>
        </AuthProvider>
      </StaticRouter>
    </StrictMode>
  );
}
