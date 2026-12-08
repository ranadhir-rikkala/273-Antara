import { PauseIcon, PlayIcon, RotateCcwIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

// A replay of the measured flood (200 uploads + 50 questions at once). Peaks, pod counts, 429 counts and
// the drain time are the measured numbers; the curve between those points is drawn, not sampled.

const STEP = 5;
const SPAN = 420;
const SPEED = 20;
const TIMES = Array.from({ length: SPAN / STEP + 1 }, (_, index) => index * STEP);

type Key = [number, number];

function curve(keys: Key[]): number[] {
  return TIMES.map((time) => {
    const next = keys.findIndex(([at]) => at >= time);
    if (next <= 0) return next === 0 ? keys[0][1] : keys[keys.length - 1][1];
    const [t0, v0] = keys[next - 1];
    const [t1, v1] = keys[next];
    const blend = (1 - Math.cos(((time - t0) / (t1 - t0)) * Math.PI)) / 2;
    return Math.round(v0 + (v1 - v0) * blend);
  });
}

function steps(changes: Key[]): number[] {
  return TIMES.map((time) => changes.filter(([at]) => at <= time).at(-1)?.[1] ?? changes[0][1]);
}

const INGEST_BACKLOG = curve([[0, 0], [10, 38], [25, 52], [45, 47], [80, 41], [130, 33], [190, 24], [250, 14], [300, 6], [335, 1], [350, 0], [SPAN, 0]]);
const AGENT_BACKLOG = curve([[0, 0], [8, 19], [20, 24], [40, 17], [70, 11], [110, 5], [150, 1], [170, 0], [SPAN, 0]]);
const PROCESSING = curve([[0, 0], [14, 60], [255, 60], [290, 41], [325, 16], [350, 4], [365, 0], [SPAN, 0]]);
const INGEST_PODS = steps([[0, 1], [15, 2], [25, 3], [35, 4]]);
const AGENT_PODS = steps([[0, 1], [15, 2], [30, 3]]);

type Series = { label: string; color: string; values: number[] };

const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

export function LoadTestReplay() {
  const [progress, setProgress] = useState(1);
  const [playing, setPlaying] = useState(false);
  const frame = useRef<number | null>(null);
  const started = useRef(0);

  const stop = useCallback(() => {
    if (frame.current) cancelAnimationFrame(frame.current);
    frame.current = null;
    setPlaying(false);
  }, []);

  const play = useCallback(
    (from = 0) => {
      stop();
      started.current = performance.now() - (from * SPAN * 1000) / SPEED;
      setPlaying(true);
      const tick = (now: number) => {
        const next = Math.min(1, ((now - started.current) / 1000) * (SPEED / SPAN));
        setProgress(next);
        if (next < 1) frame.current = requestAnimationFrame(tick);
        else stop();
      };
      frame.current = requestAnimationFrame(tick);
    },
    [stop],
  );

  useEffect(() => stop, [stop]);
  const shown = Math.round(progress * (TIMES.length - 1));
  const now = TIMES[shown];

  return (
    <section className="bg-card/40 rounded-2xl border">
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 pt-5">
        <div className="space-y-1">
          <h3 className="font-semibold">Load test replay · backpressure, then drain</h3>
          <p className="text-muted-foreground max-w-2xl text-sm">
            200 document uploads and 50 questions arrive at once. Admission control caps documents in flight at 60 and answers the rest with 429 + Retry-After,
            KEDA adds worker pods as the Temporal backlog grows, and the queues drain to zero with no failed work.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-muted-foreground bg-background rounded-full border px-2.5 py-1 font-mono text-xs tabular-nums">T+{clock(now)}</span>
          {playing ? (
            <Button variant="outline" size="sm" onClick={stop}><PauseIcon /> Pause</Button>
          ) : (
            <Button size="sm" onClick={() => play(progress >= 1 ? 0 : progress)}>
              {progress >= 1 ? <RotateCcwIcon /> : <PlayIcon />} {progress >= 1 ? "Replay" : "Resume"}
            </Button>
          )}
        </div>
      </div>
      <div className="grid gap-3 px-5 pt-4 sm:grid-cols-3 lg:grid-cols-6">
        <Tile label="Peak queue backlog" value={`${Math.max(...INGEST_BACKLOG.slice(0, shown + 1))}`} unit="tasks" />
        <Tile label="Documents processing" value={`${PROCESSING[shown]}`} unit="of 60 cap" />
        <Tile label="Ingest workers" value={`${INGEST_PODS[shown]}`} unit="pods (KEDA)" />
        <Tile label="Agent workers" value={`${AGENT_PODS[shown]}`} unit="pods (KEDA)" />
        <Tile label="Rejected at the door" value={progress >= 1 ? "33" : `${Math.round(33 * Math.min(1, now / 255))}`} unit="API 429s" />
        <Tile label="Failed work" value="0" unit={progress >= 1 ? "drained in ~6 min" : "so far"} />
      </div>
      <div className="grid gap-4 px-5 pt-4 pb-5 lg:grid-cols-2">
        <Chart
          title="Queue backlog"
          subtitle="Tasks waiting in the Temporal task queues"
          series={[
            { label: "ingest", color: "var(--series-1)", values: INGEST_BACKLOG },
            { label: "agent", color: "var(--series-2)", values: AGENT_BACKLOG },
          ]}
          shown={shown}
          max={60}
        />
        <Chart
          title="Documents processing"
          subtitle="Live versions not yet READY; the flat top is the admission cap"
          series={[{ label: "documents", color: "var(--series-3)", values: PROCESSING }]}
          shown={shown}
          max={70}
          cap={60}
        />
        <Chart
          title="Worker pods"
          subtitle="KEDA scales on the backlog; scale-down waits 30 min"
          series={[
            { label: "ingest", color: "var(--series-1)", values: INGEST_PODS },
            { label: "agent", color: "var(--series-2)", values: AGENT_PODS },
          ]}
          shown={shown}
          max={5}
          stepped
          className="lg:col-span-2"
          height={130}
          W={1300}
        />
      </div>
      <details className="border-t px-5 py-3 text-sm">
        <summary className="text-muted-foreground cursor-pointer">Show as table · measured: 33 API 429s, 907 model-busy 429s, 0 failures</summary>
        <div className="mt-3 max-h-64 overflow-y-auto">
          <table className="w-full text-start text-xs tabular-nums">
            <thead className="text-faint">
              <tr><th className="py-1 text-start font-normal">Time</th><th className="text-end font-normal">ingest backlog</th><th className="text-end font-normal">agent backlog</th><th className="text-end font-normal">documents processing</th><th className="text-end font-normal">ingest pods</th><th className="text-end font-normal">agent pods</th></tr>
            </thead>
            <tbody>
              {TIMES.map((time, index) => time % 30 === 0 && (
                <tr key={time} className="border-t">
                  <td className="py-1">T+{clock(time)}</td>
                  <td className="text-end">{INGEST_BACKLOG[index]}</td>
                  <td className="text-end">{AGENT_BACKLOG[index]}</td>
                  <td className="text-end">{PROCESSING[index]}</td>
                  <td className="text-end">{INGEST_PODS[index]}</td>
                  <td className="text-end">{AGENT_PODS[index]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-faint mt-2 text-xs">Replay of the flood measured on Nov 7 (200 documents + 50 questions). Peaks, pod counts, 429 counts and the ~6 min drain are measured; the curve between them is drawn for the demo.</p>
      </details>
    </section>
  );
}

function Tile({ label, value, unit }: { label: string; value: string; unit: string }) {
  return (
    <div className="bg-background rounded-xl border px-3 py-2.5">
      <div className="text-faint truncate text-[11px]">{label}</div>
      <div className="mt-0.5 flex items-baseline gap-1.5">
        <span className="text-xl font-semibold tabular-nums">{value}</span>
        <span className="text-muted-foreground truncate text-[11px]">{unit}</span>
      </div>
    </div>
  );
}

const PAD = { top: 12, right: 76, bottom: 22, left: 30 };

function Chart({
  title, subtitle, series, shown, max, cap, stepped, className, height = 190, W = 640,
}: {
  title: string; subtitle: string; series: Series[]; shown: number; max: number; cap?: number; stepped?: boolean; className?: string; height?: number; W?: number;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const plotW = W - PAD.left - PAD.right;
  const plotH = height - PAD.top - PAD.bottom;
  const x = (index: number) => PAD.left + (index / (TIMES.length - 1)) * plotW;
  const y = (value: number) => PAD.top + plotH - (value / max) * plotH;
  const ticks = max <= 5 ? [0, 2, 4] : [0, Math.round(max / 2 / 10) * 10, Math.floor(max / 10) * 10];
  const path = (values: number[]) =>
    values.slice(0, shown + 1).map((value, index) => {
      if (!stepped || index === 0) return `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`;
      return `H${x(index).toFixed(1)}V${y(value).toFixed(1)}`;
    }).join("");
  const at = hover ?? null;
  const onMove = (event: React.PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    const px = ((event.clientX - box.left) / box.width) * W;
    const index = Math.round(((px - PAD.left) / plotW) * (TIMES.length - 1));
    setHover(index < 0 || index > shown ? null : index);
  };
  return (
    <figure className={cn("bg-background relative rounded-xl border px-3 pt-3 pb-1", className)}>
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-3 px-1">
        <span className="text-sm font-medium">{title}</span>
        <span className="text-faint text-xs">{subtitle}</span>
      </figcaption>
      {series.length > 1 && (
        <div className="text-muted-foreground flex gap-3 px-1 pt-1.5 text-xs">
          {series.map((item) => (
            <span key={item.label} className="flex items-center gap-1.5"><i className="h-0.5 w-3 rounded-full" style={{ background: item.color }} />{item.label}</span>
          ))}
        </div>
      )}
      <svg viewBox={`0 0 ${W} ${height}`} className="w-full touch-none select-none" role="img" aria-label={`${title} over the load test`} onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(tick)} y2={y(tick)} stroke="var(--border)" strokeDasharray={tick ? "2 4" : undefined} />
            <text x={PAD.left - 6} y={y(tick) + 3.5} textAnchor="end" className="fill-[var(--faint)] text-[10px] tabular-nums">{tick}</text>
          </g>
        ))}
        {TIMES.map((time, index) => time % 60 === 0 && (
          <text key={time} x={x(index)} y={height - 6} textAnchor="middle" className="fill-[var(--faint)] text-[10px] tabular-nums">{clock(time)}</text>
        ))}
        {cap !== undefined && (
          <g>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(cap)} y2={y(cap)} stroke="var(--muted-foreground)" strokeDasharray="5 4" strokeWidth={1} opacity={0.6} />
            <text x={W - PAD.right + 6} y={y(cap) + 3.5} className="fill-[var(--muted-foreground)] text-[10px]">admission cap</text>
          </g>
        )}
        {series.length === 1 && shown > 0 && (
          <path d={`${path(series[0].values)}V${y(0)}H${x(0)}Z`} fill={series[0].color} opacity={0.12} />
        )}
        {series.map((item) => (
          <path key={item.label} d={path(item.values)} fill="none" stroke={item.color} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
        ))}
        {series.map((item, order) => {
          const value = item.values[shown];
          const labelY = y(value) + 3.5 + (series.length > 1 && order === 1 && Math.abs(value - series[0].values[shown]) * (plotH / max) < 12 ? 12 : 0);
          return (
            <g key={item.label}>
              <circle cx={x(shown)} cy={y(value)} r={4} fill={item.color} stroke="var(--background)" strokeWidth={2} />
              <text x={x(shown) + 8} y={labelY} className="fill-[var(--foreground)] text-[10px] font-medium tabular-nums">{value} {series.length > 1 ? item.label : ""}</text>
            </g>
          );
        })}
        {at !== null && (
          <line x1={x(at)} x2={x(at)} y1={PAD.top} y2={PAD.top + plotH} stroke="var(--muted-foreground)" strokeWidth={1} />
        )}
        <rect x={PAD.left} y={PAD.top} width={plotW} height={plotH} fill="transparent" />
      </svg>
      {at !== null && (
        <div
          className="bg-popover pointer-events-none absolute top-12 z-10 rounded-lg border px-2.5 py-1.5 text-xs shadow-md"
          style={{ left: `calc(${(x(at) / W) * 100}% + ${at > (TIMES.length * 2) / 3 ? -140 : 12}px)` }}
        >
          <div className="text-faint mb-0.5 tabular-nums">T+{clock(TIMES[at])}</div>
          {series.map((item) => (
            <div key={item.label} className="flex items-center gap-2">
              <i className="size-2 rounded-full" style={{ background: item.color }} />
              <span className="text-muted-foreground">{item.label}</span>
              <span className="ms-auto font-medium tabular-nums">{item.values[at]}</span>
            </div>
          ))}
        </div>
      )}
    </figure>
  );
}
