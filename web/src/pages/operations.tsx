import { ActivityIcon, ChartLineIcon, ExternalLinkIcon, FlaskConicalIcon, GlobeLockIcon, SearchIcon, SirenIcon } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Num } from "@/components/num";
import { Empty, ErrorText, Page, PageHeader, StatusBadge } from "@/components/page";
import { LoadTestReplay } from "@/components/replay";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api, postJson } from "@/lib/api";
import { minutesAgo } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { AlertsStrip } from "@/pages/alerts";

// The operator's controls. Everything you watch (metrics, traces, logs, the event log) lives in SigNoz;
// SigNoz cannot run actions, so the buttons that change the system stay here.

type OpsIncident = { incident_id: string; title: string; system?: string; reporters: number; updated: string };
type OpsState = { incidents: OpsIncident[]; chaos_enabled: boolean; nodes: unknown[]; summary?: Record<string, unknown> };
type IncidentDetail = OpsIncident & {
  status: string;
  opened: string;
  reports: { report_id: string; reporter_id: string; at: string; text: string }[];
  updates: { kind: string; author_id: string; at: string; text: string }[];
};

export function OperationsPage() {
  const { has, config } = useSession();
  const { data: state, error } = usePolled(has("operators") ? () => api<OpsState>("/ops/state") : null);
  const [tab, setTab] = useState("incidents");
  const [lookupId, setLookupId] = useState<string | null>(null);
  if (!has("operators")) {
    return (
      <Page>
        <Empty title="Operators only">Switch to erin, the SRE, to use the operations controls.</Empty>
      </Page>
    );
  }
  return (
    <Page>
      <PageHeader eyebrow="Teams" title="Operations">
        {config?.signoz_url && (
          <Button asChild variant="outline">
            <a href="/ops" target="_blank" rel="noopener">
              <ActivityIcon /> Open dashboards in SigNoz <ExternalLinkIcon />
            </a>
          </Button>
        )}
      </PageHeader>
      <ErrorText>{error}</ErrorText>
      <AlertsStrip />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4 h-10 rounded-full p-1">
          <TabsTrigger className="rounded-full px-3.5" value="incidents"><SirenIcon /> Incidents{state?.incidents.length ? ` · ${state.incidents.length}` : ""}</TabsTrigger>
          <TabsTrigger className="rounded-full px-3.5" value="egress"><GlobeLockIcon /> Egress</TabsTrigger>
          <TabsTrigger className="rounded-full px-3.5" value="chaos"><FlaskConicalIcon /> Chaos</TabsTrigger>
          <TabsTrigger className="rounded-full px-3.5" value="lookup"><SearchIcon /> Look up a request</TabsTrigger>
          <TabsTrigger className="rounded-full px-3.5" value="replay"><ChartLineIcon /> Load test replay</TabsTrigger>
        </TabsList>
        <TabsContent value="incidents"><Incidents incidents={state?.incidents} onLookup={(id) => (setLookupId(id), setTab("lookup"))} /></TabsContent>
        <TabsContent value="egress"><Egress chaosEnabled={Boolean(state?.chaos_enabled)} /></TabsContent>
        <TabsContent value="chaos"><Chaos enabled={Boolean(state?.chaos_enabled)} /></TabsContent>
        <TabsContent value="lookup"><Lookup requested={lookupId} /></TabsContent>
        <TabsContent value="replay"><LoadTestReplay /></TabsContent>
      </Tabs>
    </Page>
  );
}

function Incidents({ incidents, onLookup }: { incidents?: OpsIncident[]; onLookup: (id: string) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <section className="bg-card/40 rounded-2xl border">
      <div className="space-y-1 px-5 pt-5">
        <h3 className="font-semibold">Open incidents</h3>
      </div>
      <div id="incidents" className="px-5 pt-4 pb-5 grid gap-2">
        {incidents && !incidents.length && <p className="text-muted-foreground py-6 text-center text-sm">No open incidents.</p>}
        {(incidents || []).map((incident) => (
          <button key={incident.incident_id} type="button" onClick={() => setOpen(incident.incident_id)} className="hover:bg-accent/60 flex flex-col items-start gap-1 rounded-xl border px-4 py-3 text-start transition-colors sm:flex-row sm:items-center sm:justify-between sm:gap-4">
            <span className="min-w-0"><span className="text-faint me-2 text-xs">{incident.system || "other"}</span>{incident.title}</span>
            <span className="text-muted-foreground text-xs sm:shrink-0"><Num value={incident.reporters} tone={incident.reporters >= 5 ? "bad" : incident.reporters >= 2 ? "warn" : undefined} className="font-medium" /> report{incident.reporters === 1 ? "" : "s"} · updated {minutesAgo(incident.updated)} ›</span>
          </button>
        ))}
      </div>
      <IncidentDialog incidentId={open} onClose={() => setOpen(null)} onLookup={(id) => (setOpen(null), onLookup(id))} />
    </section>
  );
}

function IncidentDialog({ incidentId, onClose, onLookup }: { incidentId: string | null; onClose: () => void; onLookup: (id: string) => void }) {
  const { refresh } = useSession();
  const { data, error } = usePolled(incidentId ? () => api<IncidentDetail>(`/ops/incidents/${incidentId}`) : null, [incidentId]);
  const [incident, setIncident] = useState<IncidentDetail | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const shown = incident?.incident_id === incidentId ? incident : data;
  const resolved = shown ? shown.status !== "OPEN" : false;
  const send = async (resolve: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      setIncident(await postJson<IncidentDetail>(`/ops/incidents/${incidentId}/updates`, { text, resolve }));
      setText("");
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={Boolean(incidentId)} onOpenChange={(next) => !next && (onClose(), setIncident(null), setText(""), setProblem(null))}>
      <DialogContent id="incident-dialog" className="max-h-[85vh] overflow-y-auto sm:max-w-xl">
        {!shown ? (
          <ErrorText>{error || "Loading…"}</ErrorText>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>{shown.title}</DialogTitle>
              <DialogDescription className="flex flex-wrap items-center gap-2">
                <StatusBadge tone={resolved ? "good" : "warn"}>{resolved ? "Resolved" : "Open"}</StatusBadge>
                <StatusBadge tone="">{shown.system || "other"}</StatusBadge>
                Opened {minutesAgo(shown.opened)} · {shown.reporters} {shown.reporters === 1 ? "person" : "people"} reported it
              </DialogDescription>
            </DialogHeader>
            <Section title="Reports">
              {shown.reports.map((report, index) => (
                <li key={index}>
                  <small className="text-muted-foreground block">{report.reporter_id} · {minutesAgo(report.at)}</small>
                  {report.text}
                  <button type="button" onClick={() => onLookup(report.report_id)} className="text-primary mt-1 flex items-center gap-1 text-xs hover:underline" title={report.report_id}>
                    <SearchIcon className="size-3" /> Look up request {report.report_id.slice(-8)}
                  </button>
                </li>
              ))}
            </Section>
            <Section title="Updates to reporters">
              {shown.updates.length ? shown.updates.map((update, index) => (
                <li key={index}><small className="text-muted-foreground block">{update.kind === "resolved" ? "Resolved" : "Update"} by {update.author_id} · {minutesAgo(update.at)}</small>{update.text}</li>
              )) : <li className="text-muted-foreground">No updates yet. Everyone who reports this from now on gets your latest update in their answer.</li>}
            </Section>
            {resolved ? (
              <p className="text-muted-foreground text-sm">This incident is resolved. A new report about this system opens a new incident.</p>
            ) : (
              <div className="grid gap-2">
                <Label htmlFor="incident-text">Message to the {shown.reporters === 1 ? "reporter" : `${shown.reporters} reporters`}</Label>
                <Textarea id="incident-text" maxLength={1000} value={text} onChange={(event) => setText(event.target.value)} placeholder="For example: Engineers are restarting the VPN gateway. Next update in 15 minutes." />
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <ErrorText>{problem}</ErrorText>
                  <Button variant="outline" disabled={busy} onClick={() => send(false)}>Post update</Button>
                  <Button disabled={busy} onClick={() => send(true)}>Resolve incident</Button>
                </div>
              </div>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid gap-2">
      <h4 className="text-muted-foreground text-xs font-semibold tracking-wide uppercase">{title}</h4>
      <ul className="grid gap-2 text-sm [&>li]:border-s-2 [&>li]:ps-3">{children}</ul>
    </div>
  );
}

type EgressResult = { host: string; port: number; address: string | null; reachable: boolean; detail: string; ms: number };
type EgressCheck = { origin: Record<string, string>; results: EgressResult[]; blocked: number; total: number };

function Egress({ chaosEnabled }: { chaosEnabled: boolean }) {
  const { refresh } = useSession();
  const [check, setCheck] = useState<EgressCheck | null>(null);
  const [target, setTarget] = useState("");
  const [tried, setTried] = useState<EgressCheck | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { data: policy, error: policyError } = usePolled(() => api<{ sealed: boolean; policies?: { name: string; summary?: string }[]; window?: { open: boolean; until?: string } }>("/ops/egress-policy"));

  const run = async (name: string, work: () => Promise<void>) => {
    setBusy(name);
    setProblem(null);
    try {
      await work();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(null);
      refresh();
    }
  };

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <section className="bg-card/40 rounded-2xl border">
        <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-5">
          <div className="space-y-1.5">
            <h3 className="font-semibold">Boundary check</h3>
          </div>
          <Button disabled={busy === "check"} onClick={() => run("check", async () => setCheck(await postJson<EgressCheck>("/ops/egress-check", {})))}>
            {busy === "check" ? "Checking…" : "Check now"}
          </Button>
        </div>
        <div className="px-5 pt-4 pb-5 grid gap-2 text-sm">
          {check && (
            <>
              <StatusBadge tone={check.blocked === check.total ? "good" : "bad"}>
                {check.blocked === check.total ? `Sealed: ${check.blocked} of ${check.total} blocked` : `Open: ${check.total - check.blocked} of ${check.total} reachable`}
              </StatusBadge>
              <ResultList results={check.results} />
            </>
          )}
        </div>
      </section>
      <section className="bg-card/40 rounded-2xl border">
        <div className="space-y-1 px-5 pt-5">
          <h3 className="font-semibold">Try any address</h3>
        </div>
        <div className="px-5 pt-4 pb-5 grid gap-3">
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              run("try", async () => setTried(await postJson<EgressCheck>("/ops/egress-check", { target: target.trim() || "wikipedia.org" })));
            }}
          >
            <Input value={target} onChange={(event) => setTarget(event.target.value)} placeholder="wikipedia.org" maxLength={300} aria-label="Address to try" autoComplete="off" spellCheck={false} />
            <Button type="submit" variant="outline" disabled={busy === "try"}>Try it</Button>
          </form>
          {tried && <ResultList results={tried.results} />}
        </div>
      </section>
      <section className="bg-card/40 rounded-2xl border lg:col-span-2">
        <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-5">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold">Egress rule</h3>
            {policyError ? (
              <StatusBadge tone="">Rules unavailable here</StatusBadge>
            ) : policy ? (
              <StatusBadge tone={policy.sealed ? "good" : "bad"}>{policy.sealed ? "Sealed" : "Open"}</StatusBadge>
            ) : null}
          </div>
          <div className="flex gap-2">
            <Button variant="destructive" disabled={!chaosEnabled || busy === "window"} onClick={() => run("window", () => postJson("/ops/chaos/egress-window", { open: true }))}>Open boundary for 60 s</Button>
            <Button variant="outline" disabled={!chaosEnabled || busy === "window"} onClick={() => run("window", () => postJson("/ops/chaos/egress-window", { open: false }))}>Seal now</Button>
          </div>
        </div>
        <div className="px-5 pt-4 pb-5 grid gap-2 text-sm">
          {(policy?.policies || []).map((item) => (
            <div key={item.name}><b className="font-mono text-xs">{item.name}</b> <span className="text-muted-foreground">{item.summary}</span></div>
          ))}
          <ErrorText>{problem}</ErrorText>
        </div>
      </section>
    </div>
  );
}

function ResultList({ results }: { results: EgressResult[] }) {
  return (
    <ul className="grid gap-1 text-sm">
      {results.map((result) => (
        <li key={`${result.host}:${result.port}`} className="flex items-center justify-between gap-3">
          <span className="font-mono text-xs">{result.host}:{result.port}</span>
          <StatusBadge tone={result.reachable ? "bad" : "good"}>{result.reachable ? <>reached · <Num value={result.ms} kind="latency" plain /></> : `blocked · ${result.detail}`}</StatusBadge>
        </li>
      ))}
    </ul>
  );
}

const EXPERIMENTS: { key: string; title: string; hint: string; path: string; body: unknown; done: (reply: any) => string; safe?: boolean }[] = [
  { key: "kill", title: "Terminate agent pod", hint: "The question in progress resumes on another pod", path: "/ops/chaos/kill-worker", body: { target: "agent" }, done: (r) => `Terminated ${r.killed}. Measuring recovery…` },
  { key: "node-down", title: "Drain node 2", hint: "Its pods move to node 1; requests keep flowing", path: "/ops/chaos/worker-node", body: { down: true }, done: () => "Node 2 drained." },
  { key: "node-up", title: "Bring node 2 back", hint: "Uncordon it so pods can schedule there again", path: "/ops/chaos/worker-node", body: { down: false }, done: () => "Node 2 is schedulable again." },
  { key: "outage", title: "Model outage for 30 s", hint: "Model calls retry with backoff until it is back", path: "/ops/chaos/model-outage", body: { seconds: 30 }, done: () => "Model failing for 30 s." },
  { key: "gpu-down", title: "Disable GPU lane", hint: "Embeddings fall back to CPU after 20 s", path: "/ops/chaos/gpu-lane", body: { down: true }, done: () => "GPU lane down." },
  { key: "gpu-up", title: "Restore GPU lane", hint: "Embeddings return to the GPU lane", path: "/ops/chaos/gpu-lane", body: { down: false }, done: () => "GPU lane restored." },
  { key: "corrupt", title: "Corrupt vector index", hint: "The reconciler repairs it within about 30 s", path: "/ops/chaos/corrupt-index", body: {}, done: (r) => `Index corrupted for ${r.title}. Awaiting reconciler repair.` },
  { key: "flood", title: "Load test", hint: "200 uploads and 50 questions at once", path: "/ops/chaos/flood", body: { documents: 200, questions: 50 }, done: (r) => `Flooding: ${r.documents} uploads, ${r.questions} questions.` },
  { key: "agents-down", title: "Stop all agent workers", hint: "No worker answers; questions wait in the queue", path: "/ops/chaos/agent-workers", body: { down: true }, done: () => "Agent workers stopped." },
  { key: "agents-up", title: "Start agent workers", hint: "Waiting questions are answered", path: "/ops/chaos/agent-workers", body: { down: false }, done: () => "Agent workers started." },
  { key: "reconcile", title: "Run the reconciler now", hint: "Repairs stuck and corrupted documents", path: "/ops/reconcile", body: {}, done: () => "Reconciler started.", safe: true },
];

function Chaos({ enabled }: { enabled: boolean }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; failed: boolean } | null>(null);
  return (
    <section className="bg-card/40 rounded-2xl border">
      <div className="space-y-1 px-5 pt-5">
        <h3 className="font-semibold">Chaos experiments</h3>
      </div>
      <div className="px-5 pt-4 pb-5 grid gap-2 sm:grid-cols-2">
        {EXPERIMENTS.map((item) => (
          <div key={item.key} className="flex items-center justify-between gap-3 rounded-xl border px-4 py-3">
            <div>
              <div className="text-sm font-medium">{item.title}</div>
              <div className="text-muted-foreground text-xs">{item.hint}</div>
            </div>
            <Button
              size="sm"
              variant={item.safe ? "outline" : "ghost"}
              className={item.safe ? "rounded-full" : "text-destructive hover:text-destructive rounded-full"}
              disabled={(!enabled && !item.safe) || busy !== null}
              onClick={async () => {
                setBusy(item.key);
                setNotice(null);
                try {
                  setNotice({ text: item.done(await postJson(item.path, item.body)), failed: false });
                } catch (failure) {
                  setNotice({ text: (failure as Error).message, failed: true });
                } finally {
                  setBusy(null);
                  refresh();
                }
              }}
            >
              Run
            </Button>
          </div>
        ))}
        {notice && <p role="status" className={notice.failed ? "text-destructive text-sm sm:col-span-2" : "text-sm sm:col-span-2"}>{notice.text}</p>}
      </div>
    </section>
  );
}

type RunLookup = {
  run_id: string; requester_id?: string; status: string; intent?: string; answer?: string;
  citations?: unknown[]; tool_results?: { status: string; idempotency_key: string }[]; flags?: string[];
};

function Lookup({ requested }: { requested: string | null }) {
  const { config } = useSession();
  const [id, setId] = useState(requested || "");
  const [run, setRun] = useState<RunLookup | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(Boolean(requested));
  const fetchRun = (value: string) => api<RunLookup>(`/ops/runs/${encodeURIComponent(value.trim())}`);
  useEffect(() => {
    if (!requested) return;
    let live = true;
    fetchRun(requested)
      .then((found) => live && setRun(found))
      .catch((failure) => live && setProblem((failure as Error).message))
      .finally(() => live && setBusy(false));
    return () => {
      live = false;
    };
  }, [requested]);
  const find = async (value: string) => {
    if (!value.trim()) return;
    setBusy(true);
    setProblem(null);
    setRun(null);
    try {
      setRun(await fetchRun(value));
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="bg-card/40 rounded-2xl border">
      <div className="space-y-1 px-5 pt-5">
        <h3 className="font-semibold">Look up a request</h3>
      </div>
      <div className="px-5 pt-4 pb-5 grid gap-4">
        <form
          className="flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            find(id);
          }}
        >
          <Input value={id} onChange={(event) => setId(event.target.value)} placeholder="agent-…" aria-label="Request ID" autoComplete="off" spellCheck={false} />
          <Button type="submit" disabled={busy}>{busy ? "Looking up…" : "Look up"}</Button>
        </form>
        <ErrorText>{problem}</ErrorText>
        {run && (
          <div className="grid gap-3">
            <dl className="grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2 text-sm">
              {[
                ["Requester", run.requester_id || "unknown"],
                ["Status", run.status.replace("_", " ").toLowerCase()],
                ["Kind", run.intent || "question"],
                ["Answer", run.answer || "none yet"],
                ["Sources", String((run.citations || []).length)],
                ["Tools run", (run.tool_results || []).map((tool) => `${tool.status.toLowerCase()} · key ${tool.idempotency_key.slice(-12)}`).join(", ") || "none"],
                ["Guardrails", (run.flags || []).join(", ") || "none stepped in"],
              ].map(([name, value]) => (
                <div key={name} className="contents">
                  <dt className="text-muted-foreground">{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
            <a className="text-primary inline-flex items-center gap-1 text-sm hover:underline" href={`${config?.temporal_url || "/temporal"}/namespaces/default/workflows/${encodeURIComponent(run.run_id)}`} target="_blank" rel="noopener">
              Workflow history in Temporal <ExternalLinkIcon className="size-3" />
            </a>
          </div>
        )}
      </div>
    </section>
  );
}
