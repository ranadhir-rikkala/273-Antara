import { RotateCcwIcon } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { compact } from "@/components/insights/format";
import { Num } from "@/components/num";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { Pane, Standalone } from "./impact";
import { DAYS, DEFAULTS, hours, LIMITS, money, type Impact, type Settings, useImpact } from "./impact-data";

const WORK_HOURS_PER_YEAR = 1800;

function NumberField({
  label, hint, value, limits, prefix, suffix, onCommit,
}: {
  label: string;
  hint: string;
  value: number;
  limits: readonly [number, number];
  prefix?: string;
  suffix?: string;
  onCommit: (value: number) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState(String(value));
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    setSeen(value);
    setDraft(String(value));
  }
  const [low, high] = limits;
  const parsed = Number(draft);
  const valid = draft.trim() !== "" && Number.isFinite(parsed) && parsed >= low && parsed <= high;
  useEffect(() => {
    if (!valid || parsed === value) return;
    const timer = setTimeout(() => onCommit(parsed), 450);
    return () => clearTimeout(timer);
  }, [valid, parsed, value, onCommit]);
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={id} className="text-xs font-medium">{label}</label>
      <div className="relative">
        {prefix && <span className="text-muted-foreground pointer-events-none absolute inset-y-0 start-2.5 flex items-center text-sm">{prefix}</span>}
        <Input
          id={id}
          type="number"
          inputMode="decimal"
          min={low}
          max={high}
          value={draft}
          aria-invalid={!valid}
          aria-describedby={`${id}-hint`}
          onChange={(event) => setDraft(event.target.value)}
          className={cn("h-9 tabular-nums", prefix && "ps-6", suffix && "pe-14")}
        />
        {suffix && <span className="text-muted-foreground pointer-events-none absolute inset-y-0 end-2.5 flex items-center text-xs">{suffix}</span>}
      </div>
      <span id={`${id}-hint`} className={cn("text-[11px]", valid ? "text-faint" : "text-destructive")}>
        {valid ? hint : `Enter a number from ${compact(low)} to ${compact(high)}`}
      </span>
    </div>
  );
}

function projection(data: Impact, people: number) {
  const days = DAYS[data.window];
  const each = data.adoption.active_people ? data.savings.hours_total / data.adoption.active_people : 0;
  const yearly = each * people * (365 / days);
  return { days, each, yearly, money: yearly * data.assumptions.hourly_cost, staff: yearly / WORK_HOURS_PER_YEAR };
}

function Calculator({ data, settings, update }: { data: Impact; settings: Settings; update: (patch: Partial<Settings>) => void }) {
  const people = settings.headcount ?? data.adoption.people;
  const result = projection(data, people);
  const { assumptions } = data;
  const changed = settings.headcount !== null || settings.minutesPerTicket !== DEFAULTS.minutesPerTicket || settings.hourlyCost !== DEFAULTS.hourlyCost;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <div className="grid content-start gap-4">
        <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-1">
          <NumberField
            label="People at the company"
            hint={settings.headcount === null ? `${data.adoption.people} in the directory` : "your own number"}
            value={people}
            limits={LIMITS.headcount}
            suffix="people"
            onCommit={(headcount) => update({ headcount: headcount === data.adoption.people ? null : headcount })}
          />
          <NumberField
            label="Minutes per desk ticket"
            hint="triage, reply and follow-up"
            value={settings.minutesPerTicket}
            limits={LIMITS.minutesPerTicket}
            suffix="minutes"
            onCommit={(minutesPerTicket) => update({ minutesPerTicket })}
          />
          <NumberField
            label="Cost of an hour"
            hint="salary, benefits and overhead"
            value={settings.hourlyCost}
            limits={LIMITS.hourlyCost}
            prefix="$"
            suffix="per hour"
            onCommit={(hourlyCost) => update({ hourlyCost })}
          />
        </div>
        <p className="text-faint text-[11px]">
          Fixed in this view: an approval costs a manager {assumptions.minutes_per_approval} min, setting up access by hand costs{" "}
          {assumptions.minutes_per_provision} min, and the approval SLA is {assumptions.approval_sla_hours} h. Saved in this browser.
        </p>
        {changed && (
          <button
            type="button"
            onClick={() => update({ headcount: null, minutesPerTicket: DEFAULTS.minutesPerTicket, hourlyCost: DEFAULTS.hourlyCost })}
            className="text-muted-foreground hover:text-foreground hover:bg-accent flex h-7 w-fit items-center gap-1.5 rounded-full border px-2.5 text-[11px] transition-colors"
          >
            <RotateCcwIcon className="size-3.5" aria-hidden /> Reset to defaults
          </button>
        )}
      </div>
      <div className="bg-card/60 grid content-start gap-4 rounded-xl border px-4 py-4">
        <div>
          <div className="text-muted-foreground text-xs">Projected yearly savings at {compact(people)} people</div>
          <div className="mt-1 text-4xl leading-none font-semibold tracking-tight"><Num value={result.money} kind="money" /></div>
          <div className="text-muted-foreground mt-2 text-sm">
            {hours(result.yearly)} a year · about {result.staff.toFixed(1)} full-time {result.staff >= 0.95 && result.staff < 1.05 ? "person" : "people"}
          </div>
        </div>
        <ol className="text-muted-foreground grid gap-1.5 border-t pt-3 text-xs">
          <li>
            <span className="text-foreground font-medium">Measured:</span> {hours(data.savings.hours_total)} saved by {data.adoption.active_people} active
            people in {result.days} days, {hours(result.each)} each.
          </li>
          <li>
            <span className="text-foreground font-medium">Scaled:</span> {hours(result.each)} × {compact(people)} people × 365 / {result.days} days ={" "}
            {hours(result.yearly)} a year.
          </li>
          <li>
            <span className="text-foreground font-medium">Valued:</span> at {money(assumptions.hourly_cost)} an hour, with a ticket costing{" "}
            {assumptions.minutes_per_ticket} min.
          </li>
        </ol>
        <p className="text-faint text-[11px]">A projection from measured savings per active person, not a measurement.</p>
      </div>
    </div>
  );
}

function RoiCalculatorPane({ className }: { className?: string }) {
  const { settings, update } = useImpact();
  return (
    <Pane
      className={className}
      title="ROI calculator"
      why="Put in your own headcount and costs. Ticket minutes and hourly cost re-run the measurement on the server; headcount scales it to a year."
      empty={(data) => (data.adoption.active_people ? null : "Nobody has used Antara in this window yet, so there is nothing to scale.")}
    >
      {(data) => <Calculator data={data} settings={settings} update={update} />}
    </Pane>
  );
}

export function RoiCalculator({ className }: { className?: string }) {
  return (
    <Standalone>
      <RoiCalculatorPane className={className} />
    </Standalone>
  );
}
