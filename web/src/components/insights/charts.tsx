import { ArrowUpRightIcon, ChartColumnIcon, TableIcon, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { Delta, Num, StatusIcon, type Change } from "@/components/num";
import { List, type Tone } from "@/components/page";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { compact, period, tick } from "./format";

export const COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];
export const MUTED = "var(--faint)";

export function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

export function scale(peak: number): { max: number; ticks: number[] } {
  const target = Math.max(peak, 1);
  let step = 1;
  for (let power = 1; power < 1e9; power *= 10) {
    const found = [1, 2, 5].map((multiple) => multiple * power).find((candidate) => Math.ceil(target / candidate) <= 4);
    if (found) {
      step = found;
      break;
    }
  }
  const max = step * Math.ceil(target / step);
  return { max, ticks: Array.from({ length: max / step + 1 }, (_, index) => index * step) };
}

export function ChartCard({
  title, about, table, children, className, aside,
}: { title: string; about: string; table?: ReactNode; children: ReactNode; className?: string; aside?: ReactNode }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <figure className={cn("bg-card flex min-w-0 flex-col rounded-2xl border px-4 pt-3.5 pb-3", className)}>
      <figcaption className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-medium">{title}</div>
          <p className="text-muted-foreground mt-0.5 text-xs leading-snug">{about}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {aside}
          {table && (
            <button
              type="button"
              onClick={() => setAsTable(!asTable)}
              aria-pressed={asTable}
              aria-label={asTable ? `Show ${title} as a chart` : `Show ${title} as a table`}
              className="text-muted-foreground hover:text-foreground hover:bg-accent flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[11px] transition-colors"
            >
              {asTable ? <ChartColumnIcon className="size-3.5" /> : <TableIcon className="size-3.5" />}
              {asTable ? "Chart" : "Table"}
            </button>
          )}
        </div>
      </figcaption>
      {asTable && table ? <div className="max-h-80 overflow-auto">{table}</div> : children}
    </figure>
  );
}

export function DataTable({ columns, rows }: { columns: string[]; rows: ReactNode[][] }) {
  if (!rows.length) return <p className="text-muted-foreground py-6 text-center text-xs">Nothing in this window.</p>;
  return (
    <table className="w-full text-xs tabular-nums">
      <thead className="text-faint bg-background sticky top-0">
        <tr>
          {columns.map((column, index) => (
            <th key={column} scope="col" className={cn("py-1.5 font-normal", index ? "ps-3 text-end" : "text-start")}>{column}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, rowIndex) => (
          <tr key={rowIndex} className="border-t">
            {row.map((cell, index) => (
              <td key={index} className={cn("py-1.5", index ? "ps-3 text-end" : "text-start")}>{typeof cell === "number" ? <Num value={cell} plain /> : cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export type Line = { key: string; label: string; color: string; values: number[] };

function Legend({ items, shape }: { items: { key: string; label: string; color: string }[]; shape: "line" | "rect" }) {
  return (
    <div className="text-muted-foreground mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {items.map((item) => (
        <span key={item.key} className="flex items-center gap-1.5">
          <i className={cn(shape === "line" ? "h-0.5 w-3 rounded-full" : "size-2.5 rounded-[3px]")} style={{ background: item.color }} aria-hidden />
          {item.label}
        </span>
      ))}
    </div>
  );
}

function topRounded(x: number, y: number, width: number, height: number, radius: number) {
  const r = Math.min(radius, height, width / 2);
  return `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + height}Z`;
}

export function timeTable(buckets: string[], series: Line[], range: string, stacked = false) {
  return (
    <DataTable
      columns={["Period", ...series.map((item) => item.label), ...(stacked && series.length > 1 ? ["Total"] : [])]}
      rows={buckets
        .map((bucket, index) => {
          const values = series.map((item) => item.values[index]);
          return [period(bucket, range), ...values, ...(stacked && series.length > 1 ? [values.reduce((a, b) => a + b, 0)] : [])];
        })
        .reverse()}
    />
  );
}

export function TimeChart({
  buckets, series, range, stacked = false, height = 190, label,
}: { buckets: string[]; series: Line[]; range: string; stacked?: boolean; height?: number; label: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const count = buckets.length;
  const totals = buckets.map((_, index) => series.reduce((sum, item) => sum + (item.values[index] || 0), 0));
  const peak = stacked ? Math.max(0, ...totals) : Math.max(0, ...series.flatMap((item) => item.values));
  const { max, ticks } = scale(peak);
  const ends = !stacked && series.length <= 4;
  const pad = { top: 10, right: ends ? 44 : 10, bottom: 22, left: 34 };
  const W = Math.max(width, 240);
  const plotW = W - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const band = plotW / Math.max(count, 1);
  const x = (index: number) => pad.left + band * (index + 0.5);
  const y = (value: number) => pad.top + plotH - (value / max) * plotH;
  const every = Math.max(1, Math.ceil(count / Math.max(2, Math.floor(plotW / (range === "7d" ? 92 : 64)))));
  const barW = Math.max(2, Math.min(24, band * 0.68, band - 2));
  const last = count - 1;

  const onMove = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const index = Math.floor((event.clientX - box.left - pad.left) / band);
    setHover(index < 0 || index > last ? null : index);
  };
  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const from = hover ?? last;
    setHover(Math.min(last, Math.max(0, from + (event.key === "ArrowLeft" ? -1 : 1))));
  };

  const endLabels = ends && count > 0
    ? series
        .map((item) => ({ key: item.key, value: item.values[last], y: y(item.values[last]) }))
        .sort((a, b) => a.y - b.y)
        .filter((item, index, all) => all.every((other, otherIndex) => otherIndex === index || Math.abs(other.y - item.y) >= 12))
    : [];

  return (
    <div ref={ref} className="relative">
      {series.length > 1 && <Legend items={series} shape={stacked ? "rect" : "line"} />}
      {width > 0 && (
        <svg
          width={W}
          height={height}
          role="img"
          aria-label={`${label}. Use the left and right arrow keys to read each period.`}
          tabIndex={0}
          className="block touch-none outline-none select-none focus-visible:ring-2 focus-visible:ring-ring/50 rounded-md"
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
          onFocus={() => setHover(last)}
          onBlur={() => setHover(null)}
          onKeyDown={onKey}
        >
          {ticks.map((value) => (
            <g key={value}>
              <line x1={pad.left} x2={W - pad.right} y1={y(value)} y2={y(value)} stroke={value ? "var(--border)" : "var(--input)"} strokeWidth={1} shapeRendering="crispEdges" />
              <text x={pad.left - 6} y={y(value) + 3.5} textAnchor="end" className="fill-[var(--faint)] text-[10px] tabular-nums">{compact(value)}</text>
            </g>
          ))}
          {buckets.map((bucket, index) => {
            if ((last - index) % every !== 0) return null;
            const text = tick(bucket, range);
            const half = text.length * 3;
            const anchor = x(index) + half > W - 2 ? "end" : x(index) - half < 2 ? "start" : "middle";
            const at = anchor === "end" ? W - 2 : anchor === "start" ? 2 : x(index);
            return (
              <text key={bucket} x={at} y={height - 6} textAnchor={anchor} className="fill-[var(--faint)] text-[10px] tabular-nums">{text}</text>
            );
          })}
          {stacked && hover !== null && (
            <rect x={x(hover) - band / 2} y={pad.top} width={band} height={plotH} fill="var(--accent)" opacity={0.6} />
          )}
          {stacked &&
            buckets.map((bucket, index) => {
              let below = 0;
              const top = series.reduce((found, item, order) => (item.values[index] > 0 ? order : found), -1);
              return (
                <g key={bucket}>
                  {series.map((item, order) => {
                    const value = item.values[index];
                    if (!(value > 0)) return null;
                    const upper = y(below + value);
                    const lower = y(below) - (below > 0 ? 2 : 0);
                    below += value;
                    const tall = Math.max(lower - upper, 1);
                    return order === top ? (
                      <path key={item.key} d={topRounded(x(index) - barW / 2, lower - tall, barW, tall, 4)} fill={item.color} />
                    ) : (
                      <rect key={item.key} x={x(index) - barW / 2} y={lower - tall} width={barW} height={tall} fill={item.color} />
                    );
                  })}
                </g>
              );
            })}
          {!stacked && series.length === 1 && count > 1 && (
            <path
              d={`${series[0].values.map((value, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`).join("")}V${y(0)}H${x(0)}Z`}
              fill={series[0].color}
              opacity={0.1}
            />
          )}
          {!stacked &&
            series.map((item) => (
              <path
                key={item.key}
                d={item.values.map((value, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`).join("")}
                fill="none"
                stroke={item.color}
                strokeWidth={2}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}
          {!stacked && hover !== null && (
            <line x1={x(hover)} x2={x(hover)} y1={pad.top} y2={pad.top + plotH} stroke="var(--muted-foreground)" strokeWidth={1} shapeRendering="crispEdges" />
          )}
          {!stacked &&
            series.map((item) => {
              const at = hover ?? last;
              return count > 0 ? (
                <circle key={item.key} cx={x(at)} cy={y(item.values[at])} r={4} fill={item.color} stroke="var(--background)" strokeWidth={2} />
              ) : null;
            })}
          {hover === null &&
            endLabels.map((item) => (
              <text key={item.key} x={x(last) + 8} y={item.y + 3.5} className="fill-[var(--foreground)] text-[10px] font-medium tabular-nums">
                {compact(item.value)}
              </text>
            ))}
          {peak === 0 && (
            <text x={pad.left + plotW / 2} y={pad.top + plotH / 2} textAnchor="middle" className="fill-[var(--faint)] text-xs">
              No activity in this window
            </text>
          )}
        </svg>
      )}
      {width === 0 && <div style={{ height }} />}
      {hover !== null && width > 0 && (
        <div
          className="bg-popover pointer-events-none absolute z-10 min-w-36 rounded-lg border px-2.5 py-1.5 text-xs shadow-md"
          style={{
            top: (series.length > 1 ? 28 : 0) + pad.top,
            left: x(hover),
            transform: x(hover) > W * 0.6 ? "translateX(calc(-100% - 12px))" : "translateX(12px)",
          }}
        >
          <div className="text-faint mb-1 tabular-nums">{period(buckets[hover], range)}</div>
          {series.map((item) => (
            <div key={item.key} className="flex items-center gap-2">
              <i className="h-0.5 w-3 shrink-0 rounded-full" style={{ background: item.color }} aria-hidden />
              <span className="font-medium tabular-nums">{compact(item.values[hover])}</span>
              <span className="text-muted-foreground">{item.label}</span>
            </div>
          ))}
          {stacked && series.length > 1 && (
            <div className="text-muted-foreground mt-1 border-t pt-1">
              <span className="text-foreground font-medium tabular-nums">{compact(totals[hover])}</span> total
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export type Segment = { key: string; label: string; color: string };
export type BarRow = { key: string; label: string; values: number[]; note?: string };

export function BarList({
  rows, segments, format = compact, empty = "Nothing in this window.",
}: { rows: BarRow[]; segments: Segment[]; format?: (value: number) => string; empty?: string }) {
  if (!rows.length) return <p className="text-muted-foreground py-6 text-center text-xs">{empty}</p>;
  const total = (row: BarRow) => row.values.reduce((sum, value) => sum + value, 0);
  const max = Math.max(1, ...rows.map(total));
  return (
    <div>
      {segments.length > 1 && <Legend items={segments} shape="rect" />}
      <ul className="grid gap-1.5">
        {rows.map((row) => {
          const sum = total(row);
          const lastSegment = row.values.reduce((found, value, index) => (value > 0 ? index : found), -1);
          return (
            <li key={row.key}>
              <Tooltip>
                <TooltipTrigger asChild>
                  <div tabIndex={0} className="hover:bg-accent/60 focus-visible:bg-accent/60 grid grid-cols-[minmax(6rem,min(38%,15rem))_minmax(0,1fr)] items-center gap-3 rounded-md px-1 py-0.5 outline-none">
                    <span className="text-muted-foreground truncate text-xs" title={row.label}>{row.label}</span>
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="flex h-3 gap-[2px]" style={{ width: `calc((100% - 3rem) * ${sum / max})`, minWidth: sum ? 3 : 0 }}>
                        {row.values.map((value, index) =>
                          value > 0 ? (
                            <i
                              key={segments[index].key}
                              className={cn("h-full", index === lastSegment && "rounded-e-[4px]")}
                              style={{ flexGrow: value, flexBasis: 0, minWidth: 2, background: segments[index].color }}
                            />
                          ) : null,
                        )}
                      </span>
                      <span className="text-foreground shrink-0 text-xs font-medium tabular-nums">{format(sum)}</span>
                    </span>
                  </div>
                </TooltipTrigger>
                <TooltipContent side="top" className="grid gap-0.5">
                  <span className="font-medium">{row.label}</span>
                  {segments.length > 1
                    ? segments.map((segment, index) => (
                        <span key={segment.key} className="tabular-nums">{format(row.values[index])} {segment.label}</span>
                      ))
                    : <span className="tabular-nums">{format(sum)} {segments[0].label}</span>}
                  {row.note && <span className="opacity-80">{row.note}</span>}
                </TooltipContent>
              </Tooltip>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function Columns({
  rows, unit, height = 132, color = COLORS[0],
}: { rows: { key: string; label: string; value: number }[]; unit: string; height?: number; color?: string }) {
  const max = Math.max(1, ...rows.map((row) => row.value));
  return (
    <div>
      <div className="flex items-end gap-2 border-b border-[var(--input)]" style={{ height }}>
        {rows.map((row) => (
          <Tooltip key={row.key}>
            <TooltipTrigger asChild>
              <div tabIndex={0} className="group flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1 rounded-t-md outline-none hover:bg-accent/50 focus-visible:bg-accent/50">
                <span className="text-foreground text-xs font-medium tabular-nums">{compact(row.value)}</span>
                <i className="block w-full max-w-6 rounded-t-[4px]" style={{ height: `${(row.value / max) * (height - 24)}px`, minHeight: row.value ? 2 : 0, background: color }} />
              </div>
            </TooltipTrigger>
            <TooltipContent side="top"><span className="tabular-nums">{compact(row.value)} {unit} · {row.label}</span></TooltipContent>
          </Tooltip>
        ))}
      </div>
      <div className="mt-1.5 flex gap-2">
        {rows.map((row) => (
          <span key={row.key} className="text-faint min-w-0 flex-1 truncate text-center text-[11px]">{row.label}</span>
        ))}
      </div>
    </div>
  );
}

export type Part = { key: string; label: string; value: number; color: string; ink?: string };

export function SegmentedBar({ parts, unit }: { parts: Part[]; unit: string }) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  const shown = parts.filter((part) => part.value > 0);
  return (
    <div>
      <div ref={ref} className="flex h-7 gap-[2px]" role="img" aria-label={parts.map((part) => `${part.label} ${part.value}`).join(", ")}>
        {!total && <div className="bg-muted text-faint flex flex-1 items-center justify-center rounded-[4px] text-xs">Nothing in this window</div>}
        {shown.map((part) => {
          const share = Math.round((part.value / total) * 100);
          const room = (width * part.value) / total;
          const text = `${share}%`;
          return (
            <Tooltip key={part.key}>
              <TooltipTrigger asChild>
                <div
                  tabIndex={0}
                  className="flex h-full min-w-[3px] items-center rounded-[4px] px-2 outline-none hover:brightness-110 focus-visible:ring-2 focus-visible:ring-ring/60"
                  style={{ flexGrow: part.value, flexBasis: 0, background: part.color }}
                >
                  {room >= text.length * 7 + 16 && <span className="text-xs font-medium tabular-nums" style={{ color: part.ink || "#ffffff" }}>{text}</span>}
                </div>
              </TooltipTrigger>
              <TooltipContent side="top"><span className="tabular-nums">{part.label} · {compact(part.value)} {unit} · {share}%</span></TooltipContent>
            </Tooltip>
          );
        })}
      </div>
      <div className="text-muted-foreground mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {parts.map((part) => (
          <span key={part.key} className="flex items-center gap-1.5">
            <i className="size-2.5 rounded-[3px]" style={{ background: part.color }} aria-hidden />
            {part.label}
          </span>
        ))}
      </div>
    </div>
  );
}

export function partsTable(parts: Part[], unit: string) {
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  return (
    <DataTable
      columns={["Part", unit, "Share"]}
      rows={parts.map((part) => [part.label, part.value, total ? `${Math.round((part.value / total) * 100)}%` : "–"])}
    />
  );
}

export function Meter({ value, label }: { value: number | null; label: string }) {
  return (
    <div className="grid gap-1.5">
      <div className="flex items-baseline justify-between gap-3 text-xs">
        <span className="text-muted-foreground">{label}</span>
        <Num value={value} kind="percent" className="font-medium" />
      </div>
      <div
        className="h-2 overflow-hidden rounded-full"
        style={{ background: "color-mix(in oklab, var(--series-1) 18%, var(--background))" }}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value == null ? undefined : Math.round(value * 100)}
      >
        <div className="h-full rounded-full" style={{ width: `${(value || 0) * 100}%`, background: "var(--series-1)" }} />
      </div>
    </div>
  );
}

const LEVELS = [22, 40, 58, 78, 100];

function heatColor(value: number, max: number) {
  if (!value || !max) return "var(--muted)";
  const level = LEVELS[Math.min(LEVELS.length - 1, Math.ceil((value / max) * LEVELS.length) - 1)];
  return `color-mix(in oklab, var(--series-1) ${level}%, var(--background))`;
}

export function Heatmap({ days, grid, max, unit }: { days: string[]; grid: number[][]; max: number; unit: string }) {
  const [active, setActive] = useState<[number, number] | null>(null);
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const steps: Record<string, [number, number]> = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    const step = steps[event.key];
    if (!step) return;
    event.preventDefault();
    const [row, column] = active ?? [0, 0];
    setActive([Math.min(6, Math.max(0, row + step[0])), Math.min(23, Math.max(0, column + step[1]))]);
  };
  const hour = (value: number) => `${String(value).padStart(2, "0")}:00`;
  return (
    <div>
      <div
        className="relative grid grid-cols-[2.25rem_repeat(24,minmax(0,1fr))] gap-[2px] rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        tabIndex={0}
        role="grid"
        aria-label={`${unit} by day and hour. Use the arrow keys to read each hour.`}
        onKeyDown={move}
        onFocus={() => setActive((current) => current ?? [0, 0])}
        onBlur={() => setActive(null)}
        onPointerLeave={() => setActive(null)}
      >
        {days.map((day, row) => (
          <div key={day} role="row" className="contents">
            <span className="text-faint self-center text-[11px]">{day}</span>
            {grid[row].map((value, column) => (
              <div
                key={column}
                role="gridcell"
                aria-label={`${day} ${hour(column)}: ${value} ${unit}`}
                onPointerEnter={() => setActive([row, column])}
                className={cn("h-[18px] rounded-[3px]", active?.[0] === row && active?.[1] === column && "ring-foreground ring-2")}
                style={{ background: heatColor(value, max) }}
              />
            ))}
          </div>
        ))}
        {active && (
          <div
            className="bg-popover pointer-events-none absolute z-10 rounded-lg border px-2.5 py-1.5 text-xs whitespace-nowrap shadow-md"
            style={{
              top: active[0] * 20 - 40,
              left: `calc(2.25rem + (100% - 2.25rem) * ${(active[1] + 0.5) / 24})`,
              transform: active[1] > 15 ? "translateX(calc(-100% - 8px))" : "translateX(8px)",
            }}
          >
            <span className="font-medium tabular-nums">{compact(grid[active[0]][active[1]])}</span>{" "}
            <span className="text-muted-foreground">{unit} · {days[active[0]]} {hour(active[1])}–{hour((active[1] + 1) % 24)}</span>
          </div>
        )}
      </div>
      <div className="mt-1 grid grid-cols-[2.25rem_repeat(24,minmax(0,1fr))] gap-[2px]">
        <span />
        {Array.from({ length: 24 }, (_, column) => (
          <span key={column} className="text-faint text-center text-[10px] tabular-nums">{column % 3 === 0 ? String(column).padStart(2, "0") : ""}</span>
        ))}
      </div>
      <div className="text-muted-foreground mt-2 flex items-center gap-1.5 text-[11px]">
        <span>Fewer</span>
        <i className="size-3 rounded-[3px]" style={{ background: "var(--muted)" }} aria-hidden />
        {LEVELS.map((level) => (
          <i key={level} className="size-3 rounded-[3px]" style={{ background: `color-mix(in oklab, var(--series-1) ${level}%, var(--background))` }} aria-hidden />
        ))}
        <span>More</span>
        <span className="text-faint ms-2 tabular-nums">busiest hour: {compact(max)} {unit}</span>
      </div>
    </div>
  );
}

export function heatTable(days: string[], grid: number[][], unit: string) {
  return (
    <DataTable
      columns={["Day", ...Array.from({ length: 24 }, (_, hour) => String(hour).padStart(2, "0")), `All ${unit}`]}
      rows={days.map((day, row) => [day, ...grid[row], grid[row].reduce((a, b) => a + b, 0)])}
    />
  );
}

function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const W = 96;
  const H = 28;
  const max = Math.max(1, ...values);
  const x = (index: number) => 2 + (index / (values.length - 1)) * (W - 6);
  const y = (value: number) => H - 3 - (value / max) * (H - 7);
  const last = values.length - 1;
  return (
    <svg width={W} height={H} aria-hidden className="shrink-0">
      <path d={values.map((value, index) => `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`).join("")} fill="none" stroke="color-mix(in oklab, var(--series-1) 55%, transparent)" strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={x(last)} cy={y(values[last])} r={3} fill="var(--series-1)" stroke="var(--background)" strokeWidth={1.5} />
    </svg>
  );
}

const TILE_TONE: Record<Tone, "good" | "warn" | "bad" | "neutral"> = { good: "good", warn: "warn", bad: "bad", "": "neutral" };

export function StatTile({
  label, value, sub, delta, trend, tone = "",
}: { label: string; value: ReactNode; sub?: ReactNode; delta?: Change | null; trend?: number[]; tone?: Tone }) {
  return (
    <div className="bg-card flex min-w-0 flex-col justify-between gap-1 px-4 py-3.5">
      <div className="text-muted-foreground flex items-center gap-1.5 truncate text-xs">
        {tone && <StatusIcon tone={TILE_TONE[tone]} className="size-3" />}
        {label}
      </div>
      <div className="flex items-end justify-between gap-2">
        <div className="min-w-0">
          <div className="num-scope text-[1.6rem] leading-tight font-semibold tracking-tight tabular-nums" data-tone={tone || undefined}>{value}</div>
          {(sub || delta) && (
            <div className="text-faint mt-0.5 flex flex-wrap items-center gap-x-1.5 text-[11px]">
              <Delta change={delta} className="text-[11px]" />
              {sub}
            </div>
          )}
        </div>
        {trend && <Sparkline values={trend} />}
      </div>
    </div>
  );
}

export type ActionItem = { key: string; tone: Tone; title: string; detail: string; when?: ReactNode; href?: string; icon?: { icon: LucideIcon; label: string } };

const ACTION_WORDS: Record<Tone, string> = { bad: "Urgent", warn: "Needs a look", good: "Fine", "": "Coming up" };

export function ActionList({ items, empty }: { items: ActionItem[]; empty: string }) {
  if (!items.length) return <p className="text-muted-foreground rounded-xl border border-dashed px-4 py-6 text-center text-xs">{empty}</p>;
  return (
    <List>
      {items.map((item) => {
        const body = (
          <>
            {item.icon ? (
              <item.icon.icon className="text-muted-foreground mt-0.5 size-3.5 shrink-0" role="img" aria-label={item.icon.label} />
            ) : (
              <StatusIcon tone={TILE_TONE[item.tone]} label={ACTION_WORDS[item.tone]} className="mt-0.5" />
            )}
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm">{item.title}</span>
              <span className="text-muted-foreground block truncate text-xs">{item.detail}</span>
            </span>
            {item.when && <span className="text-faint shrink-0 text-xs tabular-nums">{item.when}</span>}
            {item.href && <ArrowUpRightIcon className="text-faint mt-0.5 size-3.5 shrink-0" aria-hidden />}
          </>
        );
        return (
          <li key={item.key}>
            {item.href ? (
              <a href={item.href} className="hover:bg-accent/60 flex items-start gap-3 px-3.5 py-2.5 transition-colors">{body}</a>
            ) : (
              <div className="flex items-start gap-3 px-3.5 py-2.5">{body}</div>
            )}
          </li>
        );
      })}
    </List>
  );
}
