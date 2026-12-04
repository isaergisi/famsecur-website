import { StrictMode } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { AuthProvider } from "./auth";
import { ToastProvider } from "./components/Toast";
import { normalizePath } from "./seo";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/inter/800.css";
import "@fontsource-variable/manrope";
import "./styles.css";

const app = (
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <ToastProvider>
          <App />
        </ToastProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>
);

// Herkese açık sayfalar build sırasında statik HTML olarak üretilir (scripts/prerender.mjs) ve
// kök öğe hangi adres için üretildiğini data-prerendered ile belirtir. Adres aynıysa mevcut HTML
// hydrate edilir; değilse (ör. /panel için sunulan boş kabuk ya da 404 sayfası) sıfırdan render edilir.
// Kayıt sayfası ?paket= ve ?donem= değerlerini okuduğu için sorgu varsa statik HTML'le eşleşmez.
const root = document.getElementById("root");
const path = normalizePath(window.location.pathname);
const matches = root.dataset.prerendered === path && !(path === "/kayit" && window.location.search);
if (root.hasChildNodes() && matches) {
  hydrateRoot(root, app);
} else {
  root.textContent = "";
  createRoot(root).render(app);
}
