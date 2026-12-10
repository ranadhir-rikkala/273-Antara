import { ago } from "@/components/insights/format";
import { Empty, ErrorText, StatusBadge } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { DirectoryView, Person } from "@/components/org/model";
import { api } from "@/lib/api";
import { usePolled } from "@/lib/session";
import { HistoryIcon } from "lucide-react";
import { KIND_LABEL, type LifecycleEvent, sourceLabel, statusOf } from "./model";

export function EventCard({ event, names, showPerson = false }: { event: LifecycleEvent; names: Map<string, string>; showPerson?: boolean }) {
  const [tone, label] = statusOf(event.status);
  const who = names.get(event.user_id) ?? event.user_id;
  const by = event.actor_id ? (names.get(event.actor_id) ?? event.actor_id) : "";
  return (
    <li className="bg-card grid gap-2 rounded-xl border px-3.5 py-3">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-medium">
          {KIND_LABEL[event.kind]}
          {showPerson && ` ${who}`}
        </span>
        <StatusBadge tone={tone}>{label}</StatusBadge>
      </div>
      <p className="text-muted-foreground text-xs">
        {sourceLabel(event.source)}
        {by && event.actor_id !== "scim" && ` · by ${by}`}
        {event.created_at && ` · ${ago(event.created_at)}`}
      </p>
      {event.reason && <p className="text-sm leading-relaxed">{event.reason}</p>}
      {event.steps && event.steps.length > 0 && (
        <ol className="border-border ms-1 grid gap-1.5 border-s ps-3">
          {event.steps.map((step) => (
            <li key={step.key} className="relative text-xs">
              <i className="bg-primary absolute top-1.5 -left-[15.5px] size-1.5 rounded-full" aria-hidden />
              <span className="text-foreground">{step.title}</span>
              {step.created_at && <span className="text-faint"> · {ago(step.created_at)}</span>}
            </li>
          ))}
        </ol>
      )}
    </li>
  );
}

export function TimelineDialog({ person, directory, onClose }: { person: Person; directory: DirectoryView; onClose: () => void }) {
  const { data, error } = usePolled(() => api<LifecycleEvent[]>(`/lifecycle/people/${encodeURIComponent(person.user_id)}`), [person.user_id]);
  const names = new Map(directory.people.map((item) => [item.user_id, item.display_name]));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{person.display_name}: lifecycle</DialogTitle>
          <DialogDescription>Every onboarding, move and offboarding, with each step as it finished.</DialogDescription>
        </DialogHeader>
        <ErrorText>{error}</ErrorText>
        {!data && !error && <div className="bg-muted h-20 animate-pulse rounded-xl" />}
        {data && !data.length && <Empty icon={HistoryIcon} title="No lifecycle events yet" />}
        {data && data.length > 0 && (
          <ol className="grid max-h-[55vh] gap-2.5 overflow-y-auto pe-1">
            {data.map((event) => (
              <EventCard key={event.event_id} event={event} names={names} />
            ))}
          </ol>
        )}
        <DialogFooter>
          <Button className="rounded-full" onClick={onClose}>
            Close
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
