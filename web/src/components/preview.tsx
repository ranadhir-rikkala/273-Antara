import { ArrowUpIcon, DownloadIcon, FileTextIcon, RotateCcwIcon, UploadIcon } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ApprovalTimeline, currentStep, SlaCountdown, type ChainView } from "@/components/approval-timeline";
import { StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, apiBlob, postJson } from "@/lib/api";
import { DATE_TIME, audience, leaseText, minutesAgo, readable } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { usePeopleNames } from "@/components/person";

// One side panel for the whole app: a document's text and file, or a request with its conversation.

export type RequestItem = {
  kind: "access" | "ticket" | "incident";
  id: string;
  ticket_id?: string;
  title: string;
  status: string;
  open: boolean;
  detail?: string | null;
  detail_by?: string | null;
  note?: string | null;
  updated_at?: string | null;
  expires_at?: string | null;
  due_at?: string | null;
  chain?: ChainView | null;
  requested_seconds?: number | null;
  system?: string;
  role?: string;
  resource_id?: string | null;
  pending?: boolean;
};

type Target = { kind: "document"; id: string } | { kind: "request"; item: RequestItem } | null;
type PreviewApi = { openDocument: (id: string) => void; openRequest: (item: RequestItem) => void };
const PreviewContext = createContext<PreviewApi>({ openDocument: () => {}, openRequest: () => {} });
export const usePreview = () => useContext(PreviewContext);

export function PreviewProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<Target>(null);
  const openDocument = useCallback((id: string) => setTarget({ kind: "document", id }), []);
  const openRequest = useCallback((item: RequestItem) => setTarget({ kind: "request", item }), []);
  const value = useMemo(() => ({ openDocument, openRequest }), [openDocument, openRequest]);
  useEffect(() => {
    const close = () => setTarget(null);
    window.addEventListener("hashchange", close);
    return () => window.removeEventListener("hashchange", close);
  }, []);
  return (
    <PreviewContext.Provider value={value}>
      {children}
      <Sheet open={target !== null} onOpenChange={(open) => !open && setTarget(null)}>
        <SheetContent side="right" className="bg-background flex w-full flex-col gap-0 p-0 data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          {target?.kind === "document" && <DocumentPanel id={target.id} />}
          {target?.kind === "request" && <RequestPanel item={target.item} />}
        </SheetContent>
      </Sheet>
    </PreviewContext.Provider>
  );
}

type Version = {
  version_id: string;
  version_number: number;
  status: string;
  error?: string | null;
  content_type?: string;
  created_at?: string;
  uploaded_by?: string | null;
  note?: string | null;
};
type DocumentMeta = { title: string; groups: string[]; owner_id?: string | null; versions: Version[]; active_version_id?: string | null; can_edit?: boolean };
type DocumentText = { title: string; status: string; text: string | null; truncated: boolean };

const VERSION_STATE: Record<string, [string, Tone]> = {
  READY: ["Ready", "good"],
  UPLOADED: ["Extracting text", "warn"],
  PROCESSING: ["Indexing", "warn"],
  FAILED: ["Failed", "bad"],
};

function DocumentPanel({ id }: { id: string }) {
  const [meta, setMeta] = useState<DocumentMeta | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [tab, setTab] = useState("text");
  const load = useCallback(
    () =>
      api<DocumentMeta>(`/documents/${id}`).then(
        (info) => setMeta(info),
        (failure: Error) => setProblem(failure.message),
      ),
    [id],
  );
  useEffect(() => {
    load();
  }, [load]);
  // While a new version is being indexed, keep its status live.
  const busy = meta?.versions.some((v) => v.status === "UPLOADED" || v.status === "PROCESSING");
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [busy, load]);

  const active = meta?.versions.find((v) => v.version_id === meta.active_version_id) ?? meta?.versions.at(-1);
  const shown = meta?.versions.find((v) => v.version_id === selected) ?? active;
  const isCurrent = shown && shown.version_id === meta?.active_version_id;
  const query = shown && !isCurrent ? `?version=${shown.version_id}` : "";

  return (
    <>
      <SheetHeader className="space-y-2 border-b px-6 py-5">
        <SheetTitle className="flex items-center gap-2 pe-8 text-lg">
          <FileTextIcon className="text-muted-foreground size-4 shrink-0" />
          {meta ? readable(meta.title) : "Document"}
        </SheetTitle>
        <SheetDescription className="flex flex-wrap items-center gap-x-4 gap-y-1">
          {meta && <span>Visible to {audience(meta.groups)}</span>}
          {meta?.owner_id && <span>Owned by {meta.owner_id}</span>}
        </SheetDescription>
        {meta && shown && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Select value={shown.version_id} onValueChange={(value) => setSelected(value)}>
              <SelectTrigger className="h-8 w-auto gap-2 rounded-full text-sm" aria-label="Version">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[...meta.versions].reverse().map((v) => (
                  <SelectItem key={v.version_id} value={v.version_id}>
                    Version {v.version_number}
                    {v.version_id === meta.active_version_id ? " (current)" : VERSION_STATE[v.status] && v.status !== "READY" ? ` (${VERSION_STATE[v.status][0].toLowerCase()})` : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            {!isCurrent && <StatusBadge tone="warn">Not the version the assistant uses</StatusBadge>}
            {meta.can_edit && <NewVersion documentId={id} indexing={Boolean(busy)} onDone={() => (setSelected(null), load(), setTab("history"))} />}
          </div>
        )}
      </SheetHeader>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {problem ? (
          <p className="text-destructive p-6 text-sm">{problem}</p>
        ) : !meta || !shown ? (
          <PanelSkeleton />
        ) : (
          <Tabs value={tab} onValueChange={setTab} className="gap-0">
            <div className="bg-background sticky top-0 z-10 flex items-center justify-between border-b px-6 py-2">
              <TabsList>
                <TabsTrigger value="text">Text</TabsTrigger>
                <TabsTrigger value="original">Original</TabsTrigger>
                <TabsTrigger value="history">History{meta.versions.length > 1 ? ` (${meta.versions.length})` : ""}</TabsTrigger>
              </TabsList>
              <DownloadButton path={`/documents/${id}/file${query}`} name={meta.title} />
            </div>
            <TabsContent value="text" className="px-6 py-6">
              <VersionText path={`/documents/${id}/content${query}`} />
            </TabsContent>
            <TabsContent value="original" className="h-[calc(100svh-13rem)]">
              <OriginalFile key={shown.version_id} path={`/documents/${id}/file${query}`} title={meta.title} />
            </TabsContent>
            <TabsContent value="history" className="px-6 py-5">
              <History meta={meta} documentId={id} onView={(versionId) => (setSelected(versionId), setTab("text"))} onChanged={load} />
            </TabsContent>
          </Tabs>
        )}
      </div>
    </>
  );
}

function PanelSkeleton() {
  return (
    <div className="space-y-3 p-6">
      <Skeleton className="h-6 w-2/3" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-5/6" />
      <Skeleton className="h-4 w-4/6" />
    </div>
  );
}

function VersionText({ path }: { path: string }) {
  const [body, setBody] = useState<DocumentText | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    setBody(null);
    setProblem(null);
    api<DocumentText>(path).then(setBody, (failure: Error) => setProblem(failure.message));
  }, [path]);
  if (problem) return <p className="text-destructive text-sm">{problem}</p>;
  if (!body) return <PanelSkeleton />;
  if (body.text === null) return <p className="text-muted-foreground text-sm">This version is still being indexed. Its text appears here once it is ready.</p>;
  return (
    <>
      <Prose>{body.text}</Prose>
      {body.truncated && <p className="text-muted-foreground mt-6 text-sm">The preview stops here. Download the file for the rest.</p>}
    </>
  );
}

/** The uploaded file itself: PDFs in a viewer, text as written. Fetched with the reader's credentials. */
function OriginalFile({ path, title }: { path: string; title: string }) {
  const [file, setFile] = useState<{ url: string; type: string; text: string | null } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let url = "";
    let live = true;
    apiBlob(path).then(
      async (blob) => {
        const type = blob.type || "application/octet-stream";
        const textual = type.startsWith("text/") || /\.(md|txt)$/i.test(title);
        const text = textual ? await blob.text() : null;
        url = URL.createObjectURL(blob);
        if (live) setFile({ url, type, text });
      },
      (failure: Error) => live && setProblem(failure.message),
    );
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [path, title]);
  if (problem) return <p className="text-destructive p-6 text-sm">{problem}</p>;
  if (!file) return <PanelSkeleton />;
  if (file.text !== null) {
    return <pre className="text-muted-foreground size-full overflow-auto px-6 py-6 font-sans text-sm leading-6 whitespace-pre-wrap">{file.text}</pre>;
  }
  if (file.type === "application/pdf" || title.toLowerCase().endsWith(".pdf")) {
    return <iframe title={title} src={file.url} className="size-full border-0" />;
  }
  return <p className="text-muted-foreground p-6 text-sm">This file type cannot be shown here. Download it to open it.</p>;
}

function DownloadButton({ path, name }: { path: string; name: string }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  return (
    <>
      {problem && <span role="alert" className="text-destructive text-xs">{problem}</span>}
      <Button
        variant="ghost"
        size="sm"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setProblem(null);
          try {
            const url = URL.createObjectURL(await apiBlob(path));
            const link = Object.assign(document.createElement("a"), { href: url, download: name });
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
          } catch (failure) {
            setProblem((failure as Error).message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <DownloadIcon /> Download
      </Button>
    </>
  );
}

function History({ meta, documentId, onView, onChanged }: { meta: DocumentMeta; documentId: string; onView: (versionId: string) => void; onChanged: () => void }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  return (
    <div className="space-y-3">
      <ol className="relative space-y-1 border-s ps-5">
        {[...meta.versions].reverse().map((v) => {
          const current = v.version_id === meta.active_version_id;
          const [state, tone] = VERSION_STATE[v.status] ?? [v.status.toLowerCase(), "" as Tone];
          return (
            <li key={v.version_id} className="relative rounded-xl py-3">
              <span className={cn("absolute top-[1.15rem] -start-[1.62rem] size-2.5 rounded-full border-2 border-background", current ? "bg-signal" : "bg-faint")} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="font-medium">Version {v.version_number}</span>
                {current ? <StatusBadge tone="good">Current</StatusBadge> : v.status !== "READY" && <StatusBadge tone={tone}>{state}</StatusBadge>}
                <span className="text-faint text-xs">
                  {v.created_at ? DATE_TIME.format(new Date(v.created_at)) : ""}
                  {v.uploaded_by ? ` by ${v.uploaded_by}` : ""}
                </span>
              </div>
              {v.note && <p className="text-muted-foreground mt-1 text-sm">{v.note}</p>}
              {v.error && <p className="text-destructive mt-1 text-sm">{v.error}</p>}
              <div className="mt-2 flex gap-1">
                <Button variant="ghost" size="sm" className="h-7 rounded-full px-2.5" onClick={() => onView(v.version_id)}>View</Button>
                {meta.can_edit && !current && v.status === "READY" && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 rounded-full px-2.5"
                    disabled={busy !== null}
                    onClick={async () => {
                      setBusy(v.version_id);
                      setProblem(null);
                      try {
                        await postJson(`/documents/${documentId}/versions/${v.version_id}/restore`);
                        onChanged();
                        refresh();
                      } catch (failure) {
                        setProblem((failure as Error).message);
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    <RotateCcwIcon /> Make current
                  </Button>
                )}
              </div>
            </li>
          );
        })}
      </ol>
      {problem && <p role="alert" className="text-destructive text-sm">{problem}</p>}
    </div>
  );
}

function NewVersion({ documentId, indexing, onDone }: { documentId: string; indexing: boolean; onDone: () => void }) {
  const { refresh } = useSession();
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  return (
    <Dialog open={open} onOpenChange={(next) => (setOpen(next), setFile(null), setNote(""), setProblem(null))}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" className="h-8 rounded-full" disabled={indexing} title={indexing ? "Wait until the version being indexed is ready" : undefined}>
          <UploadIcon /> {indexing ? "Indexing" : "New version"}
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <form
          className="grid gap-4"
          onSubmit={async (event) => {
            event.preventDefault();
            if (!file) return setProblem("Choose the new file.");
            const form = new FormData();
            form.append("file", file);
            form.append("note", note);
            setBusy(true);
            setProblem(null);
            try {
              await api(`/documents/${documentId}/versions`, { method: "POST", body: form });
              setOpen(false);
              onDone();
              refresh();
            } catch (failure) {
              setProblem((failure as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>Upload a new version</DialogTitle>
            <DialogDescription>It replaces the current version for the assistant as soon as it is indexed. Earlier versions stay in the history.</DialogDescription>
          </DialogHeader>
          <label className={cn("hover:bg-accent/50 flex cursor-pointer flex-col items-center gap-2 rounded-2xl border border-dashed px-6 py-7 text-center transition-colors", file && "border-solid")}>
            <UploadIcon className="text-muted-foreground size-5" />
            <span className="text-sm font-medium">{file ? file.name : "Choose a file"}</span>
            <span className="text-faint text-xs">.pdf, .txt or .md</span>
            <input type="file" accept=".pdf,.txt,.md" className="sr-only" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
          </label>
          <textarea
            value={note}
            onChange={(event) => setNote(event.target.value)}
            maxLength={500}
            rows={2}
            placeholder="What changed (optional)"
            aria-label="What changed"
            className="bg-card placeholder:text-faint focus:border-ring resize-none rounded-xl border px-3.5 py-2.5 text-sm outline-none"
          />
          {problem && <p role="alert" className="text-destructive text-sm">{problem}</p>}
          <DialogFooter>
            <Button type="submit" disabled={busy}>{busy ? "Uploading" : "Upload version"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function Prose({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn("text-[0.95rem] leading-7 [&>*:first-child]:mt-0", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: (props) => <h1 className="mt-8 mb-3 text-2xl font-semibold tracking-tight" {...props} />,
          h2: (props) => <h2 className="mt-8 mb-2 text-lg font-semibold" {...props} />,
          h3: (props) => <h3 className="mt-6 mb-2 font-semibold" {...props} />,
          p: (props) => <p className="my-3" {...props} />,
          ul: (props) => <ul className="my-3 list-disc space-y-1 ps-5 marker:text-faint" {...props} />,
          ol: (props) => <ol className="my-3 list-decimal space-y-1 ps-5 marker:text-faint" {...props} />,
          a: (props) => <a className="text-foreground underline decoration-faint underline-offset-4" {...props} />,
          code: (props) => <code className="bg-card rounded px-1.5 py-0.5 text-[0.85em]" {...props} />,
          blockquote: (props) => <blockquote className="text-muted-foreground my-4 border-s-2 ps-4" {...props} />,
          table: (props) => <div className="my-4 overflow-x-auto rounded-lg border"><table className="w-full text-sm" {...props} /></div>,
          th: (props) => <th className="bg-card border-b px-3 py-2 text-start font-medium" {...props} />,
          td: (props) => <td className="border-b px-3 py-2 align-top" {...props} />,
          hr: () => <hr className="my-6" />,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

const KIND_NAMES: Record<string, string> = { access: "Access request", ticket: "Ticket", incident: "Incident" };

export function requestTone(status: string): Tone {
  if (/^(Denied|Expired|Revoked)/.test(status)) return "bad";
  if (status === "Active" || status.startsWith("Approved") || status === "Resolved") return "good";
  if (status.startsWith("Waiting")) return "warn";
  return "";
}

function RequestPanel({ item }: { item: RequestItem }) {
  const step = item.open ? currentStep(item.chain) : undefined;
  return (
    <>
      <SheetHeader className="border-b px-6 py-5">
        <SheetDescription>{KIND_NAMES[item.kind]}{item.kind === "ticket" ? ` ${item.id}` : ""}</SheetDescription>
        <SheetTitle className="text-lg leading-snug">{item.title}</SheetTitle>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={requestTone(item.status)}>{item.status}</StatusBadge>
          {step && <SlaCountdown step={step} />}
        </div>
      </SheetHeader>
      {item.kind === "ticket" && item.ticket_id ? (
        <TicketConversation ticketId={item.ticket_id} />
      ) : (
        <div className="grid gap-5 p-6 text-sm">
          {item.detail && <Fact label={item.kind === "access" ? "Your reason" : "Latest update"}>{item.detail}</Fact>}
          {item.requested_seconds ? <Fact label="Duration asked">{leaseText(item.requested_seconds)}, then removed automatically</Fact> : null}
          {item.note && <Fact label="Approver's note">{item.note}</Fact>}
          {item.chain && (
            <div className="approval-history grid gap-2">
              <span className="text-muted-foreground text-xs">Approval history</span>
              <ApprovalTimeline chain={item.chain} requester="You" />
            </div>
          )}
          {item.expires_at && <Fact label="Access ends">{DATE_TIME.format(new Date(item.expires_at))}</Fact>}
          {item.updated_at && <Fact label="Last change">{minutesAgo(item.updated_at)}</Fact>}
        </div>
      )}
    </>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1">
      <span className="text-muted-foreground text-xs">{label}</span>
      <span className="leading-relaxed">{children}</span>
    </div>
  );
}

type Ticket = {
  ticket_id: string;
  reference: string;
  status: string;
  requester_id: string;
  assignee_id?: string | null;
  description?: string | null;
  created_at: string;
  due_at: string;
  comments: { author_id: string; text: string; created_at: string }[];
};

/** The ticket as its requester sees it: what they asked, then every reply, and a box to answer. */
function TicketConversation({ ticketId }: { ticketId: string }) {
  const { identity, refresh } = useSession();
  const { data: polled, error } = usePolled(() => api<Ticket>(`/me/tickets/${ticketId}`), [ticketId]);
  const [sent, setSent] = useState<Ticket | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const nameOf = usePeopleNames();
  const ticket = sent && polled && sent.comments.length > polled.comments.length ? sent : polled || sent;
  if (!ticket) return <p className="text-muted-foreground p-6 text-sm">{error || "Opening the ticket…"}</p>;
  const resolved = ticket.status === "RESOLVED";
  const send = async () => {
    setBusy(true);
    setProblem(null);
    try {
      setSent(await postJson<Ticket>(`/me/tickets/${ticketId}/replies`, { text }));
      setText("");
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-6">
        <p className="text-muted-foreground text-xs">
          Opened {DATE_TIME.format(new Date(ticket.created_at))}
          {ticket.assignee_id ? `, with ${nameOf(ticket.assignee_id)}` : ", waiting for someone on the service desk"}
        </p>
        <Bubble mine={ticket.requester_id === identity?.user} author={nameOf(ticket.requester_id)} when={ticket.created_at}>
          {ticket.description || "No description"}
        </Bubble>
        {ticket.comments.map((comment, index) => (
          <Bubble key={index} mine={comment.author_id === identity?.user} author={nameOf(comment.author_id)} when={comment.created_at}>
            {comment.text}
          </Bubble>
        ))}
        <p role="status" className={cn("border-t pt-3 text-center text-xs", resolved ? "text-signal" : "text-muted-foreground")}>
          {resolved ? "Status: resolved by the service desk. Ask the assistant if you need something new." : `Status: ${ticketState(ticket.status)}. Replies do not change it; the service desk marks it resolved.`}
        </p>
      </div>
      {!resolved && (
        <form
          className="border-t p-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (text.trim()) send();
          }}
        >
          <div className="bg-card focus-within:border-ring flex items-end gap-2 rounded-2xl border p-2 transition-colors">
            <textarea
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  if (text.trim()) send();
                }
              }}
              rows={1}
              placeholder="Reply to the service desk"
              aria-label="Reply to the service desk"
              className="placeholder:text-faint max-h-40 min-h-9 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm outline-none"
            />
            <Button type="submit" size="icon" className="size-8 rounded-full" disabled={busy || !text.trim()} aria-label="Send reply">
              <ArrowUpIcon />
            </Button>
          </div>
          {problem && <p role="alert" className="text-destructive mt-2 text-sm">{problem}</p>}
        </form>
      )}
    </>
  );
}

function ticketState(status: string): string {
  return status === "IN_PROGRESS" ? "in progress with the service desk" : "open, waiting on the service desk";
}

function Bubble({ mine, author, when, children }: { mine: boolean; author: string; when: string; children: ReactNode }) {
  return (
    <div className={cn("flex flex-col gap-1", mine ? "items-end" : "items-start")}>
      <span className="text-muted-foreground px-1 text-xs">{mine ? "You" : author}, {minutesAgo(when)}</span>
      <div className={cn("max-w-[85%] rounded-2xl px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap", mine ? "bg-secondary rounded-br-md" : "bg-card rounded-bl-md border")}>
        {children}
      </div>
    </div>
  );
}
