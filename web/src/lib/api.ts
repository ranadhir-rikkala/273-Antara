// Talking to the Antara API: the three sign-in modes and one fetch wrapper every page uses.
// headers: the demo identity picker sends X-User-Id / X-User-Groups.
// password: a session cookie set by POST /auth/login.
// oidc: a Keycloak access token from the PKCE code flow, refreshed before it expires.

import { failureText } from "./errors.ts";

export type AuthMode = "headers" | "password" | "oidc";

export type AuthConfig = {
  mode: AuthMode;
  issuer: string;
  client_id: string;
  users: string[];
  environment: string;
  signoz_url?: string;
  temporal_url?: string;
  model?: string;
  deployment?: string;
  peer?: { name: string; url: string } | null;
};

export type Identity = { user: string; groups: string[] };

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export const OFFLINE = "Couldn't reach Antara. Check your connection and try again.";

type Tokens = { access_token: string; refresh_token: string };

const auth: {
  mode: AuthMode;
  issuer: string;
  clientId: string;
  token: string | null;
  refresh: string | null;
  claims: Record<string, any> | null;
  identity: Identity;
  onSignedOut: ((message: string) => void) | null;
} = {
  mode: "headers",
  issuer: "",
  clientId: "",
  token: null,
  refresh: null,
  claims: null,
  identity: { user: "", groups: [] },
  onSignedOut: null,
};

function decodeClaims(token: string): Record<string, any> {
  const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
  return JSON.parse(decodeURIComponent(escape(atob(payload))));
}

function base64url(bytes: ArrayBuffer | Uint8Array): string {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

const redirectUri = () => `${location.origin}/`;

function keepTokens(body: Tokens) {
  auth.token = body.access_token;
  auth.refresh = body.refresh_token;
  auth.claims = decodeClaims(body.access_token);
  auth.identity = { user: auth.claims.preferred_username || "", groups: auth.claims.groups || [] };
  sessionStorage.setItem("antara.tokens", JSON.stringify(body));
}

async function tokenRequest(params: Record<string, string>) {
  const response = await fetch(`${auth.issuer}/protocol/openid-connect/token`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_id: auth.clientId, ...params }),
  });
  if (!response.ok) throw new Error("Sign-in failed");
  keepTokens(await response.json());
}

async function oidcLogin(): Promise<never> {
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(32)));
  const challenge = base64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const state = base64url(crypto.getRandomValues(new Uint8Array(16)));
  sessionStorage.setItem("antara.pkce", JSON.stringify({ verifier, state }));
  const query = new URLSearchParams({
    client_id: auth.clientId,
    response_type: "code",
    scope: "openid",
    redirect_uri: redirectUri(),
    code_challenge: challenge,
    code_challenge_method: "S256",
    state,
  });
  location.assign(`${auth.issuer}/protocol/openid-connect/auth?${query}`);
  return new Promise<never>(() => {});
}

/** Reads /auth/config and finishes any sign-in in progress. Returns the identity, or null for the picker. */
export async function startAuth(): Promise<{ config: AuthConfig; identity: Identity | null }> {
  const config: AuthConfig = await (await fetch("/auth/config")).json();
  auth.mode = config.mode;
  auth.issuer = config.issuer;
  auth.clientId = config.client_id;
  if (config.mode === "password") {
    const me = await fetch("/auth/me");
    if (!me.ok) return { config, identity: null };
    const body = await me.json();
    auth.identity = { user: body.user_id, groups: body.groups };
    return { config, identity: auth.identity };
  }
  if (config.mode !== "oidc") return { config, identity: null };
  const params = new URLSearchParams(location.search);
  const pkce = JSON.parse(sessionStorage.getItem("antara.pkce") || "null");
  if (params.get("code") && pkce && params.get("state") === pkce.state) {
    await tokenRequest({
      grant_type: "authorization_code",
      code: params.get("code")!,
      redirect_uri: redirectUri(),
      code_verifier: pkce.verifier,
    });
    sessionStorage.removeItem("antara.pkce");
    history.replaceState(null, "", `/${location.hash}`);
  } else {
    const saved = JSON.parse(sessionStorage.getItem("antara.tokens") || "null");
    if (!saved) await oidcLogin();
    keepTokens(saved);
  }
  return { config, identity: auth.identity };
}

export function setHeaderIdentity(identity: Identity) {
  auth.identity = identity;
}

export function currentIdentity(): Identity {
  return auth.identity;
}

export function onSignedOut(handler: (message: string) => void) {
  auth.onSignedOut = handler;
}

export async function passwordLogin(username: string, password: string): Promise<Identity> {
  const response = await fetch("/auth/login", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!response.ok) {
    let detail = "Sign-in failed";
    try {
      detail = (await response.json()).detail || detail;
    } catch {
      /* keep the generic message */
    }
    throw new Error(detail);
  }
  const body = await response.json();
  auth.identity = { user: body.user_id, groups: body.groups };
  return auth.identity;
}

export async function signOut() {
  if (auth.mode === "oidc") {
    sessionStorage.removeItem("antara.tokens");
    const query = new URLSearchParams({ client_id: auth.clientId, post_logout_redirect_uri: redirectUri() });
    location.assign(`${auth.issuer}/protocol/openid-connect/logout?${query}`);
    return;
  }
  await fetch("/auth/logout", { method: "POST" });
  auth.identity = { user: "", groups: [] };
}

async function freshToken() {
  if (auth.claims && auth.claims.exp * 1000 - Date.now() < 30000) {
    try {
      await tokenRequest({ grant_type: "refresh_token", refresh_token: auth.refresh! });
    } catch {
      await oidcLogin();
    }
  }
  return auth.token;
}

async function headers(extra: HeadersInit = {}): Promise<Record<string, string>> {
  const base = { ...(extra as Record<string, string>) };
  if (auth.mode === "oidc") return { Authorization: `Bearer ${await freshToken()}`, ...base };
  if (auth.mode === "password") return base;
  return { "X-User-Id": auth.identity.user, "X-User-Groups": auth.identity.groups.join(","), ...base };
}

export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...options, headers: await headers(options.headers) });
  } catch {
    throw new ApiError(OFFLINE, 0);
  }
  if (response.status === 401 && auth.mode === "oidc") {
    await oidcLogin();
  }
  if (response.status === 401 && auth.mode === "password") {
    auth.onSignedOut?.("Your session ended. Sign in again.");
    throw new ApiError("Signed out; sign in and try once more", 401);
  }
  if (!response.ok) {
    const retry = response.headers.get("Retry-After");
    let detail: unknown = response.statusText;
    try {
      detail = (await response.json()).detail || detail;
    } catch {
      /* not JSON */
    }
    const text = failureText(response.status, detail);
    const message = response.status === 429 ? `Antara is busy: ${text}. Try again in ${retry}s.` : text;
    throw new ApiError(message, response.status);
  }
  return (response.status === 204 ? null : await response.json()) as T;
}

/** A file from the API, fetched with the caller's credentials (a plain link or iframe would not send them). */
export async function apiBlob(path: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(path, { headers: await headers() });
  } catch {
    throw new ApiError(OFFLINE, 0);
  }
  if (!response.ok) {
    let detail: unknown = response.statusText;
    try {
      detail = (await response.json()).detail || detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(failureText(response.status, detail), response.status);
  }
  return response.blob();
}

export const postJson = <T = any>(path: string, body?: unknown) =>
  api<T>(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
