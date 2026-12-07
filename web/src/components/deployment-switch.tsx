import { CloudIcon, ServerIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

type PeerHealth = "checking" | "up" | "down";

/** Every request is served by one deployment; the other stays warm. One click moves you to it, as the same person, on the same page. */
export function usePeerHealth(url?: string): PeerHealth {
  const [health, setHealth] = useState<PeerHealth>("checking");
  useEffect(() => {
    if (!url) return;
    let stopped = false;
    const check = async () => {
      try {
        const response = await fetch(`${url}/healthz`, { cache: "no-store", signal: AbortSignal.timeout(4000) });
        if (!stopped) setHealth(response.ok ? "up" : "down");
      } catch {
        if (!stopped) setHealth("down");
      }
    };
    check();
    const timer = setInterval(check, 10000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [url]);
  return health;
}

export function switchTo(url: string, user?: string) {
  const query = user ? `?as=${encodeURIComponent(user)}` : "";
  location.href = `${url}/${query}${location.hash}`;
}

const ICONS: Record<string, typeof CloudIcon> = { GKE: CloudIcon, VM: ServerIcon };

export function DeploymentSwitch({ className }: { className?: string }) {
  const { config, identity } = useSession();
  const peer = config?.peer;
  const health = usePeerHealth(peer?.url);
  if (!config?.deployment || !peer) return null;
  const options = [config.deployment, peer.name].sort((a, b) => (a === "GKE" ? -1 : b === "GKE" ? 1 : a.localeCompare(b)));
  return (
    <div className={cn("bg-background/40 rounded-xl border p-1", className)}>
      <div className="text-faint flex items-center justify-between px-1.5 pt-0.5 pb-1 text-[11px]">
        <span>Serving from</span>
        <span>{health === "up" ? `${peer.name} on standby` : health === "down" ? `${peer.name} unreachable` : "checking standby…"}</span>
      </div>
      <div role="radiogroup" aria-label="Deployment" className="grid grid-cols-2 gap-1">
        {options.map((name) => {
          const current = name === config.deployment;
          const Icon = ICONS[name] || CloudIcon;
          const dot = current ? "bg-signal" : health === "up" ? "bg-signal/60" : health === "down" ? "bg-destructive" : "bg-faint";
          return (
            <button
              key={name}
              type="button"
              role="radio"
              aria-checked={current}
              disabled={current}
              title={current ? `You are on ${name}` : `Switch to ${name} (${peer.url})`}
              onClick={() => !current && switchTo(peer.url, identity?.user)}
              className={cn(
                "flex h-9 items-center justify-center gap-2 rounded-lg text-sm font-medium transition-colors",
                current ? "bg-foreground text-background shadow-sm" : "text-muted-foreground hover:bg-sidebar-accent hover:text-foreground",
              )}
            >
              <Icon className="size-4" />
              {name}
              <i className={cn("size-1.5 rounded-full", dot)} aria-hidden />
            </button>
          );
        })}
      </div>
    </div>
  );
}
