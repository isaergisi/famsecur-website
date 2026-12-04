import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, refreshAccessToken, setSessionExpiredHandler, tokens } from "./api";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  // Sayfa açılınca oturum, çerezdeki yenileme anahtarıyla geri getirilir; o sürede yükleniyor gösterilir.
  const [loading, setLoading] = useState(true);
  const pendingLogout = useRef(null);

  const logout = useCallback(() => {
    // Sunucu yenileme anahtarını kara listeye alır ve çerezi siler. İstek başarısız olsa da
    // (ör. oturum zaten kapanmış) yerel oturum kapatılır.
    pendingLogout.current = api.post("/auth/logout/", {}, { auth: false }).catch(() => {});
    tokens.clear();
    setUser(null);
  }, []);

  useEffect(() => {
    setSessionExpiredHandler(() => setUser(null));
    let active = true;
    refreshAccessToken()
      .then((ok) => (ok ? api.get("/auth/me/") : null))
      .then((me) => active && setUser(me))
      .catch(() => {
        tokens.clear();
        if (active) setUser(null);
      })
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async (email, password) => {
    await pendingLogout.current; // çıkış yanıtı yeni oturumun çerezini silmesin
    const data = await api.post("/auth/login/", { email, password }, { auth: false });
    tokens.set(data.access);
    setUser(data.user);
    return data.user;
  }, []);

  const register = useCallback(async (payload) => {
    await pendingLogout.current;
    const data = await api.post("/auth/register/", payload, { auth: false });
    tokens.set(data.access);
    setUser(data.user);
    return data.user;
  }, []);

  const value = useMemo(
    () => ({ user, setUser, loading, login, register, logout, isAdmin: user?.role === "admin" }),
    [user, loading, login, register, logout]
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
