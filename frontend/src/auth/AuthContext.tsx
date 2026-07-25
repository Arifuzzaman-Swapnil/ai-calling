import { createContext, useContext, useEffect, useState } from "react";

import { api, tokenStore, type Me } from "../api/client";

interface AuthState {
  user: Me | null;
  ready: boolean; // finished initial token check
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string, business: string) => Promise<void>;
  logout: () => void;
}

const Ctx = createContext<AuthState | null>(null);

/** Exported so tests can supply an auth state directly instead of booting AuthProvider
 * (which calls api.me() on mount). Not for use in app code — use `useAuth()`. */
export const AuthCtx = Ctx;

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);

  // On boot, if a token exists, fetch the current user.
  useEffect(() => {
    if (!tokenStore.access) {
      setReady(true);
      return;
    }
    api
      .me()
      .then(setUser)
      .catch(() => tokenStore.clear())
      .finally(() => setReady(true));
  }, []);

  async function login(email: string, password: string) {
    const { access, refresh } = await api.login(email, password);
    tokenStore.set(access, refresh);
    setUser(await api.me());
  }

  async function signup(email: string, password: string, business: string) {
    const res = await api.signup(email, password, business);
    tokenStore.set(res.access, res.refresh);
    setUser(await api.me());
  }

  function logout() {
    tokenStore.clear();
    setUser(null);
  }

  return (
    <Ctx.Provider value={{ user, ready, login, signup, logout }}>
      {children}
    </Ctx.Provider>
  );
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth must be used within AuthProvider");
  return v;
}
