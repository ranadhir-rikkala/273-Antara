import { ChevronRightIcon, DownloadIcon, ScrollTextIcon, SearchIcon } from "lucide-react";
import { Fragment, useEffect, useState } from "react";
import { Empty, ErrorText, Filter } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { api, apiBlob } from "@/lib/api";
import { DATE_TIME } from "@/lib/antara";
import { AUDIT_KINDS, AUDIT_PERIODS, csvName, rowAbout, rowFacts, rowWho, trailQuery, type AuditFilters, type AuditKind, type AuditPeriod, type AuditRow } from "@/lib/audit";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";

const SHOWN = 300;
const KIND_LABEL = Object.fromEntries(AUDIT_KINDS) as Record<string, string>;

function when(iso: string) {
  return DATE_TIME.format(new Date(iso));
}

export function AuditTrail({ intro }: { intro?: string }) {
  const [days, setDays] = useState<AuditPeriod>("30");
  const [kind, setKind] = useState<AuditKind>("all");
  const [typed, setTyped] = useState("");
  const [actor, setActor] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => setActor(typed.trim()), 350);
    return () => clearTimeout(timer);
  }, [typed]);
  const filters: AuditFilters = { days, kind, actor };
  const query = trailQuery(filters);
  const { data, error } = usePolled(() => api<AuditRow[]>(`/governance/audit?${query}`), [query]);
  const download = async () => {
    setProblem(null);
    try {
      const blob = await apiBlob(`/governance/audit.csv?${query}`);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = csvName(filters);
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (failure) {
      setProblem((failure as Error).message);
    }
  };
  const rows = data || [];
  return (
    <div className="grid gap-4">
      <p className="text-muted-foreground text-sm">{intro || "Every approval decision, access review, access change and governance action, newest first. Read-only."}</p>
      <div className="flex flex-wrap items-center gap-2">
        <Select value={kind} onValueChange={(value) => setKind(value as AuditKind)}>
          <SelectTrigger aria-label="Kind of event" className="h-9 w-44 rounded-full"><SelectValue /></SelectTrigger>
          <SelectContent>
            {AUDIT_KINDS.map(([value, label]) => <SelectItem key={value} value={value}>{label}</SelectItem>)}
          </SelectContent>
        </Select>
        <label className="relative">
          <span className="sr-only">Who did it</span>
          <SearchIcon className="text-faint pointer-events-none absolute start-3 top-1/2 size-3.5 -translate-y-1/2" />
          <Input value={typed} onChange={(event) => setTyped(event.target.value)} placeholder="Who (user id)" className="h-9 w-40 rounded-full ps-8" />
        </label>
        <Filter value={days} onChange={setDays} options={AUDIT_PERIODS} />
        <Button size="sm" variant="outline" className="ms-auto rounded-full" onClick={download}><DownloadIcon /> Export CSV</Button>
      </div>
      <ErrorText>{error || problem}</ErrorText>
      {data && !rows.length ? (
        <Empty title="Nothing matches" icon={ScrollTextIcon}>Try a longer period, another kind or clear the person filter.</Empty>
      ) : (
        <div className="bg-card overflow-x-auto rounded-2xl border">
          <table className="w-full text-sm">
            <thead className="text-muted-foreground border-b text-start text-xs">
              <tr>
                <th className="w-8 px-2 py-2.5" aria-label="Expand" />
                <th className="px-3 py-2.5 text-start font-medium">When</th>
                <th className="px-3 py-2.5 text-start font-medium">Who</th>
                <th className="px-3 py-2.5 text-start font-medium">What happened</th>
                <th className="px-3 py-2.5 text-start font-medium">About</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.slice(0, SHOWN).map((row) => {
                const expanded = open === row.audit_id;
                const toggle = () => setOpen(expanded ? null : row.audit_id);
                return (
                  <Fragment key={row.audit_id}>
                    <tr className={cn("hover:bg-foreground/[0.03] cursor-pointer", expanded && "bg-primary/[0.04]")} onClick={toggle}>
                      <td className="px-2 py-2">
                        <button
                          type="button"
                          aria-expanded={expanded}
                          aria-label={expanded ? "Hide detail" : "Show detail"}
                          onClick={(event) => {
                            event.stopPropagation();
                            toggle();
                          }}
                          className="text-faint hover:text-foreground grid size-6 place-items-center rounded-md"
                        >
                          <ChevronRightIcon className={cn("size-4 transition-transform", expanded && "rotate-90")} />
                        </button>
                      </td>
                      <td className="text-faint px-3 py-2 whitespace-nowrap tabular-nums">{when(row.created_at)}</td>
                      <td className="px-3 py-2 whitespace-nowrap" title={row.actor_id}>{rowWho(row)}</td>
                      <td className="px-3 py-2">
                        <span className="block font-medium">{row.event}</span>
                        <span className="text-faint text-xs">{KIND_LABEL[row.kind] || row.kind}</span>
                      </td>
                      <td className="text-muted-foreground max-w-sm truncate px-3 py-2 text-xs" title={rowAbout(row)}>{rowAbout(row) || "–"}</td>
                    </tr>
                    {expanded && (
                      <tr className="bg-primary/[0.04]">
                        <td />
                        <td colSpan={4} className="px-3 pt-1 pb-4">
                          <dl className="grid grid-cols-[minmax(8rem,max-content)_1fr] gap-x-6 gap-y-1.5 text-xs">
                            <dt className="text-muted-foreground">Time</dt>
                            <dd className="tabular-nums">{new Date(row.created_at).toLocaleString()}</dd>
                            <dt className="text-muted-foreground">Done by</dt>
                            <dd>
                              {rowWho(row)}
                              {rowWho(row) !== row.actor_id && <span className="text-faint"> ({row.actor_id})</span>}
                            </dd>
                            <dt className="text-muted-foreground">What happened</dt>
                            <dd>{row.event}</dd>
                            {rowFacts(row).map(([name, value], index) => (
                              <Fragment key={`${name}-${index}`}>
                                <dt className="text-muted-foreground">{name}</dt>
                                <dd className="break-all">{value}</dd>
                              </Fragment>
                            ))}
                            <dt className="text-muted-foreground">Event code</dt>
                            <dd className="text-faint"><code>{row.action}</code></dd>
                            <dt className="text-muted-foreground">Record</dt>
                            <dd className="text-faint"><code>{row.audit_id}</code></dd>
                          </dl>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
          {rows.length > SHOWN && <p className="text-faint border-t px-4 py-2.5 text-xs">Showing the newest {SHOWN} of {rows.length}. Export CSV for all of them.</p>}
        </div>
      )}
    </div>
  );
}
