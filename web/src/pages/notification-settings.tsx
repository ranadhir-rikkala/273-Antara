import { BellIcon, LockIcon } from "lucide-react";
import { useState } from "react";
import { ErrorText, List, Page, PageHeader, StatusBadge } from "@/components/page";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import type { PreferenceCell, PreferenceRow, PreferencesView } from "@/lib/channels";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";

type ChannelKey = "chat" | "email";

const ROOM_NOTES: Record<string, string> = {
  security: "Also posted once to the private #security channel for security leads",
  ops: "Also posted once to #it-ops for the operations team",
};

function Switch({ on, locked, label, onChange }: { on: boolean; locked: boolean; label: string; onChange: (on: boolean) => void }) {
  const control = (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      aria-disabled={locked}
      onClick={() => !locked && onChange(!on)}
      className={cn(
        "focus-visible:ring-ring/50 relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors outline-none focus-visible:ring-3",
        on ? "bg-primary border-transparent" : "bg-muted",
        locked && "cursor-not-allowed opacity-70",
      )}
    >
      <span className={cn("bg-background flex size-4 items-center justify-center rounded-full shadow-xs transition-transform", on ? "translate-x-4" : "translate-x-0.5")}>
        {locked && <LockIcon className="text-muted-foreground size-2.5" />}
      </span>
    </button>
  );
  if (!locked) return control;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{control}</TooltipTrigger>
      <TooltipContent>Required: security leads always hear about escalations this way.</TooltipContent>
    </Tooltip>
  );
}

export function NotificationSettingsPage() {
  const { data, error } = usePolled(() => api<PreferencesView>("/me/notification-preferences"));
  const [view, setView] = useState<PreferencesView | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const change = async (row: PreferenceRow, channel: ChannelKey, enabled: boolean) => {
    const key = `${row.key}:${channel}`;
    setSaving(key);
    setSaved(false);
    setProblem(null);
    setView((current) => {
      const base = current ?? data;
      return (
        base && {
          ...base,
          categories: base.categories.map((item) =>
            item.key === row.key ? { ...item, channels: { ...item.channels, [channel]: { ...item.channels[channel], enabled } } } : item,
          ),
        }
      );
    });
    try {
      const fresh = await api<PreferencesView>("/me/notification-preferences", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ changes: [{ category: row.key, channel, enabled }] }),
      });
      setView(fresh);
      setSaved(true);
    } catch (failure) {
      setProblem((failure as Error).message);
      setView(null);
    } finally {
      setSaving(null);
    }
  };

  const shown = view ?? data;
  return (
    <Page>
      <PageHeader title="Notification settings">
        {saving ? <StatusBadge tone="warn">Saving</StatusBadge> : saved ? <StatusBadge tone="good">Saved</StatusBadge> : null}
      </PageHeader>
      <p className="text-muted-foreground -mt-4 mb-7 max-w-2xl text-sm leading-relaxed">
        Every notice always shows under the bell in Antara. Choose which ones also reach you in Slack or Teams and by email.{" "}
        {shown &&
          (shown.email ? (
            <>Email goes to <span className="text-foreground font-medium">{shown.email}</span>, the address in the directory.</>
          ) : (
            <>You have no address in the directory, so nothing reaches you outside Antara.</>
          ))}
      </p>
      <ErrorText>{error || problem}</ErrorText>
      {shown && (
        <List>
          <li className="text-faint hidden grid-cols-[1fr_6rem_7rem_5rem] items-center gap-3 px-4 py-2.5 text-xs sm:grid">
            <span>Notice</span>
            <span className="text-center">In Antara</span>
            {shown.channels.map((channel) => <span key={channel.key} className="text-center">{channel.label}</span>)}
          </li>
          {shown.categories.map((row) => (
            <li key={row.key} className="grid grid-cols-3 items-center gap-x-3 gap-y-2 px-4 py-3.5 sm:grid-cols-[1fr_6rem_7rem_5rem]">
              <div className="col-span-3 min-w-0 sm:col-span-1">
                <p className="flex flex-wrap items-center gap-1.5 text-sm font-medium">
                  {row.label}
                  {row.mandatory && <span className="text-waiting inline-flex items-center gap-0.5 text-[11px] font-normal"><LockIcon className="size-3" />Required</span>}
                </p>
                <p className="text-muted-foreground text-xs">{row.description}</p>
                {row.room && ROOM_NOTES[row.room] && <p className="text-faint mt-0.5 text-[11px]">{ROOM_NOTES[row.room]}</p>}
              </div>
              <span className="text-muted-foreground flex items-center justify-center gap-1 text-xs max-sm:justify-start">
                <BellIcon className="size-3.5" /> Always
              </span>
              {shown.channels.map((channel) => {
                const cell: PreferenceCell = row.channels[channel.key];
                return (
                  <span key={channel.key} className="flex items-center justify-center gap-2 max-sm:justify-start">
                    <span className="text-muted-foreground text-xs sm:hidden">{channel.label}</span>
                    <Switch
                      on={cell.enabled}
                      locked={cell.locked}
                      label={`${row.label} by ${channel.label}`}
                      onChange={(enabled) => change(row, channel.key, enabled)}
                    />
                  </span>
                );
              })}
            </li>
          ))}
        </List>
      )}
      <p className="text-faint mt-4 text-xs">
        Antara reaches you in Slack or Teams by your directory email. Until your team connects them, messages are kept in the Integrations preview instead.
      </p>
    </Page>
  );
}
