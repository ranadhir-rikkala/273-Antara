import catalog from "../../../api/static/suggestions.json";

// Domain helpers shared by the pages: roles, document titles, citations and the guardrail receipt.
// Ported from the original helpdesk page so the wording and rules stay the same.

export const GROUPS = ["employees", "executives", "security-leads", "people-ops", "managers", "operators", "service-desk", "auditors", "contractors"];
export const UPLOAD_GROUPS = ["employees", "contractors", "service-desk", "security-leads", "managers", "operators"];
export const PUBLISHERS = ["security-leads", "operators"];
export const ROLE_NAMES: Record<string, string> = {
  employees: "User",
  "security-leads": "Security lead",
  managers: "Manager",
  operators: "SRE",
  contractors: "Contractor",
  "service-desk": "Service desk",
  "people-ops": "People ops",
  executives: "Executive",
  auditors: "Auditor",
};

const ROLE_ORDER = ["executives", "security-leads", "people-ops", "operators", "managers", "service-desk", "auditors", "contractors", "employees"];

/** The one role name to show for a set of groups: the most senior one. */
export function roleOf(groups: string[]): string {
  const top = ROLE_ORDER.find((group) => groups.includes(group));
  return top ? ROLE_NAMES[top] : groups.join(", ");
}

export const DEMO_PEOPLE: { user: string; groups: string[]; role: string; can: string }[] = catalog.people;

export const TERMINAL = new Set(["COMPLETED", "DENIED", "FAILED", "EXPIRED"]);
export const HELD = new Set(["WAITING_APPROVAL", "ESCALATED"]);
export const STRONG_MATCH = 0.6;

export type Citation = { document_id: string; text: string; score: number };
export type ToolResult = { status: string; idempotency_key: string };
export type ClarifyOption = { label: string; value: string; detail?: string; tone?: string };
export type Clarify = { tool: string; field: string; question: string; options: ClarifyOption[] };
export type RunState = {
  status: string;
  answer?: string | null;
  intent?: string | null;
  escalated?: boolean;
  needs_input?: boolean;
  incident?: { reporter_count: number } | null;
  tool_results?: ToolResult[];
  citations?: Citation[];
  approval_id?: string | null;
  flags?: string[];
  cached?: boolean;
  clarify?: Clarify | null;
};

const ACRONYMS: Record<string, string> = {
  vpn: "VPN", api: "API", ai: "AI", hr: "HR", mfa: "MFA", sso: "SSO", wifi: "Wi-Fi", sev: "SEV", ux: "UX", faq: "FAQ",
};

export function readable(title: string) {
  const words = title.replace(/\.(md|txt|pdf)$/, "").split(/[-_ ]+/);
  return words
    .map((word, index) => ACRONYMS[word.toLowerCase()] || (index ? word : word.charAt(0).toUpperCase() + word.slice(1)))
    .join(" ");
}

export function audience(groups: string[]) {
  if (groups.includes("contractors") && groups.includes("employees")) return "everyone";
  return GROUPS.filter((group) => groups.includes(group)).map((group) => ROLE_NAMES[group]).join(", ");
}

export type CitedDocument = { document_id: string; marks: number[]; text: string; score: number; strong: boolean };

export function citedDocuments(citations: Citation[]): CitedDocument[] {
  const byDocument = new Map<string, CitedDocument>();
  citations.forEach((cite, index) => {
    const doc = byDocument.get(cite.document_id);
    if (!doc) {
      byDocument.set(cite.document_id, {
        document_id: cite.document_id, marks: [index + 1], text: cite.text, score: cite.score, strong: cite.score >= STRONG_MATCH,
      });
      return;
    }
    doc.marks.push(index + 1);
    if (cite.score > doc.score) Object.assign(doc, { text: cite.text, score: cite.score });
    doc.strong ||= cite.score >= STRONG_MATCH;
  });
  return [...byDocument.values()];
}

const SNIPPET_CHARS = 220;

export function snippet(text: string) {
  let clean = text
    .replace(/^\s*#+\s*/gm, "")
    .replace(/^\s*[-*]\s+/gm, "")
    .replace(/\*\*|__|`/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (/^[a-z]/.test(clean)) {
    const start = clean.search(/[.!?] [A-Z]/);
    clean = start >= 0 && start < 120 ? clean.slice(start + 2) : `…${clean.slice(clean.indexOf(" ") + 1)}`;
  }
  if (clean.length <= SNIPPET_CHARS) return clean;
  const cut = clean.slice(0, SNIPPET_CHARS);
  const sentence = cut.lastIndexOf(". ");
  return sentence > 80 ? cut.slice(0, sentence + 1) : `${cut.slice(0, cut.lastIndexOf(" "))}…`;
}

export const REFUSED = "I couldn't find that in company documents";
const FLAG_TEXT: Record<string, string> = {
  "secrets-redacted": "Secret redacted",
  "injection-stripped": "Injected instruction removed",
  "unsafe-answer-blocked": "Unsafe answer blocked",
  "unsupported-number-retried": "Invented number corrected",
  "number-unverified": "Unverified figure withheld",
  "copied-passage-retried": "Copied passage rewritten",
  "hollow-answer-retried": "Empty answer asked again",
  "declined-by-model": "Vague non-answer replaced",
};

export type CheckTone = "ok" | "acted" | "na" | "leak" | "pending";
export type Check = { tone: CheckTone; text: string; short?: string };

export function harnessChecks(state: RunState, groups: string) {
  const flags = state.flags || [];
  const strong = (state.citations || []).filter((cite) => cite.score >= STRONG_MATCH).length;
  const refused = (state.answer || "").startsWith(REFUSED);
  const searched = state.intent !== "incident" || (state.citations || []).length > 0;
  const tools = state.tool_results || [];
  const access: Check = searched
    ? { tone: "ok", text: state.cached ? `Cached answer for ${groups} only` : `Searched only what ${groups} may read` }
    : { tone: "na", text: "No document search" };
  const grounded: Check = refused
    ? { tone: "acted", text: "Didn't guess: no permitted document matched well enough", short: "Didn't guess: no matching document" }
    : strong
      ? { tone: "ok", text: `Based on ${strong} strong source${strong > 1 ? "s" : ""}` }
      : state.cached
        ? { tone: "ok", text: "Served from a grounded cached answer" }
        : { tone: "na", text: "Not a document answer" };
  const shown = (state.answer || "").includes("[redacted]") && !flags.includes("secrets-redacted") ? [...flags, "secrets-redacted"] : flags;
  const filtered: Check = shown.length
    ? { tone: "acted", text: shown.map((flag) => FLAG_TEXT[flag] || flag).join(" · "), short: FLAG_TEXT[shown[0]] || "Filtered" }
    : { tone: "ok", text: "No secrets or injected text" };
  const actions: Check =
    state.status === "DENIED"
      ? { tone: "acted", text: "Blocked: not allowed for your group", short: "Blocked: not allowed for your group" }
      : state.approval_id && !tools.length
        ? { tone: "acted", text: "Held for manager approval", short: "Held for manager approval" }
        : tools.length
          ? { tone: "ok", text: `Ran once · key ${tools[0].idempotency_key.slice(-12)}` }
          : state.needs_input
            ? { tone: "acted", text: "Asked for details before acting", short: "Asked for details first" }
            : { tone: "na", text: "No action taken" };
  return { access, grounded, filtered, actions };
}

export const DATE_TIME = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function minutesAgo(iso: string) {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return minutes < 1 ? "just now" : minutes < 60 ? `${minutes} min ago` : `${Math.round(minutes / 60)} h ago`;
}

export function duration(since: number) {
  const seconds = Math.max(0, Math.round((Date.now() - since) / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}

export function waitedFor(iso: string) {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}

export function leaseText(seconds: number) {
  const [size, unit] = seconds >= 86400 ? [86400, "day"] : seconds >= 3600 ? [3600, "hour"] : [60, "minute"];
  const count = Math.max(1, Math.round(seconds / (size as number)));
  return `${count} ${unit}${count === 1 ? "" : "s"}`;
}

export const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
