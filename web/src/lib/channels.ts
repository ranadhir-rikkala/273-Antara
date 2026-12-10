export type ChannelKey = "slack" | "teams" | "email" | "sms" | "webhook" | "preview";
export type DeliveryStatus = "PENDING" | "SENT" | "FAILED" | "SKIPPED";

export type ChannelStats = Record<DeliveryStatus, number> & { last_sent_at: string | null; last_error: string | null };

export type ChannelCard = {
  key: ChannelKey;
  name: string;
  configured: boolean;
  live: boolean;
  hints: string[];
  reach: string[];
  env: string[];
  steps: { title: string; detail: string }[];
  command: string;
  stats: ChannelStats;
};

export type Dispatcher = { replica_id: string; host: string; started_at: string; last_seen: string };

export type RoutingRow = {
  key: string;
  label: string;
  description: string;
  mandatory: boolean;
  chat: boolean;
  email: boolean;
  room: string | null;
  webhook: boolean;
};

export type IntegrationsView = {
  dispatchers: Dispatcher[];
  channels: ChannelCard[];
  rooms: Record<string, string>;
  routing: RoutingRow[];
  command: string;
  window_hours: number;
};

export type DeliveryRow = {
  delivery_id: number;
  notification_id: number | null;
  channel: ChannelKey;
  target: string;
  category: string;
  title: string;
  status: DeliveryStatus;
  attempts: number;
  last_error: string | null;
  claimed_by: string | null;
  in_flight: boolean;
  created_at: string;
  next_attempt_at: string;
  sent_at: string | null;
};

export type SlackBlock = {
  type: string;
  text?: { type: string; text: string };
  fields?: { type: string; text: string }[];
  elements?: { type: string; text?: string | { text: string }; url?: string }[];
};
export type SlackPayload = { text: string; blocks: SlackBlock[] };

export type CardElement = {
  type: string;
  text?: string;
  size?: string;
  weight?: string;
  color?: string;
  isSubtle?: boolean;
  facts?: { title: string; value: string }[];
};
export type TeamsPayload = {
  type: string;
  recipient?: string;
  attachments: { contentType: string; content: { body: CardElement[]; actions?: { type: string; title: string; url: string }[] } }[];
};

export type EmailPayload = { to: string; subject: string; text: string; html: string };
export type WebhookEvent = Record<string, unknown> & { id: string; type: string; title: string };
export type SmsPayload = { to: string; body: string };

export type Renders = { slack?: SlackPayload; teams?: TeamsPayload; email?: EmailPayload; webhook?: WebhookEvent; sms?: SmsPayload };
export type PreviewPayload = { intent: "dm" | "room" | "email" | "event" | "sms"; audience: string; renders: Renders };

export type PreviewRow = {
  delivery_id: number;
  target: string;
  category: string;
  title: string;
  status: DeliveryStatus;
  payload: PreviewPayload;
  created_at: string;
};

export type PreferenceCell = { enabled: boolean; default: boolean; locked: boolean };
export type PreferenceRow = {
  key: string;
  label: string;
  description: string;
  mandatory: boolean;
  room: string | null;
  channels: Record<"chat" | "email", PreferenceCell>;
};
export type PreferencesView = { email: string; channels: { key: "chat" | "email"; label: string }[]; categories: PreferenceRow[] };

export const CATEGORY_LABELS: Record<string, string> = {
  approval_waiting: "Approval waiting",
  security_escalation: "Security escalation",
  incident: "Incident",
  access_update: "Access update",
  role_change: "Role change",
  test: "Connection test",
  alert: "Alert",
};

export const CHANNEL_NAMES: Record<ChannelKey, string> = {
  slack: "Slack",
  teams: "Teams",
  email: "Email",
  sms: "SMS",
  webhook: "Webhook",
  preview: "Preview",
};

export function audienceOf(target: string): string {
  return target.replace(/^(dm|email|sms):/, "");
}
