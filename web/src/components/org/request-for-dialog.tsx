import { SearchIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { ErrorText, Hint, StatusBadge, type Tone } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { api, postJson } from "@/lib/api";
import { lengthHint, MIN_REASON } from "@/lib/hints";
import { usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import type { DirectoryView, Person } from "./model";

type Role = "read" | "write";
type Resource = { resource_id: string; name: string; kind: string; risk: "low" | "medium" | "high"; description: string };
type Outcome = { status: string; approver_id: string | null; approver_group: string | null };

const RISK_TONE: Record<Resource["risk"], Tone> = { low: "good", medium: "warn", high: "bad" };

export function RequestForDialog({ person, directory, onClose }: { person: Person; directory: DirectoryView; onClose: () => void }) {
  const { refresh } = useSession();
  const { data, error } = usePolled(() => api<{ resources: Resource[] }>("/catalog"));
  const [query, setQuery] = useState("");
  const [chosen, setChosen] = useState<Resource | null>(null);
  const [role, setRole] = useState<Role>("read");
  const [reason, setReason] = useState("");
  const reasonGap = lengthHint(reason, MIN_REASON);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const first = person.display_name.split(" ")[0];
  const resources = useMemo(
    () => (data?.resources ?? []).filter((resource) => `${resource.name} ${resource.description} ${resource.kind}`.toLowerCase().includes(query.trim().toLowerCase())),
    [data, query],
  );
  const names = new Map(directory.people.map((item) => [item.user_id, item.display_name]));

  const submit = async () => {
    if (!chosen) return;
    setBusy(true);
    setProblem(null);
    try {
      setOutcome(await postJson<Outcome>(`/access/people/${encodeURIComponent(person.user_id)}/requests`, { resource_id: chosen.resource_id, role, reason: reason.trim() }));
      refresh();
    } catch (failure) {
      setProblem((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Request access for {person.display_name}</DialogTitle>
          <DialogDescription>
            {outcome ? "The request is on its way." : `It goes through ${first}'s normal approval path, notes that you asked, and ${first} is told when it is decided.`}
          </DialogDescription>
        </DialogHeader>
        {outcome ? (
          <p className="text-sm leading-relaxed">
            {outcome.status === "approved"
              ? `Approved. ${first}'s ${role} access to ${chosen?.name} is being applied now.`
              : outcome.status === "pending" || outcome.status === "started"
                ? `Waiting on ${outcome.approver_id ? names.get(outcome.approver_id) ?? outcome.approver_id : outcome.approver_group ?? "an approver"}. ${first} is told when it is decided.`
                : `The request ended as ${outcome.status}.`}
          </p>
        ) : (
          <div className="grid gap-4">
            <div className="grid gap-2">
              <div className="relative">
                <SearchIcon className="text-faint pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search resources"
                  aria-label="Search resources"
                  className="border-input focus-visible:border-ring focus-visible:ring-ring/40 dark:bg-input/30 h-9 w-full rounded-full border bg-transparent ps-9 pe-3 text-sm outline-none focus-visible:ring-3"
                />
              </div>
              <div role="radiogroup" aria-label="Resource" className="grid max-h-56 gap-1 overflow-y-auto rounded-xl border p-1">
                {error && <ErrorText>{error}</ErrorText>}
                {!data && !error && <div className="bg-muted h-10 animate-pulse rounded-lg" />}
                {data && !resources.length && <p className="text-muted-foreground px-2 py-3 text-sm">Nothing matches.</p>}
                {resources.map((resource) => (
                  <button
                    key={resource.resource_id}
                    type="button"
                    role="radio"
                    aria-checked={chosen?.resource_id === resource.resource_id}
                    onClick={() => setChosen(resource)}
                    className={cn("flex items-center gap-3 rounded-lg px-2.5 py-2 text-start transition-colors", chosen?.resource_id === resource.resource_id ? "bg-accent ring-primary/30 ring-1" : "hover:bg-accent/50")}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium">{resource.name}</span>
                      <span className="text-muted-foreground block truncate text-xs">{resource.description}</span>
                    </span>
                    <StatusBadge tone={RISK_TONE[resource.risk]}>{resource.risk}</StatusBadge>
                  </button>
                ))}
              </div>
            </div>
            {chosen && (
              <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Access level">
                {(["read", "write"] as Role[]).map((choice) => (
                  <button
                    key={choice}
                    type="button"
                    role="radio"
                    aria-checked={role === choice}
                    onClick={() => setRole(choice)}
                    className={cn("rounded-xl border px-3 py-2.5 text-start transition-colors", role === choice ? "border-primary/50 bg-accent ring-primary/15 ring-2" : "hover:bg-accent/50")}
                  >
                    <div className="text-sm font-medium capitalize">{choice}</div>
                    <div className="text-muted-foreground text-xs">{choice === "read" ? "Look, not change" : "Look and change"}</div>
                  </button>
                ))}
              </div>
            )}
            <Textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={1000} rows={3} placeholder={`Why does ${first} need it? The approver reads this.`} aria-label="Reason" aria-describedby="request-for-reason-hint" />
            <Hint id="request-for-reason-hint" className="-mt-2">{reasonGap}</Hint>
            <ErrorText>{problem}</ErrorText>
            <Hint>{chosen ? null : "Pick a resource above"}</Hint>
          </div>
        )}
        <DialogFooter>
          {outcome ? (
            <Button className="rounded-full" onClick={onClose}>
              Done
            </Button>
          ) : (
            <>
              <Button variant="ghost" className="rounded-full" onClick={onClose}>
                Cancel
              </Button>
              <Button className="rounded-full" disabled={busy || !chosen || !!reasonGap} onClick={submit}>
                Send request
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
