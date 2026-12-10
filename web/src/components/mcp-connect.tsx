import { CheckIcon, CopyIcon, PlugZapIcon, ShieldCheckIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { useCopyToClipboard } from "@/hooks/use-copy-to-clipboard";
import { mcpSetup } from "@/lib/mcp";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

function CopyBlock({ text, label, wrap = false }: { text: string; label: string; wrap?: boolean }) {
  const { isCopied, copyToClipboard } = useCopyToClipboard();
  return (
    <div className="bg-muted flex min-w-0 items-start gap-2 rounded-xl border py-2 ps-3 pe-1.5">
      <pre className={cn("text-foreground/85 min-w-0 flex-1 overflow-x-auto py-1 font-mono text-xs leading-relaxed", wrap ? "whitespace-pre-wrap break-all" : "whitespace-pre")}>{text}</pre>
      <Button type="button" size="sm" variant="ghost" className="h-7 shrink-0 rounded-full px-2.5 text-xs" aria-label={`Copy ${label}`} onClick={() => copyToClipboard(text)}>
        {isCopied ? <CheckIcon className="text-signal" /> : <CopyIcon />}
        {isCopied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}

function Step({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1.5">
      <h3 className="text-sm font-medium">{title}</h3>
      {children}
    </section>
  );
}

export function McpConnect({ label, approvals = false, compact = false }: { label: string; approvals?: boolean; compact?: boolean }) {
  const { config, identity } = useSession();
  if (!config || !identity) return null;
  const setup = mcpSetup(config.mode, window.location.origin, identity);
  return (
    <Dialog>
      <DialogTrigger asChild>
        {compact ? (
          <button type="button" aria-label={label} title={label} className="text-faint hover:text-primary hover:bg-accent inline-flex h-7 items-center gap-1.5 rounded-full px-2 text-xs transition-colors">
            <PlugZapIcon className="size-3.5" />
            <span className="hidden sm:inline">{label}</span>
          </button>
        ) : (
          <Button type="button" variant="outline" size="sm" className="rounded-full">
            <PlugZapIcon /> {label}
          </Button>
        )}
      </DialogTrigger>
      <DialogContent className="max-h-[calc(100svh-2rem)] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Connect an AI assistant</DialogTitle>
          <DialogDescription>
            Antara speaks the Model Context Protocol (MCP). Point Claude or any MCP client at this endpoint to look people up, request access and {approvals ? "approve or reject requests" : "decide approvals"} from there.
          </DialogDescription>
        </DialogHeader>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4">
          <Step title="Endpoint">
            <CopyBlock text={setup.url} label="endpoint URL" />
          </Step>
          <Step title="Claude Code">
            <p className="text-muted-foreground text-xs">Run this in a terminal, then start Claude Code and type /mcp to check it is connected.</p>
            <CopyBlock text={setup.claudeCode} label="Claude Code command" wrap />
          </Step>
          <Step title="Claude Desktop">
            <p className="text-muted-foreground text-xs">Open Settings, Developer, Edit Config. Add this to claude_desktop_config.json and restart Claude. It needs Node.js for npx.</p>
            <CopyBlock text={setup.desktop} label="Claude Desktop config" />
          </Step>
          <p className="text-muted-foreground text-xs leading-relaxed">{setup.credentials}</p>
          {approvals && (
            <p className="text-muted-foreground text-xs leading-relaxed">
              Then ask: "What approvals are waiting for me?" It lists them with list_approvals and records your decision with decide_approval.
            </p>
          )}
          <p className="bg-accent/60 text-foreground/85 flex items-start gap-2 rounded-xl px-3 py-2.5 text-xs leading-relaxed">
            <ShieldCheckIcon className="text-signal mt-0.5 size-3.5 shrink-0" />
            {setup.actsAs}
          </p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
