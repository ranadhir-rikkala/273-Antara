export type McpSetup = {
  url: string;
  headers: [string, string][];
  claudeCode: string;
  desktop: string;
  credentials: string;
  actsAs: string;
};

type Mode = "headers" | "password" | "oidc";

function headersFor(mode: Mode, identity: { user: string; groups: string[] }): [string, string][] {
  const person: [string, string][] = [
    ["X-User-Id", identity.user],
    ["X-User-Groups", identity.groups.join(",")],
  ];
  if (mode === "headers") return person;
  if (mode === "password") return [["Authorization", "Bearer <service token>"], ...person];
  return [["Authorization", "Bearer <access token>"]];
}

const CREDENTIALS: Record<Mode, string> = {
  headers: "No token is needed: this site signs people in by these headers, as the person switcher does.",
  password: "Your password session lives in a browser cookie an AI client cannot send, so ask an operator for the service token and put it in place of <service token>.",
  oidc: "Put a current access token from the company sign-in in place of <access token>. Tokens expire; replace it when the client reports 401.",
};

export function mcpSetup(mode: Mode, origin: string, identity: { user: string; groups: string[] }): McpSetup {
  const url = `${origin.replace(/\/+$/, "")}/mcp`;
  const headers = headersFor(mode, identity);
  const claudeCode = ["claude mcp add --transport http antara", url, ...headers.map(([name, value]) => `--header "${name}: ${value}"`)].join(" ");
  const args = ["-y", "mcp-remote", url, ...headers.flatMap(([name, value]) => ["--header", `${name}:${value}`])];
  const desktop = JSON.stringify({ mcpServers: { antara: { command: "npx", args } } }, null, 2);
  const actsAs = `Tools act as ${identity.user}, with ${identity.user}'s roles from the directory: the same permissions, approvals and audit log as this page.`;
  return { url, headers, claudeCode, desktop, credentials: CREDENTIALS[mode], actsAs };
}
