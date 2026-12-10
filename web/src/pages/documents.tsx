import { FileTextIcon, LockIcon, SearchIcon, Trash2Icon, UploadIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Empty, ErrorText, Filter, List, Page, PageHeader, StatusBadge } from "@/components/page";
import { usePreview } from "@/components/preview";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { DATE_TIME, PUBLISHERS, ROLE_NAMES, UPLOAD_GROUPS, audience, audienceFilters, audienceKind, authorOf, canUpload, readable, type AudienceKind } from "@/lib/antara";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export type DocumentRow = {
  document_id: string;
  title: string;
  status: string;
  groups?: string[];
  version_number: number;
  created_at: string;
  owner_id?: string | null;
  can_delete?: boolean;
};

const STAGE: Record<string, string> = { UPLOADED: "Extracting text", PROCESSING: "Indexing", FAILED: "Failed", DELETING: "Deleting" };

export function useDocuments() {
  return usePolled(() => api<DocumentRow[]>("/documents"));
}

type Shown = "all" | AudienceKind | "mine" | "attention";

export function DocumentsPage() {
  const { refresh, identity } = useSession();
  const [scope, setScope] = useState<Shown>("all");
  const uploader = canUpload(identity?.groups || []);
  const { openDocument } = usePreview();
  const { data: docs, error } = useDocuments();
  const [filter, setFilter] = useState("");
  const [deleting, setDeleting] = useState<DocumentRow | null>(null);
  const [uploading, setUploading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const wanted = filter.trim().toLowerCase();
  const inScope = (doc: DocumentRow) =>
    scope === "all" ||
    (scope === "mine" ? doc.owner_id === identity?.user : scope === "attention" ? doc.status !== "READY" : audienceKind(doc.groups || []) === scope);
  const shown = (docs || []).filter((doc) => inScope(doc) && (!wanted || readable(doc.title).toLowerCase().includes(wanted)));
  const scopes: [Shown, string][] = [
    ["all", "All"],
    ...audienceFilters(docs || []),
    ...((docs || []).some((doc) => doc.owner_id === identity?.user) ? [["mine", "Added by me"] as [Shown, string]] : []),
    ...((docs || []).some((doc) => doc.status !== "READY") ? [["attention", "Not ready"] as [Shown, string]] : []),
  ];

  return (
    <Page>
      <PageHeader eyebrow="Workspace" title="Documents">
        {uploader && (
          <Button id="upload-open" onClick={() => setUploading(true)} className="rounded-full">
            <UploadIcon /> Upload
          </Button>
        )}
      </PageHeader>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <Filter value={scope} onChange={setScope} options={scopes} />
        {!uploader && <span className="text-faint text-xs">The service desk, managers, SREs and security leads add documents.</span>}
      </div>
      <div className="relative mb-4">
        <SearchIcon className="text-faint absolute start-4 top-1/2 size-4 -translate-y-1/2" />
        <input
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          placeholder={docs ? `Search ${docs.length} documents` : "Search documents"}
          aria-label="Filter documents"
          autoComplete="off"
          className="bg-card/60 placeholder:text-faint focus:border-ring h-11 w-full rounded-full border ps-11 pe-4 text-sm outline-none transition-colors"
        />
      </div>
      <ErrorText>{error || problem}</ErrorText>
      <div id="docs">
        {!docs && !error ? (
          <List className="doclist">
            {[0, 1, 2, 3, 4, 5].map((row) => (
              <li key={row} aria-hidden className="flex items-center gap-4 px-5 py-3.5">
                <Skeleton className="size-4 shrink-0 rounded" />
                <div className="grid min-w-0 flex-1 gap-2">
                  <Skeleton className="h-4" style={{ width: `${44 + ((row * 17) % 30)}%` }} />
                  <Skeleton className="h-3 w-56 max-w-full" />
                </div>
              </li>
            ))}
            <li className="sr-only" role="status">Loading documents</li>
          </List>
        ) : docs && !docs.length ? (
          <div className="empty"><Empty title="No documents you can read">{uploader ? "Upload one, and it is searchable once indexing finishes." : "Ask the service desk to add the guide you need."}</Empty></div>
        ) : (
          <List className="doclist">
            {shown.map((doc) => (
              <li key={doc.document_id} className="group relative">
                <button type="button" onClick={() => openDocument(doc.document_id)} className="hover:bg-accent/60 flex w-full items-center gap-4 px-5 py-3.5 pe-14 text-start transition-colors">
                  <FileTextIcon className="text-muted-foreground size-4 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{readable(doc.title)}</div>
                    <div className="groups text-faint mt-0.5 flex flex-wrap gap-x-3 text-xs">
                      <span className="inline-flex items-center gap-1">{audienceKind(doc.groups || []) === "restricted" && <LockIcon className="size-3" />}{audience(doc.groups || [])}</span>
                      <span>Version {doc.version_number}</span>
                      <span>Added {DATE_TIME.format(new Date(doc.created_at))}{doc.owner_id ? ` by ${authorOf(doc.owner_id)}` : ""}</span>
                    </div>
                  </div>
                  {doc.status !== "READY" && <StatusBadge tone={doc.status === "FAILED" ? "bad" : "warn"}>{STAGE[doc.status] || doc.status.toLowerCase()}</StatusBadge>}
                </button>
                {doc.can_delete && (
                  <Button
                    variant="ghost"
                    size="icon"
                    className="remove text-faint hover:text-destructive absolute end-3 top-1/2 size-8 -translate-y-1/2 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                    title={`Delete ${doc.title}`}
                    aria-label={`Delete ${doc.title}`}
                    onClick={() => setDeleting(doc)}
                  >
                    <Trash2Icon />
                  </Button>
                )}
              </li>
            ))}
            {docs && !shown.length && (
              <li className="text-muted-foreground px-5 py-8 text-center text-sm">{wanted ? <>No document title matches “{filter}”.</> : "No documents in this view."}</li>
            )}
          </List>
        )}
      </div>
      <UploadDialog open={uploading} onOpenChange={setUploading} onUploaded={refresh} />
      <Dialog open={Boolean(deleting)} onOpenChange={(open) => !open && setDeleting(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete {deleting && readable(deleting.title)}?</DialogTitle>
            <DialogDescription>Its file, search index and cached answers are removed for everyone.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">Keep it</Button>
            </DialogClose>
            <Button
              variant="destructive"
              onClick={async () => {
                const doc = deleting!;
                setDeleting(null);
                setProblem(null);
                try {
                  await api(`/documents/${doc.document_id}`, { method: "DELETE" });
                } catch (failure) {
                  setProblem((failure as Error).message);
                }
                refresh();
              }}
            >
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Page>
  );
}

function UploadDialog({ open, onOpenChange, onUploaded }: { open: boolean; onOpenChange: (open: boolean) => void; onUploaded: () => void }) {
  const { identity, has } = useSession();
  const mine = identity?.groups || [];
  const publisher = has(...PUBLISHERS);
  const [groups, setGroups] = useState<string[]>(mine);
  const [chosen, setChosen] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (open) {
      setGroups(identity?.groups || []);
      setChosen(null);
      setProblem(null);
    }
  }, [open, identity?.user]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form
          id="upload"
          className="grid gap-5"
          onSubmit={async (event) => {
            event.preventDefault();
            setProblem(null);
            const picked = file.current?.files?.[0];
            if (!picked) return setProblem("Choose a file to upload.");
            if (!groups.length) return setProblem("Choose at least one role that may see the document.");
            const form = new FormData();
            form.append("file", picked);
            form.append("groups", groups.join(","));
            setBusy(true);
            try {
              await api("/documents", { method: "POST", body: form });
              onUploaded();
              onOpenChange(false);
            } catch (failure) {
              setProblem((failure as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <DialogHeader>
            <DialogTitle>Upload a document</DialogTitle>
            <DialogDescription>PDF, text or Markdown, up to 5 MB. The assistant can search it once indexing finishes.</DialogDescription>
          </DialogHeader>
          <label className={cn("hover:bg-accent/50 flex cursor-pointer flex-col items-center gap-2 rounded-2xl border border-dashed px-6 py-8 text-center transition-colors", chosen && "border-solid")}>
            <UploadIcon className="text-muted-foreground size-5" />
            <span className="text-sm font-medium">{chosen ? chosen.name : "Choose a file"}</span>
            <span className="text-faint text-xs">{chosen ? `${Math.max(1, Math.round(chosen.size / 1024))} KB` : ".pdf, .txt or .md"}</span>
            <input id="file" ref={file} type="file" accept=".pdf,.txt,.md" className="sr-only" onChange={(event) => setChosen(event.target.files?.[0] ?? null)} />
          </label>
          <fieldset id="acl" className="grid gap-1">
            <legend className="mb-2 text-sm font-medium">Visible to</legend>
            <div className="grid grid-cols-2 gap-1">
              {UPLOAD_GROUPS.map((group) => {
                const allowed = publisher || mine.includes(group);
                return (
                  <label
                    key={group}
                    htmlFor={`acl-${group}`}
                    className={cn("hover:bg-accent/60 flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm", !allowed && "locked text-faint hover:bg-transparent")}
                    title={allowed ? undefined : `Only security leads and SREs can publish to ${ROLE_NAMES[group]}`}
                  >
                    <Checkbox
                      id={`acl-${group}`}
                      value={group}
                      disabled={!allowed}
                      checked={groups.includes(group)}
                      onCheckedChange={(checked) => setGroups((all) => (checked ? [...all, group] : all.filter((item) => item !== group)))}
                    />
                    {ROLE_NAMES[group]}
                    {!allowed && <LockIcon className="ms-auto size-3" />}
                  </label>
                );
              })}
            </div>
          </fieldset>
          <ErrorText>{problem}</ErrorText>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="ghost">Cancel</Button>
            </DialogClose>
            <Button type="submit" disabled={busy}>{busy ? "Uploading" : "Upload"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
