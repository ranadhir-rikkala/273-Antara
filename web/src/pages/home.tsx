import { HouseIcon } from "lucide-react";
import { useState, type ComponentType } from "react";
import { AuditHome } from "@/components/home/audit";
import { BusinessHome } from "@/components/home/business";
import { DeskHome } from "@/components/home/desk";
import { MyHome } from "@/components/home/me";
import { OperatorHome } from "@/components/home/operator";
import { SecurityHome } from "@/components/home/security";
import { TeamHome } from "@/components/home/team";
import { Delta, Num, StatusIcon } from "@/components/num";
import { Filter, Page } from "@/components/page";
import { chosen, PERSONAS, personasFor, type Persona } from "@/lib/personas";
import { useSession } from "@/lib/session";

export { HouseIcon as HomeIcon };

const HOMES: Record<Persona, ComponentType> = {
  security: SecurityHome,
  operator: OperatorHome,
  desk: DeskHome,
  auditor: AuditHome,
  executive: BusinessHome,
  manager: TeamHome,
  employee: MyHome,
};
const WINDOWS: Record<Persona, string> = {
  security: "Last 7 days",
  operator: "Live · last 24 hours",
  desk: "Last 7 days",
  auditor: "Last 30 days",
  executive: "Business impact window",
  manager: "Now · company trends over 7 days",
  employee: "Now",
};
const SAVED = "antara.home";

function saved(user: string): string | null {
  try {
    return sessionStorage.getItem(`${SAVED}.${user}`);
  } catch {
    return null;
  }
}

function keep(user: string, persona: Persona) {
  try {
    sessionStorage.setItem(`${SAVED}.${user}`, persona);
  } catch {
    return;
  }
}

function greeting(hour: number): string {
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

function named(user: string): string {
  return user.charAt(0).toUpperCase() + user.slice(1);
}

function NumeralKey() {
  return (
    <footer className="text-faint mt-10 flex flex-wrap items-center gap-x-4 gap-y-1.5 border-t pt-4 text-[11px]" aria-label="How to read the numbers">
      <span>Reading the numbers:</span>
      <span><Num value={1240} kind="money" /> money</span>
      <span><Num value={600} kind="duration" /> time</span>
      <span><Num value={0.84} kind="percent" /> share</span>
      <span><Num value={12} /> count</span>
      <Delta change={{ trend: "up", tone: "good", text: "better", verdict: "better" }} className="text-[11px]" />
      <Delta change={{ trend: "down", tone: "bad", text: "worse", verdict: "worse" }} className="text-[11px]" />
      <span className="inline-flex items-center gap-1"><StatusIcon tone="warn" /> needs a look</span>
      <span className="inline-flex items-center gap-1"><StatusIcon tone="bad" /> urgent</span>
      <span>Arrows show direction; colour shows whether that is good for the measure.</span>
    </footer>
  );
}

export function HomePage() {
  const { identity } = useSession();
  const user = identity?.user || "";
  const groups = identity?.groups || [];
  const [picked, setPicked] = useState<string | null>(() => saved(user));
  const persona = chosen(groups, picked);
  const open = personasFor(groups);
  const about = PERSONAS.find((item) => item.key === persona);
  const Home = HOMES[persona];
  const [hour] = useState(() => new Date().getHours());
  return (
    <Page className="max-w-7xl">
      <header className="mb-7 flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
        <div className="grid gap-1">
          <p className="text-faint flex items-center gap-2 text-[11px] font-medium tracking-[0.12em] uppercase">
            <i className="live-dot bg-signal size-1.5 rounded-full" aria-hidden />
            Home · {WINDOWS[persona]}
          </p>
          <h1 className="font-display text-[2rem] leading-[1.1] font-[560] tracking-[-0.015em]">
            {greeting(hour)}, {named(user)}
          </h1>
          <p className="text-muted-foreground text-sm">{about?.job}</p>
        </div>
        {open.length > 1 && (
          <div className="grid justify-items-end gap-1">
            <span className="text-faint text-[11px]">View as</span>
            <Filter
              value={persona}
              onChange={(next) => {
                setPicked(next);
                keep(user, next);
              }}
              options={open.map((key) => [key, PERSONAS.find((item) => item.key === key)?.label || key])}
            />
          </div>
        )}
      </header>
      <Home key={persona} />
      <NumeralKey />
    </Page>
  );
}
