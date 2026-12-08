import { COLORS } from "@/components/insights/charts";
import { duration } from "@/components/insights/format";
import { Pane, Standalone } from "./impact";
import { TrendChart, TrendTable, type Trend } from "./trend-chart";
import { hours, type Impact, type Series } from "./impact-data";

const PER: Record<Impact["trends"]["step"], string> = { day: "per day", week: "per week" };
const scaled = (values: (number | null)[], factor: number) => values.map((value) => (value == null ? null : value * factor));
const share = (value: number) => `${Math.round(value)}%`;
const tilted = (value: number) => duration(value * 3600);

function series(data: Series, key: string): (number | null)[] {
  return data.series.find((item) => item.key === key)?.values || data.buckets.map(() => null);
}

function quiet(values: (number | null)[][]): boolean {
  return values.every((line) => line.every((value) => value == null));
}

function rates(data: Impact): Trend[] {
  const { rates } = data.trends;
  return [
    { key: "deflection", label: "questions solved without a ticket", color: COLORS[0], values: scaled(series(rates, "deflection"), 100) },
    { key: "auto_approval", label: "requests approved by policy", color: COLORS[1], values: scaled(series(rates, "auto_approval"), 100) },
  ];
}

function waits(data: Impact): Trend[] {
  const { time_to_access } = data.trends;
  return [
    { key: "median", label: "median", color: COLORS[0], values: scaled(series(time_to_access, "median"), 1 / 3600) },
    { key: "p90", label: "slowest 10%", color: COLORS[1], values: scaled(series(time_to_access, "p90"), 1 / 3600) },
  ];
}

function active(data: Impact): Trend[] {
  return [{ key: "weekly_active", label: "people active in the last 7 days", color: COLORS[0], values: series(data.trends.active, "weekly_active") }];
}

function saved(data: Impact): Trend[] {
  const { hours: split } = data.trends;
  return [
    { key: "tickets", label: "tickets avoided", color: COLORS[0], values: series(split, "tickets") },
    { key: "approvals", label: "approvals by policy", color: COLORS[1], values: series(split, "approvals") },
    { key: "provisioning", label: "access set up for people", color: COLORS[2], values: series(split, "provisioning") },
  ];
}

function DeflectionTrendPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Work that never reached a person"
      why="Share of questions solved with no ticket, and of access requests approved by policy, over a rolling 7 days."
      empty={(data) => (quiet(rates(data).map((line) => line.values)) ? "No questions or requests in this window yet." : null)}
      table={(data) => <TrendTable buckets={data.trends.rates.buckets} series={rates(data)} range={data.window} format={share} />}
    >
      {(data) => (
        <TrendChart buckets={data.trends.rates.buckets} series={rates(data)} range={data.window} ceiling={100} format={share} axis={share} label="Share of work automated, rolling 7 days" />
      )}
    </Pane>
  );
}

export function DeflectionTrend({ className }: { className?: string }) {
  return (
    <Standalone>
      <DeflectionTrendPane className={className} />
    </Standalone>
  );
}

function TimeToAccessTrendPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Time to access"
      why="From asking to holding the grant, over a rolling 7 days. Policy approvals and faster routing turn days into minutes."
      empty={(data) => (quiet(waits(data).map((line) => line.values)) ? "No access was granted in this window yet." : null)}
      table={(data) => <TrendTable buckets={data.trends.time_to_access.buckets} series={waits(data)} range={data.window} format={tilted} />}
    >
      {(data) => (
        <TrendChart
          buckets={data.trends.time_to_access.buckets}
          series={waits(data)}
          range={data.window}
          format={tilted}
          axis={(value) => `${value} h`}
          label="Hours from request to grant, rolling 7 days"
        />
      )}
    </Pane>
  );
}

export function TimeToAccessTrend({ className }: { className?: string }) {
  return (
    <Standalone>
      <TimeToAccessTrendPane className={className} />
    </Standalone>
  );
}

function AdoptionTrendPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="People using Antara"
      why="Anyone who asked the assistant or requested access in the 7 days before each point. Filing a ticket the old way does not count."
      empty={(data) => (data.adoption.active_people ? null : "Nobody has used Antara in this window yet.")}
      table={(data) => <TrendTable buckets={data.trends.active.buckets} series={active(data)} range={data.window} />}
    >
      {(data) => (
        <>
          <TrendChart
            buckets={data.trends.active.buckets}
            series={active(data)}
            range={data.window}
            ceiling={data.adoption.people}
            label="Weekly active people"
          />
          <p className="text-faint text-[11px]">
            {data.adoption.weekly_active} of {data.adoption.people} people active this week · {data.adoption.questions_per_active_user ?? "–"} questions per active person in the window
          </p>
        </>
      )}
    </Pane>
  );
}

export function AdoptionTrend({ className }: { className?: string }) {
  return (
    <Standalone>
      <AdoptionTrendPane className={className} />
    </Standalone>
  );
}

function HoursSavedTrendPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Hours saved"
      why="Where the time comes from: tickets that were never filed, approvals nobody had to make, access nobody had to set up by hand."
      empty={(data) => (data.savings.hours_total ? null : "Nothing saved in this window yet.")}
      table={(data) => <TrendTable buckets={data.trends.hours.buckets} series={saved(data)} range={data.window} stacked format={hours} />}
    >
      {(data) => (
        <TrendChart buckets={data.trends.hours.buckets} series={saved(data)} range={data.window} stacked format={hours} axis={(value) => `${value} h`} label={`Hours saved ${PER[data.trends.step]}`} />
      )}
    </Pane>
  );
}

export function HoursSavedTrend({ className }: { className?: string }) {
  return (
    <Standalone>
      <HoursSavedTrendPane className={className} />
    </Standalone>
  );
}
