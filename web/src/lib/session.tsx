import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { DEMO_PEOPLE } from "./antara";
import { api, onSignedOut, setHeaderIdentity, startAuth, type AuthConfig, type Identity } from "./api";

type Session = {
  config: AuthConfig | null;
  identity: Identity | null;
  /** Bumps every 5 s, and whenever something changes server data, so lists refetch together. */
  tick: number;
  refresh: () => void;
  setIdentity: (identity: Identity | null) => void;
  signInMessage: string | null;
  setSignInMessage: (message: string | null) => void;
  has: (...groups: string[]) => boolean;
};

const SessionContext = createContext<Session | null>(null);
const PICKED = "antara_user";

function handedOver(): string | null {
  const params = new URLSearchParams(location.search);
  const user = params.get("as");
  if (!user) return null;
  params.delete("as");
  const query = params.toString();
  history.replaceState(null, "", `${location.pathname}${query ? `?${query}` : ""}${location.hash}`);
  document.cookie = `${PICKED}=${encodeURIComponent(user)}; path=/; max-age=31536000; samesite=lax`;
  return user;
}

function pickedPerson(): Identity {
  const saved = handedOver() || document.cookie.match(new RegExp(`(?:^|; )${PICKED}=([^;]*)`))?.[1];
  // Accepts "alice" or the old "alice|employees" form, so existing cookies and scripts keep working.
  const user = decodeURIComponent(saved || "").split("|")[0];
  const person = DEMO_PEOPLE.find((item) => item.user === user) || DEMO_PEOPLE[0];
  return { user: person.user, groups: person.groups };
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const [identity, setIdentityState] = useState<Identity | null>(null);
  const [tick, setTick] = useState(0);
  const [signInMessage, setSignInMessage] = useState<string | null>(null);

  useEffect(() => {
    onSignedOut((message) => {
      setIdentityState(null);
      setSignInMessage(message);
    });
    startAuth().then(({ config, identity }) => {
      setConfig(config);
      if (config.mode === "headers") {
        const person = pickedPerson();
        setHeaderIdentity(person);
        setIdentityState(person);
      } else {
        setIdentityState(identity);
        if (!identity) setSignInMessage("Sign in with your demo account.");
      }
    });
  }, []);

  useEffect(() => {
    const timer = setInterval(() => setTick((value) => value + 1), 5000);
    return () => clearInterval(timer);
  }, []);

  const setIdentity = useCallback(
    (next: Identity | null) => {
      if (next && config?.mode === "headers") {
        setHeaderIdentity(next);
        document.cookie = `${PICKED}=${encodeURIComponent(next.user)}; path=/; max-age=31536000; samesite=lax`;
      }
      setIdentityState(next);
      setTick((value) => value + 1);
    },
    [config],
  );

  const sync = Math.floor(tick / 3);
  useEffect(() => {
    if (!config || !identity) return;
    let stale = false;
    api<{ user_id: string; groups: string[] }>("/auth/me")
      .then((me) => {
        const groups = [...me.groups].sort();
        if (stale || me.user_id !== identity.user || groups.join() === [...identity.groups].sort().join()) return;
        const next = { user: identity.user, groups };
        if (config.mode === "headers") setHeaderIdentity(next);
        setIdentityState(next);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config, identity?.user, sync]);

  const value = useMemo<Session>(
    () => ({
      config,
      identity,
      tick,
      refresh: () => setTick((value) => value + 1),
      setIdentity,
      signInMessage,
      setSignInMessage,
      has: (...groups) => groups.some((group) => identity?.groups.includes(group)),
    }),
    [config, identity, tick, setIdentity, signInMessage],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession outside SessionProvider");
  return session;
}

/** Fetches on mount, on identity change and on every session tick; keeps the last good value. */
export function usePolled<T>(load: (() => Promise<T>) | null, deps: unknown[] = []) {
  const { tick, identity } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setData(null);
    setError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity?.user, ...deps]);
  useEffect(() => {
    if (!load || !identity) return;
    let live = true;
    load().then(
      (value) => live && (setData(value), setError(null)),
      (failure: Error) => live && setError(failure.message),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, identity?.user, ...deps]);
  return { data, error };
}
