import { useState, type KeyboardEvent, type PointerEvent } from "react";
import { DataTable, scale, useWidth } from "@/components/insights/charts";
import { compact } from "@/components/insights/format";
import { cn } from "@/lib/utils";

const DAY = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
const LONG_DAY = new Intl.DateTimeFormat("en", { weekday: "short", month: "short", day: "numeric" });

function when(iso: string, range: string): string {
  const day = LONG_DAY.format(new Date(iso));
  return range === "90d" ? `Week of ${day}` : day;
}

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

export type Trend = { key: string; label: string; color: string; values: (number | null)[] };

export function TrendTable({
  buckets, series, range, stacked = false, format,
}: { buckets: string[]; series: Trend[]; range: string; stacked?: boolean; format?: (value: number) => string }) {
  const show = (value: number | null) => (value == null ? "–" : format ? format(value) : value);
  return (
    <DataTable
      columns={["Period", ...series.map((item) => item.label), ...(stacked && series.length > 1 ? ["Total"] : [])]}
      rows={buckets
        .map((bucket, index) => {
          const values = series.map((item) => item.values[index]);
          const total = values.reduce<number>((sum, value) => sum + (value ?? 0), 0);
          return [when(bucket, range), ...values.map(show), ...(stacked && series.length > 1 ? [show(total)] : [])];
        })
        .reverse()}
    />
  );
}

function trace(values: (number | null)[], x: (index: number) => number, y: (value: number) => number) {
  let path = "";
  let drawing = false;
  values.forEach((value, index) => {
    if (value == null) {
      drawing = false;
      return;
    }
    path += `${drawing ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
    drawing = true;
  });
  return path;
}

export function TrendChart({
  buckets, series, range, stacked = false, height = 190, label, format = compact, axis = compact, ceiling,
}: {
  buckets: string[];
  series: Trend[];
  range: string;
  stacked?: boolean;
  height?: number;
  label: string;
  format?: (value: number) => string;
  axis?: (value: number) => string;
  ceiling?: number;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const count = buckets.length;
  const totals = buckets.map((_, index) => series.reduce((sum, item) => sum + (item.values[index] || 0), 0));
  const peak = stacked ? Math.max(0, ...totals) : Math.max(0, ...series.flatMap((item) => item.values.filter((value) => value != null)));
  const { max, ticks } = scale(ceiling ?? peak);
  const drawn = series.some((item) => item.values.some((value) => value != null));
  const ends = !stacked && series.length <= 4;
  const pad = { top: 10, right: ends ? 44 : 10, bottom: 22, left: 34 };
  const W = Math.max(width, 240);
  const plotW = W - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const band = plotW / Math.max(count, 1);
  const x = (index: number) => pad.left + band * (index + 0.5);
  const y = (value: number) => pad.top + plotH - (value / max) * plotH;
  const every = Math.max(1, Math.ceil(count / Math.max(2, Math.floor(plotW / 64))));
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
        .flatMap((item) => {
          const value = item.values[last];
          return value == null ? [] : [{ key: item.key, value, y: y(value) }];
        })
        .sort((a, b) => a.y - b.y)
        .filter((item, index, all) => index === 0 || Math.abs(all[index - 1].y - item.y) >= 12)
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
              <text x={pad.left - 6} y={y(value) + 3.5} textAnchor="end" className="fill-[var(--faint)] text-[10px] tabular-nums">{axis(value)}</text>
            </g>
          ))}
          {buckets.map((bucket, index) => {
            if ((last - index) % every !== 0) return null;
            const text = DAY.format(new Date(bucket));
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
              const top = series.reduce((found, item, order) => ((item.values[index] ?? 0) > 0 ? order : found), -1);
              return (
                <g key={bucket}>
                  {series.map((item, order) => {
                    const value = item.values[index];
                    if (value == null || value <= 0) return null;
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
          {!stacked && series.length === 1 && count > 1 && series[0].values.every((value) => value != null) && (
            <path
              d={`${trace(series[0].values, x, y)}V${y(0)}H${x(0)}Z`}
              fill={series[0].color}
              opacity={0.1}
            />
          )}
          {!stacked &&
            series.map((item) => (
              <path
                key={item.key}
                d={trace(item.values, x, y)}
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
              const value = count > 0 ? item.values[at] : null;
              return value != null ? (
                <circle key={item.key} cx={x(at)} cy={y(value)} r={4} fill={item.color} stroke="var(--background)" strokeWidth={2} />
              ) : null;
            })}
          {hover === null &&
            endLabels.map((item) => (
              <text key={item.key} x={x(last) + 8} y={item.y + 3.5} className="fill-[var(--foreground)] text-[10px] font-medium tabular-nums">
                {format(item.value)}
              </text>
            ))}
          {(!drawn || (ceiling == null && peak === 0)) && (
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
          <div className="text-faint mb-1 tabular-nums">{when(buckets[hover], range)}</div>
          {series.map((item) => (
            <div key={item.key} className="flex items-center gap-2">
              <i className="h-0.5 w-3 shrink-0 rounded-full" style={{ background: item.color }} aria-hidden />
              <span className="font-medium tabular-nums">{item.values[hover] == null ? "–" : format(item.values[hover] as number)}</span>
              <span className="text-muted-foreground">{item.label}</span>
            </div>
          ))}
          {stacked && series.length > 1 && (
            <div className="text-muted-foreground mt-1 border-t pt-1">
              <span className="text-foreground font-medium tabular-nums">{format(totals[hover])}</span> total
            </div>
          )}
        </div>
      )}
    </div>
  );
}
