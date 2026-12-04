// Backend REST API istemcisi. Erişim anahtarını yalnızca bellekte tutar, süresi
// dolan anahtarı otomatik yeniler ve hataları anlamlı mesajlarla fırlatır.
// Yenileme anahtarı tarayıcının httpOnly çerezindedir; JavaScript onu hiç görmez.

const API_BASE = import.meta.env.VITE_API_URL || "/api";

// Eski sürümler anahtarları localStorage'da tutuyordu; kalıntıyı temizle.
try {
  localStorage.removeItem("famsecur.tokens");
} catch {
  // localStorage kapalıysa yapılacak bir şey yok
}

export class ApiError extends Error {
  constructor(message, status, errors = {}) {
    super(message);
    this.status = status;
    this.errors = errors;
  }
}

let accessToken = null;
export const tokens = {
  get: () => accessToken,
  set(value) {
    accessToken = value || null;
  },
  clear() {
    accessToken = null;
  },
};

let onSessionExpired = () => {};
export function setSessionExpiredHandler(handler) {
  onSessionExpired = handler;
}

// Çerezdeki yenileme anahtarıyla yeni erişim anahtarı alır. Aynı anda gelen çağrılar
// tek isteği paylaşır; aksi hâlde ikinci istek kara listeye alınmış eski anahtarı gönderirdi.
let refreshing = null;
export async function refreshAccessToken() {
  refreshing ??= fetch(`${API_BASE}/auth/refresh/`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  })
    .then(async (res) => {
      if (!res.ok) return false;
      const data = await res.json();
      tokens.set(data.access);
      return true;
    })
    .catch(() => false)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

async function request(method, path, body, { auth = true, retry = true } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const access = tokens.get();
  if (auth && access) headers.Authorization = `Bearer ${access}`;

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      credentials: "include",
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Sunucuya ulaşılamadı. İnternet bağlantınızı veya API sunucusunu kontrol edin.", 0);
  }

  if (res.status === 401 && auth && access && retry) {
    if (await refreshAccessToken()) return request(method, path, body, { auth, retry: false });
    tokens.clear();
    onSessionExpired();
  }

  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(data?.detail || `Beklenmeyen hata (HTTP ${res.status})`, res.status, data?.errors || {});
  }
  return data;
}

export const api = {
  get: (path, opts) => request("GET", path, undefined, opts),
  post: (path, body, opts) => request("POST", path, body ?? {}, opts),
  put: (path, body, opts) => request("PUT", path, body, opts),
  patch: (path, body, opts) => request("PATCH", path, body, opts),
  delete: (path, opts) => request("DELETE", path, undefined, opts),
};

// Sayfalanmış liste yanıtlarını ({results: [...]}) ve düz listeleri aynı biçime getirir.
export const asList = (data) => (Array.isArray(data) ? data : data?.results ?? []);

export function fieldErrors(error) {
  if (!(error instanceof ApiError)) return {};
  return Object.fromEntries(
    Object.entries(error.errors || {}).map(([key, value]) => [key, Array.isArray(value) ? value.join(" ") : String(value)])
  );
}
