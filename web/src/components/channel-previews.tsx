import { EyeIcon, HashIcon, MailIcon, MessageSquareTextIcon, WebhookIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import type { CardElement, ChannelKey, EmailPayload, PreviewPayload, SlackBlock, SlackPayload, SmsPayload, TeamsPayload, WebhookEvent } from "@/lib/channels";
import { cn } from "@/lib/utils";

const EMOJI: Record<string, string> = {
  ":rotating_light:": "🚨",
  ":hourglass_flowing_sand:": "⏳",
  ":white_check_mark:": "✅",
  ":no_entry:": "⛔",
  ":information_source:": "ℹ️",
};

const TEAMS_COLORS: Record<string, string> = {
  Attention: "#C4314B",
  Warning: "#835B00",
  Good: "#237B4B",
  Accent: "#5B5FC7",
};

export function ChannelMark({ channel, className }: { channel: ChannelKey; className?: string }) {
  const base = "flex size-7 shrink-0 items-center justify-center rounded-lg text-white";
  if (channel === "slack") return <span className={cn(base, "bg-[#4A154B]", className)} aria-hidden><HashIcon className="size-4" /></span>;
  if (channel === "teams") return <span className={cn(base, "bg-[#4B53BC] text-sm font-semibold", className)} aria-hidden>T</span>;
  if (channel === "email") return <span className={cn(base, "bg-foreground text-background", className)} aria-hidden><MailIcon className="size-4" /></span>;
  if (channel === "webhook") return <span className={cn(base, "bg-signal", className)} aria-hidden><WebhookIcon className="size-4" /></span>;
  if (channel === "sms") return <span className={cn(base, "bg-[#F22F46]", className)} aria-hidden><MessageSquareTextIcon className="size-4" /></span>;
  return <span className={cn(base, "bg-muted text-muted-foreground border", className)} aria-hidden><EyeIcon className="size-4" /></span>;
}

function plain(text: string) {
  return text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
}

function emoji(text: string) {
  return text.replace(/:[a-z_]+:/g, (code) => EMOJI[code] ?? code);
}

function Mrkdwn({ text }: { text: string }) {
  const lines = plain(text).split("\n");
  return (
    <>
      {lines.map((line, row) => (
        <span key={`${row}-${line}`} className="block">
          {line.split(/(\*[^*\n]+\*)/g).map((part, index) =>
            part.length > 2 && part.startsWith("*") && part.endsWith("*") ? <b key={`${index}-${part}`} className="font-semibold">{part.slice(1, -1)}</b> : part,
          )}
        </span>
      ))}
    </>
  );
}

function Window({ channel, label, children, className }: { channel: ChannelKey; label: string; children: ReactNode; className?: string }) {
  return (
    <figure className={cn("bg-background overflow-hidden rounded-xl border shadow-xs", className)}>
      <figcaption className="text-muted-foreground bg-muted/40 flex items-center gap-2 border-b px-3 py-2 text-xs">
        <ChannelMark channel={channel} className="size-5 rounded-md [&_svg]:size-3" />
        <span className="truncate">{label}</span>
      </figcaption>
      {children}
    </figure>
  );
}

function SlackBlockView({ block }: { block: SlackBlock }) {
  if (block.type === "header" && block.text) return <p className="text-[15px] leading-snug font-bold">{emoji(plain(block.text.text))}</p>;
  if (block.type === "section") {
    return (
      <div className="grid gap-2">
        {block.text && <p className="text-sm leading-relaxed"><Mrkdwn text={block.text.text} /></p>}
        {block.fields && block.fields.length > 0 && (
          <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            {block.fields.map((field) => <p key={field.text} className="min-w-0 break-words"><Mrkdwn text={field.text} /></p>)}
          </div>
        )}
      </div>
    );
  }
  if (block.type === "actions") {
    return (
      <div className="flex flex-wrap gap-2">
        {(block.elements || []).map((element) => {
          const label = typeof element.text === "string" ? element.text : element.text?.text ?? "";
          return (
            <a key={label} href={element.url} target="_blank" rel="noreferrer" className="rounded-md bg-[#007A5A] px-3 py-1.5 text-[13px] font-semibold text-white hover:bg-[#148567]">
              {label}
            </a>
          );
        })}
      </div>
    );
  }
  if (block.type === "context") {
    return (
      <p className="text-muted-foreground text-xs">
        {(block.elements || []).map((element) => (typeof element.text === "string" ? plain(element.text) : "")).join(" ")}
      </p>
    );
  }
  return null;
}

export function SlackFrame({ payload, where }: { payload: SlackPayload; where: string }) {
  return (
    <Window channel="slack" label={`Slack · ${where}`}>
      <div className="flex gap-3 p-4">
        <span className="bg-foreground text-background flex size-9 shrink-0 items-center justify-center rounded-lg" aria-hidden>
          <svg width="18" height="18" viewBox="0 0 32 32"><rect x="3" y="3" width="26" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="3.4" /><circle cx="16" cy="16" r="5" fill="currentColor" /></svg>
        </span>
        <div className="grid min-w-0 flex-1 gap-2.5">
          <p className="flex items-center gap-1.5 text-sm">
            <b className="font-bold">Antara</b>
            <span className="bg-muted text-muted-foreground rounded px-1 text-[10px] font-semibold">APP</span>
          </p>
          {payload.blocks.map((block, index) => <SlackBlockView key={`${block.type}-${index}`} block={block} />)}
        </div>
      </div>
    </Window>
  );
}

function CardText({ element }: { element: CardElement }) {
  const size = element.size === "Large" ? "text-lg leading-snug" : element.size === "Small" ? "text-xs" : "text-sm leading-relaxed";
  return (
    <p
      className={cn(size, element.weight === "Bolder" && "font-semibold", element.isSubtle && "text-muted-foreground", element.color && "tracking-wide")}
      style={element.color ? { color: TEAMS_COLORS[element.color] } : undefined}
    >
      {element.text}
    </p>
  );
}

export function TeamsFrame({ payload, where }: { payload: TeamsPayload; where: string }) {
  const card = payload.attachments[0]?.content;
  if (!card) return null;
  return (
    <Window channel="teams" label={`Microsoft Teams · ${payload.recipient ? `chat with ${payload.recipient}` : where}`}>
      <div className="p-4">
        <p className="text-muted-foreground mb-2 text-xs"><b className="text-foreground font-semibold">Antara</b> via Workflows</p>
        <div className="grid gap-2.5 rounded-lg border border-t-4 border-t-[#5B5FC7] p-4">
          {card.body.map((element, index) =>
            element.type === "FactSet" ? (
              <dl key={`facts-${index}`} className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                {(element.facts || []).map((fact) => (
                  <div key={fact.title} className="contents">
                    <dt className="font-semibold">{fact.title}</dt>
                    <dd className="text-muted-foreground min-w-0 break-words">{fact.value}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <CardText key={`text-${index}`} element={element} />
            ),
          )}
          {(card.actions || []).length > 0 && (
            <div className="mt-1 flex gap-2 border-t pt-3">
              {(card.actions || []).map((action) => (
                <a key={action.title} href={action.url} target="_blank" rel="noreferrer" className="flex-1 rounded-md border px-3 py-1.5 text-center text-sm font-semibold text-[#5B5FC7] hover:bg-[#5B5FC7]/10">
                  {action.title}
                </a>
              ))}
            </div>
          )}
        </div>
      </div>
    </Window>
  );
}

export function EmailFrame({ payload }: { payload: EmailPayload }) {
  const [view, setView] = useState<"html" | "text">("html");
  return (
    <Window channel="email" label={`Email · ${payload.to}`}>
      <div className="grid gap-0.5 border-b px-4 py-3 text-sm">
        <p><span className="text-muted-foreground inline-block w-16">From</span>Antara IT</p>
        <p><span className="text-muted-foreground inline-block w-16">To</span>{payload.to}</p>
        <p className="flex items-center gap-2">
          <span className="text-muted-foreground inline-block w-16 shrink-0">Subject</span>
          <b className="min-w-0 flex-1 truncate font-semibold">{payload.subject}</b>
          <span role="group" aria-label="Email part" className="bg-muted flex shrink-0 rounded-full p-0.5 text-xs">
            {(["html", "text"] as const).map((key) => (
              <button
                key={key}
                type="button"
                aria-pressed={view === key}
                onClick={() => setView(key)}
                className={cn("text-muted-foreground rounded-full px-2.5 py-0.5", view === key && "bg-background text-foreground shadow-xs")}
              >
                {key === "html" ? "HTML" : "Plain text"}
              </button>
            ))}
          </span>
        </p>
      </div>
      {view === "html" ? (
        <iframe title={`Email preview: ${payload.subject}`} sandbox="" srcDoc={payload.html} className="h-[26rem] w-full bg-white" />
      ) : (
        <pre className="text-muted-foreground max-h-[26rem] overflow-auto p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap">{payload.text}</pre>
      )}
    </Window>
  );
}

export function WebhookFrame({ event }: { event: WebhookEvent }) {
  return (
    <Window channel="webhook" label="Signed webhook · POST">
      <div className="text-muted-foreground grid gap-0.5 border-b px-4 py-3 font-mono text-[11px]">
        <p>Content-Type: application/json</p>
        <p>X-Antara-Delivery: {event.id}</p>
        <p>X-Antara-Signature: t=…,v1=hmac-sha256(secret, "t.body")</p>
      </div>
      <pre className="max-h-[22rem] overflow-auto p-4 font-mono text-xs leading-relaxed">{JSON.stringify(event, null, 2)}</pre>
    </Window>
  );
}

export function SmsFrame({ payload }: { payload: SmsPayload }) {
  const segments = payload.body.length <= 160 ? 1 : Math.ceil(payload.body.length / 153);
  return (
    <Window channel="sms" label={`Text message to ${payload.to || "an on-call phone"}`}>
      <div className="bg-muted/30 px-4 py-5">
        <p className="bg-accent text-foreground max-w-[18rem] rounded-2xl rounded-bl-md px-3.5 py-2.5 text-sm leading-relaxed break-words">{payload.body}</p>
        <p className="text-faint mt-1.5 text-[11px]">{payload.body.length} characters · {segments} segment{segments === 1 ? "" : "s"}</p>
      </div>
    </Window>
  );
}

export function PreviewFrames({ payload }: { payload: PreviewPayload }) {
  const { renders, intent, audience } = payload;
  const chats = [renders.slack && "slack", renders.teams && "teams"].filter(Boolean) as ("slack" | "teams")[];
  const [chat, setChat] = useState<"slack" | "teams">(chats[0] ?? "slack");
  const where = intent === "dm" ? `direct message to ${audience}` : audience;
  if (renders.email) return <EmailFrame payload={renders.email} />;
  if (renders.webhook) return <WebhookFrame event={renders.webhook} />;
  if (renders.sms) return <SmsFrame payload={renders.sms} />;
  return (
    <div className="grid gap-2">
      {chats.length > 1 && (
        <div role="group" aria-label="Chat app" className="bg-card flex w-fit gap-0.5 rounded-full border p-0.5">
          {chats.map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={chat === key}
              onClick={() => setChat(key)}
              className={cn("text-muted-foreground hover:text-foreground h-7 rounded-full px-3 text-xs font-medium", chat === key && "bg-accent text-foreground")}
            >
              {key === "slack" ? "Slack" : "Teams"}
            </button>
          ))}
        </div>
      )}
      {chat === "slack" && renders.slack && <SlackFrame payload={renders.slack} where={where} />}
      {chat === "teams" && renders.teams && <TeamsFrame payload={renders.teams} where={where} />}
    </div>
  );
}
