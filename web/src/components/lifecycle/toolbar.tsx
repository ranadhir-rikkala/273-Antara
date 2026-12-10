import { ActivityIcon, UserPlusIcon } from "lucide-react";
import { useState } from "react";
import type { DirectoryView } from "@/components/org/model";
import { Empty, ErrorText } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { api } from "@/lib/api";
import { usePolled } from "@/lib/session";
import { LifecycleDialog } from "./lifecycle-dialog";
import type { LifecycleView } from "./model";
import { EventCard } from "./timeline";

export function LifecycleToolbar({ directory }: { directory: DirectoryView }) {
  const { data, error } = usePolled(() => api<LifecycleView>("/lifecycle"));
  const [onboarding, setOnboarding] = useState(false);
  const [activity, setActivity] = useState(false);
  const names = new Map(directory.people.map((item) => [item.user_id, item.display_name]));
  const running = data?.events.filter((event) => event.status === "RUNNING").length ?? 0;
  if (!data) return null;

  return (
    <>
      {data.events.length > 0 && (
        <Button variant="outline" className="rounded-full" onClick={() => setActivity(true)}>
          <ActivityIcon />
          Lifecycle
          {running > 0 && <span className="bg-waiting/15 text-waiting rounded-full px-1.5 text-xs font-semibold">{running}</span>}
        </Button>
      )}
      {data.can_onboard && (
        <Button className="rounded-full" onClick={() => setOnboarding(true)}>
          <UserPlusIcon />
          Onboard
        </Button>
      )}
      {onboarding && <LifecycleDialog kind="joiner" person={null} directory={directory} onClose={() => setOnboarding(false)} />}
      <Sheet open={activity} onOpenChange={setActivity}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>Joiners, movers and leavers</SheetTitle>
            <SheetDescription>Started here, by the assistant, or by the identity provider over SCIM.</SheetDescription>
          </SheetHeader>
          <div className="grid gap-4 px-4 pb-6">
            <ErrorText>{error}</ErrorText>
            {data.events.length ? (
              <ol className="grid gap-2.5">
                {data.events.map((event) => (
                  <EventCard key={event.event_id} event={event} names={names} showPerson />
                ))}
              </ol>
            ) : (
              <Empty icon={ActivityIcon} title="Nothing has happened yet" />
            )}
            {data.policies.length > 0 && (
              <section className="grid gap-2">
                <h3 className="text-faint text-[11px] font-medium tracking-[0.12em] uppercase">Birthright access</h3>
                <ul className="grid gap-1">
                  {data.policies.map((policy) => (
                    <li key={policy.policy_id} className="flex items-baseline justify-between gap-3 text-sm">
                      <span>{policy.department || policy.group}</span>
                      <span className="text-muted-foreground text-xs">
                        {policy.role} on {policy.resource ?? policy.resource_id}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
