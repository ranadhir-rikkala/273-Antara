import { ActionBarPrimitive, AuiIf, MessagePrimitive, ThreadPrimitive, useAuiState, type TextMessagePartProps } from "@assistant-ui/react";
import { CheckIcon, ChevronDownIcon, ClockIcon, CopyIcon, ExternalLinkIcon, FileTextIcon, KeyRoundIcon, ShieldIcon, UserRoundIcon } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ComponentPropsWithoutRef, type FC } from "react";
import { MarkdownText } from "@/components/assistant-ui/elements/markdown-text";
import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { StatusBadge, type Tone } from "@/components/page";
import { requestTone, usePreview } from "@/components/preview";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { ApiError, api, postJson } from "@/lib/api";
import { HELD, citedDocuments, duration, harnessChecks, readable, snippet, sleep, type Check, type Citation, type Clarify, type RunState } from "@/lib/antara";
import { citeMark, linkCitations } from "@/lib/citations";
import { format } from "@/lib/numerals";
import { useSession } from "@/lib/session";
import { requestCard, type RequestCardParts } from "@/lib/surface";
import { cn } from "@/lib/utils";
import type { ChatItem } from "./use-antara-chat";

type ChatContextValue = { byId: Map<string, ChatItem>; docTitles: Map<string, string> };
export const ChatContext = createContext<ChatContextValue>({ byId: new Map(), docTitles: new Map() });

const STATUS_TONE: Record<string, Tone> = { DENIED: "bad", FAILED: "bad", EXPIRED: "bad", WAITING_APPROVAL: "warn", ESCALATED: "warn" };

/** The small Antara mark beside every answer. */
const Mark: FC = () => (
  <span className="bg-card text-foreground mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full border" aria-hidden>
    <svg width="14" height="14" viewBox="0 0 32 32"><rect x="3" y="3" width="26" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="3.4" /><circle cx="16" cy="16" r="5" fill="currentColor" /></svg>
  </span>
);

export const AntaraAssistantMessage: FC = () => {
  const id = useAuiState((s) => s.message.id);
  const item = useContext(ChatContext).byId.get(id);
  const working = !item || item.phase === "sending" || (item.phase === "working" && !item.state?.answer && !HELD.has(item.state?.status ?? ""));

  return (
    <MessagePrimitive.Root data-role="assistant" className="msg bot fade-in animate-in relative duration-200">
      <div className="flex gap-3.5 px-1">
        <Mark />
        <div className="min-w-0 flex-1 space-y-3.5">
          {item?.phase === "unavailable" ? (
            <Unavailable item={item} />
          ) : (
            <div className={cn("answer text-foreground pt-0.5 leading-7 wrap-break-word", working && "working")}>
              {working ? (
                <span className="text-muted-foreground shimmer inline-block">Searching documents you may read</span>
              ) : (
                <MessagePrimitive.Parts components={{ Text: AnswerText }} />
              )}
            </div>
          )}
          {item?.phase === "done" && item.state?.clarify && <QuickReplies clarify={item.state.clarify} />}
          {item?.state && <StatusChips item={item} state={item.state} />}
          {item?.state && <Sources state={item.state} />}
          {item?.state?.approval_id && item.runId && <RequestCard runId={item.runId} status={item.state.status} />}
          {item?.state && (item.phase === "done" || HELD.has(item.state.status)) && <Receipt item={item} state={item.state} />}
          <div className="flex flex-wrap items-center gap-2">
            <ActionBarPrimitive.Root hideWhenRunning autohide="not-last" className="text-muted-foreground -ms-1.5 flex gap-1">
              <ActionBarPrimitive.Copy asChild>
                <TooltipIconButton tooltip="Copy answer">
                  <AuiIf condition={(s) => s.message.isCopied}><CheckIcon /></AuiIf>
                  <AuiIf condition={(s) => !s.message.isCopied}><CopyIcon /></AuiIf>
                </TooltipIconButton>
              </ActionBarPrimitive.Copy>
            </ActionBarPrimitive.Root>
            {item?.phase === "done" && item.state && <Handoff item={item} state={item.state} />}
          </div>
        </div>
      </div>
    </MessagePrimitive.Root>
  );
};

type Cites = { citations: Citation[]; title: (id: string) => string; open: (id: string) => void };
const CiteContext = createContext<Cites>({ citations: [], title: () => "", open: () => {} });

const CiteLink: FC<ComponentPropsWithoutRef<"a">> = ({ href, className, children, ...props }) => {
  const { citations, title, open } = useContext(CiteContext);
  const mark = citeMark(href);
  const cite = mark ? citations[mark - 1] : undefined;
  if (!mark || !cite) {
    return (
      <a href={href} className={cn("aui-md-a text-primary hover:text-primary/80 underline underline-offset-2", className)} {...props}>
        {children}
      </a>
    );
  }
  const name = title(cite.document_id);
  return (
    <button
      type="button"
      onClick={() => open(cite.document_id)}
      title={name}
      aria-label={`Source ${mark}: ${name}`}
      className="cite-mark bg-accent text-primary hover:bg-primary/15 focus-visible:ring-primary/30 ms-0.5 inline-flex h-[1.35em] min-w-[1.35em] items-center justify-center rounded-md px-1 align-[0.1em] text-[0.72em] leading-none font-semibold tabular-nums transition-colors outline-none focus-visible:ring-2"
    >
      {mark}
    </button>
  );
};

const ANSWER_COMPONENTS = { a: CiteLink };

const AnswerText: FC<TextMessagePartProps> = (props) => {
  const id = useAuiState((s) => s.message.id);
  const { byId, docTitles } = useContext(ChatContext);
  const { openDocument } = usePreview();
  const citations = byId.get(id)?.state?.citations;
  const count = citations?.length ?? 0;
  const preprocess = useCallback((text: string) => linkCitations(text, count), [count]);
  const cites = useMemo<Cites>(
    () => ({ citations: citations || [], title: (doc) => readable(docTitles.get(doc) || "Document"), open: openDocument }),
    [citations, docTitles, openDocument],
  );
  return (
    <CiteContext.Provider value={cites}>
      <MarkdownText {...props} components={ANSWER_COMPONENTS} preprocess={preprocess} />
    </CiteContext.Provider>
  );
};

const Unavailable: FC<{ item: ChatItem }> = ({ item }) => {
  const [, setNow] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return (
    <div role="status" className="border-waiting/40 bg-waiting/10 rounded-2xl border px-4 py-3.5">
      <p className="font-medium">The assistant is temporarily unavailable</p>
      <p className="text-muted-foreground mt-1 text-sm leading-relaxed">
        Your question is saved and will be answered automatically as soon as the assistant is back. You don't need to ask again, and you can close this page.
      </p>
      <p className="text-faint mt-2 text-xs">Waiting {duration(item.askedAt)}. For anything urgent, contact the IT service desk directly.</p>
    </div>
  );
};

const StatusChips: FC<{ item: ChatItem; state: RunState }> = ({ item, state }) => {
  const chips: [string, Tone][] = [];
  if (state.status !== "COMPLETED") chips.push([state.status.replace("_", " ").toLowerCase(), STATUS_TONE[state.status] ?? ""]);
  if (state.intent && state.intent !== "question") chips.push([state.intent, ""]);
  if (state.escalated) chips.push(["escalated", "warn"]);
  if (item.waited) chips.push([`waited ${duration(item.askedAt)} during an outage`, "warn"]);
  if (state.needs_input) chips.push(["needs details", "warn"]);
  if (state.incident) chips.push([`incident · ${state.incident.reporter_count} reporter${state.incident.reporter_count === 1 ? "" : "s"}`, "warn"]);
  for (const result of state.tool_results || []) chips.push([`tool ${result.status.toLowerCase()}`, "good"]);
  if (!chips.length) return null;
  return (
    <div className="meta flex flex-wrap gap-1.5">
      {chips.map(([label, tone]) => (
        <StatusBadge key={label} tone={tone}>{label}</StatusBadge>
      ))}
    </div>
  );
};

const RISK_TONE: Record<string, Tone> = { low: "good", medium: "warn", high: "bad" };

const QuickReplies: FC<{ clarify: Clarify }> = ({ clarify }) => {
  const last = useAuiState((s) => s.message.isLast);
  if (!last || !clarify.options.length) return null;
  return (
    <div role="group" aria-label={clarify.question} className="quick-replies flex flex-wrap gap-2">
      {clarify.options.map((option) => (
        <ThreadPrimitive.Suggestion
          key={option.value}
          prompt={option.label}
          send
          title={option.detail || undefined}
          className="quick-reply bg-card text-foreground hover:bg-accent hover:text-primary hover:border-primary/30 focus-visible:border-primary/40 focus-visible:ring-primary/20 inline-flex min-h-9 items-center gap-2 rounded-full border px-3.5 py-1.5 text-start text-sm shadow-xs transition-colors outline-none focus-visible:ring-[3px] disabled:pointer-events-none disabled:opacity-50"
        >
          <span className="font-medium">{option.label}</span>
          {option.tone ? (
            <StatusBadge tone={RISK_TONE[option.tone] ?? ""} className="h-5 px-2 text-[0.6875rem]">
              {option.tone} risk
            </StatusBadge>
          ) : (
            option.detail && <span className="text-muted-foreground text-xs">{option.detail}</span>
          )}
        </ThreadPrimitive.Suggestion>
      ))}
    </div>
  );
};

const Sources: FC<{ state: RunState }> = ({ state }) => {
  const { docTitles } = useContext(ChatContext);
  const { openDocument } = usePreview();
  const documents = citedDocuments(state.citations || []);
  const strong = documents.filter((doc) => doc.strong).length;
  const acted = (state.tool_results || []).length > 0 || Boolean(state.approval_id);
  if (!strong || !state.answer || acted) return null;
  return (
    <Collapsible className="sources">
      <CollapsibleTrigger className="sources-summary text-muted-foreground hover:text-foreground group inline-flex items-center gap-1.5 text-sm transition-colors">
        <FileTextIcon className="size-3.5" />
        {strong} strong source{strong > 1 ? "s" : ""}, {documents.length - strong} related
        <ChevronDownIcon className="size-3.5 transition-transform group-data-[state=open]:rotate-180" />
      </CollapsibleTrigger>
      <CollapsibleContent forceMount className="mt-2 grid gap-1.5 data-[state=closed]:hidden">
        {documents.map((doc) => (
          <button
            key={doc.document_id}
            type="button"
            onClick={() => openDocument(doc.document_id)}
            className={cn("cite bg-card/60 hover:bg-accent grid grid-cols-[auto_1fr] gap-x-3 rounded-xl border px-3.5 py-2.5 text-start text-sm transition-colors", !doc.strong && "opacity-70")}
          >
            <b className="text-faint pt-px text-xs font-medium tabular-nums">{doc.marks.join(", ")}</b>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="doc truncate font-medium">{readable(docTitles.get(doc.document_id) || "Document")}</span>
                <span className="text-faint shrink-0 text-xs">{doc.strong ? "strong match" : "related"}</span>
              </div>
              <p className="text-muted-foreground mt-0.5 line-clamp-2 leading-relaxed">{snippet(doc.text)}</p>
            </div>
          </button>
        ))}
      </CollapsibleContent>
    </Collapsible>
  );
};

type TraceSummary = { outside: string[]; hosts: string[]; spans: number };

async function networkCheck(traceId: string): Promise<[Check, number]> {
  for (let attempt = 0; attempt < 8; attempt++) {
    await sleep(2500);
    try {
      const summary = await api<TraceSummary>(`/traces/${traceId}`);
      if (summary.outside.length) return [{ tone: "leak", text: `Left the cluster: ${summary.outside.join(", ")}` }, summary.spans];
      const hosts = [...new Set(summary.hosts.map((host) => host.split(".")[0]))];
      return [
        {
          tone: "ok",
          text: hosts.length ? `Stayed in the cluster: only called ${hosts.join(", ")}` : "Stayed in the cluster: no outbound calls",
          short: "nothing left the cluster",
        },
        summary.spans,
      ];
    } catch {
      /* the trace may not be indexed yet */
    }
  }
  return [{ tone: "na", text: "Trace not available" }, 0];
}

const MARK_TONE: Record<string, string> = { ok: "text-signal", leak: "text-destructive", acted: "text-waiting", na: "text-faint", pending: "text-faint" };
const MARKS: Record<string, string> = { ok: "✓", leak: "✕", na: "–", pending: "…" };

const Receipt: FC<{ item: ChatItem; state: RunState }> = ({ item, state }) => {
  const { config, identity } = useSession();
  const [network, setNetwork] = useState<Check>(item.traceId ? { tone: "pending", text: "Checking this answer's trace" } : { tone: "na", text: "Tracing is off" });
  const [spans, setSpans] = useState(0);
  const checked = useRef(false);
  useEffect(() => {
    if (!item.traceId || checked.current) return;
    checked.current = true;
    networkCheck(item.traceId).then(([result, count]) => {
      setNetwork(result);
      setSpans(count);
    });
  }, [item.traceId]);
  const groups = (identity?.groups || []).join(", ");
  const checks = harnessChecks(state, groups);
  const rows: [string, Check][] = [["Network", network], ["Access", checks.access], ["Grounding", checks.grounded], ["Filtering", checks.filtered], ["Actions", checks.actions]];
  const count = (wanted: string) => rows.filter(([, check]) => check.tone === wanted).length;
  const verdict: { text: string; tone: string }[] = [];
  if (count("leak")) verdict.push({ text: "✕ Data left the cluster", tone: "leak" });
  for (const [, check] of rows) if (check.tone === "acted") verdict.push({ text: check.short || "Guardrail stepped in", tone: "acted" });
  if (count("ok") && !count("acted") && !count("leak") && !count("pending")) verdict.push({ text: "✓ All checks passed", tone: "ok" });
  else if (count("ok")) verdict.push({ text: `✓ ${count("ok")} ${count("ok") === 1 ? "check" : "checks"} passed`, tone: "ok" });
  if (network.tone === "ok" && network.short) verdict.push({ text: network.short, tone: "na" });
  if (count("pending")) verdict.push({ text: "checking network…", tone: "pending" });
  const traceUrl = item.traceId && config?.signoz_url ? `${config.signoz_url}/trace/${item.traceId}` : null;

  return (
    <Collapsible className="receipt rounded-2xl border">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3.5 py-2.5 text-sm">
        <CollapsibleTrigger className="group flex min-w-0 flex-1 basis-full items-center gap-2.5 text-start sm:basis-0">
          <ShieldIcon className="text-muted-foreground size-3.5 shrink-0" />
          <span className="text-muted-foreground shrink-0">Guardrails</span>
          <span className="verdict flex min-w-0 flex-wrap gap-x-3">
            {verdict.map((part, index) => (
              <span key={index} className={MARK_TONE[part.tone]}>
                {index > 0 && <span className="sr-only">, </span>}
                {part.text}
              </span>
            ))}
          </span>
          <ChevronDownIcon className="text-faint ms-auto size-4 shrink-0 transition-transform group-data-[state=open]:rotate-180" />
        </CollapsibleTrigger>
        {traceUrl && (
          <a href={traceUrl} target="_blank" rel="noopener" className="text-muted-foreground hover:text-foreground inline-flex shrink-0 items-center gap-1 ps-6 text-xs sm:ps-0">
            Trace{spans ? `, ${spans} spans` : ""} <ExternalLinkIcon className="size-3" />
          </a>
        )}
      </div>
      <CollapsibleContent forceMount className="checks grid gap-2 border-t px-3.5 py-3 text-sm data-[state=closed]:hidden">
        {rows.map(([label, check]) => (
          <div key={label} className={cn("check grid grid-cols-[5.5rem_1fr] gap-2", check.tone)}>
            <span className="text-muted-foreground">{label}</span>
            <span className="flex items-start gap-2">
              <i className={cn("w-3.5 shrink-0 text-center not-italic", MARK_TONE[check.tone])}>{check.tone === "acted" ? <ShieldIcon className="mt-1 size-3.5" /> : MARKS[check.tone]}</i>
              {check.text}
            </span>
          </div>
        ))}
      </CollapsibleContent>
    </Collapsible>
  );
};

const RequestCard: FC<{ runId: string; status: string }> = ({ runId, status }) => {
  const [card, setCard] = useState<RequestCardParts | null>(null);
  useEffect(() => {
    let live = true;
    api(`/agent/runs/${runId}/surface`)
      .then((messages) => live && setCard(requestCard(messages)))
      .catch((failure) => {
        if (!(failure instanceof ApiError && failure.status === 404)) console.warn("request card not rendered:", failure.message);
      });
    return () => {
      live = false;
    };
  }, [runId, status]);
  if (!card) return null;
  const lease = card.seconds ? format(card.seconds, "duration") : null;
  return (
    <section aria-label={card.kind} className="request-card bg-card shadow-raised grid gap-2.5 rounded-2xl border px-4 py-3.5">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <span className="bg-primary/10 text-primary flex size-7 shrink-0 items-center justify-center rounded-lg" aria-hidden>
          <KeyRoundIcon className="size-3.5" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="text-faint block text-[11px] font-medium tracking-[0.08em] uppercase">{card.kind}</span>
          <span className="block text-sm font-medium">{card.title}</span>
        </span>
        {lease && (
          <span className="text-muted-foreground bg-muted inline-flex h-6 items-center gap-1 rounded-full px-2.5 text-xs" title={`Asked for ${lease}`}>
            <ClockIcon className="size-3" /> for <span className="num text-foreground font-medium" data-kind="duration">{lease}</span>
          </span>
        )}
        <StatusBadge tone={requestTone(card.status)}>{card.status}</StatusBadge>
      </header>
      {card.facts.length > 0 && (
        <dl className="border-border/70 grid gap-1 border-t pt-2.5 text-xs">
          {card.facts.map((fact) => (
            <div key={fact.text} className="flex gap-2">
              {fact.label && <dt className="text-faint w-28 shrink-0">{fact.label}</dt>}
              <dd className="text-muted-foreground min-w-0">{fact.text}</dd>
            </div>
          ))}
        </dl>
      )}
      <a href="#requests" className="text-primary justify-self-start text-xs font-medium hover:underline">
        Follow it in My requests
      </a>
    </section>
  );
};

const Handoff: FC<{ item: ChatItem; state: RunState }> = ({ item, state }) => {
  const { refresh } = useSession();
  const [made, setMade] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!item.question || !item.runId || (state.tool_results || []).length || state.approval_id || state.incident) return null;
  if (made) {
    return <p role="status" className="handoff text-muted-foreground text-sm">Ticket {made} is open with the service desk, with your question and this answer attached. Replies appear under My requests.</p>;
  }
  return (
    <div role="status" className="handoff text-muted-foreground flex flex-wrap items-center gap-2 text-sm">
      <Button
        variant="ghost"
        size="sm"
        className="text-muted-foreground hover:text-foreground h-7 gap-1.5 rounded-full px-2.5"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setProblem(null);
          try {
            const ticket = await postJson<{ reference: string }>(`/agent/runs/${item.runId}/handoff`, { question: item.question });
            setMade(ticket.reference);
            refresh();
          } catch (failure) {
            setProblem((failure as Error).message);
            setBusy(false);
          }
        }}
      >
        <UserRoundIcon className="size-3.5" /> Get a person
      </Button>
      {problem && <span className="text-destructive">{problem}</span>}
    </div>
  );
};
