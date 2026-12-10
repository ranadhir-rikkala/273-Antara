import { ago } from "./numerals.ts";

export type Role = "read" | "write";

export type HeldGrant = {
  grant_id: string;
  system: string;
  role: string;
  connector: string | null;
  granted_at: string;
  expires_at: string | null;
  checked_at?: string | null;
  checked_live?: boolean | null;
};

export type AccessAsk = {
  kind: string;
  id: string;
  status: string;
  open: boolean;
  system?: string;
  role?: string;
  resource_id?: string | null;
  pending?: boolean;
};

export type Holding = { grants: HeldGrant[]; pending: AccessAsk[] };

export type Platform = { name: string; short: string; on: "on" | "in" };

export type Proof = {
  state: "none" | "setup" | "unchecked" | "verified" | "missing";
  tone: "good" | "bad" | "";
  text: string;
  when?: string;
  action: string | null;
};

type Listed = { resource_id: string; name: string };

const MINUTE = 60;
const HOUR = 3600;
const DAY = 86400;
const SOON = 2 * DAY;
const GOOGLE: Platform = { name: "Google Cloud", short: "GCP", on: "on" };
const PLATFORMS: Record<string, Platform> = {
  gcs: GOOGLE,
  bigquery: GOOGLE,
  pubsub: GOOGLE,
  compute: GOOGLE,
  kubernetes: { name: "Kubernetes", short: "Kubernetes", on: "in" },
};

const same = (left: string | undefined | null, right: string) => !!left && left.toLowerCase() === right.toLowerCase();

export function holdingsOf(resources: Listed[], grants: HeldGrant[] | null | undefined, requests: AccessAsk[] | null | undefined): Record<string, Holding> {
  const waiting = (requests ?? []).filter((item) => item.kind === "access" && item.pending);
  return Object.fromEntries(
    resources.map((resource) => [
      resource.resource_id,
      {
        grants: (grants ?? []).filter((item) => same(item.system, resource.name)),
        pending: waiting.filter((item) => item.resource_id === resource.resource_id || same(item.system, resource.name)),
      },
    ]),
  );
}

export function isMine(holding: Holding | undefined): boolean {
  return !!holding && (holding.grants.length > 0 || holding.pending.length > 0);
}

function count(amount: number, unit: string): string {
  return `${amount} ${unit}${amount === 1 ? "" : "s"}`;
}

export function endsIn(expiresAt: string | null, now = Date.now()): string {
  if (!expiresAt) return "no end date";
  const left = (Date.parse(expiresAt) - now) / 1000;
  if (left <= 0) return "ending now";
  if (left >= DAY) return `ends in ${count(Math.floor(left / DAY), "day")}`;
  if (left >= HOUR) return `ends in ${count(Math.floor(left / HOUR), "hour")}`;
  return `ends in ${count(Math.max(1, Math.ceil(left / MINUTE)), "minute")}`;
}

export function endsSoon(expiresAt: string | null, now = Date.now()): boolean {
  return !!expiresAt && Date.parse(expiresAt) - now < SOON * 1000;
}

export function platformOf(connector: string | null | undefined): Platform | null {
  return (connector && PLATFORMS[connector]) || null;
}

export function checkLabel(platform: Platform): string {
  return `Check ${platform.on} ${platform.short}`;
}

export function proofOf(resourceConnector: string, grant: HeldGrant, now = Date.now()): Proof {
  const platform = platformOf(resourceConnector);
  if (!platform) return { state: "none", tone: "", text: "No live connector", action: null };
  const where = `${platform.on} ${platform.name}`;
  if (!grant.connector) return { state: "setup", tone: "", text: `Not ${where} yet`, action: null };
  const action = checkLabel(platform);
  if (!grant.checked_at) return { state: "unchecked", tone: "", text: `Not checked ${where} yet`, action };
  const when = `Checked ${ago(grant.checked_at, now)}`;
  return grant.checked_live
    ? { state: "verified", tone: "good", text: `Verified ${where}`, when, action }
    : { state: "missing", tone: "bad", text: `Not found ${where}`, when, action };
}

export function askLabel(roles: Role[], holding: Holding | undefined): string {
  const held = new Set((holding?.grants ?? []).map((item) => item.role));
  const waiting = new Set((holding?.pending ?? []).map((item) => item.role));
  const missing = roles.filter((role) => !held.has(role) && !waiting.has(role));
  if (!missing.length) return held.size ? "Extend access" : "Request access";
  if (!held.size && !waiting.size) return "Request access";
  return `Request ${missing.join(" and ")} access`;
}

type Listing = { user_id: string; display_name: string; manager_id: string | null };

export function sponsorOf(people: Listing[] | null | undefined, userId: string): string | null {
  const me = people?.find((person) => person.user_id === userId);
  return people?.find((person) => person.user_id === me?.manager_id)?.display_name ?? null;
}

export function whoRequests(sponsor: string | null): string {
  return sponsor
    ? `Contractors can't request access themselves. Ask your sponsor, ${sponsor}, to request it for you, or ask the service desk in the assistant.`
    : "Contractors can't request access themselves. Ask your sponsor or the service desk in the assistant to request it for you.";
}
