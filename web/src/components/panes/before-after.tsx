import { ArrowRightIcon } from "lucide-react";
import { Change, Pane, Standalone } from "./impact";
import { Num } from "@/components/num";
import { periodHeads } from "@/lib/numerals";
import { KINDS, span, type Impact } from "./impact-data";

const LABELS: Record<string, string> = {
  deflection_rate: "Questions solved without a ticket",
  time_to_access_seconds: "Median time to access",
  auto_approval_rate: "Requests approved by policy",
  within_sla_rate: "Requests decided within SLA",
  resolve_seconds: "Median ticket resolution",
  time_boxed_share: "Grants that expire on their own",
  standing_privileged: "Standing write or admin grants",
  weekly_active: "People using Antara each week",
  questions_per_active_user: "Questions per active person",
  hours_saved_per_week: "Hours saved per week",
};

function label(data: Impact, key: string): string {
  return key === "within_sla_rate" ? `Requests decided within ${data.assumptions.approval_sla_hours} h` : LABELS[key] || key;
}

function Comparison({ data }: { data: Impact }) {
  const { before, after, metrics } = data.before_after;
  const [first, last] = periodHeads(before, after);
  return (
    <table className="w-full text-sm">
      <caption className="sr-only">Each measure in the {first.toLowerCase()} and the {last.toLowerCase()} of the window</caption>
      <thead className="text-faint text-xs">
        <tr>
          <th scope="col" className="pb-2 text-start font-normal">Measure</th>
          <th scope="col" className="pb-2 ps-3 text-end font-normal whitespace-nowrap">{first}<span className="block text-[10px]">{span(before)}</span></th>
          <th scope="col" className="w-6 pb-2" aria-hidden />
          <th scope="col" className="pb-2 text-end font-normal whitespace-nowrap">{last}<span className="block text-[10px]">{span(after)}</span></th>
          <th scope="col" className="pb-2 ps-3 text-end font-normal">Change</th>
        </tr>
      </thead>
      <tbody>
        {metrics.map((item) => (
          <tr key={item.key} className="border-t">
            <th scope="row" className="text-muted-foreground py-2 text-start text-xs font-normal">{label(data, item.key)}</th>
            <td className="text-muted-foreground py-2 ps-3 text-end"><Num value={item.before} kind={KINDS[item.unit]} plain /></td>
            <td className="text-faint py-2 text-center" aria-hidden><ArrowRightIcon className="mx-auto size-3.5" /></td>
            <td className="py-2 text-end font-medium"><Num value={item.after} kind={KINDS[item.unit]} /></td>
            <td className="py-2 ps-3 text-end"><Change item={item} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function BeforeAfterPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="Before and after"
      why="The same measures in the first week of the window and the last 7 days, so the change shows the trend rather than a single good day."
      empty={(data) => (data.before_after.metrics.every((item) => item.before == null && item.after == null) ? "Not enough history to compare yet." : null)}
    >
      {(data) => <div className="-mx-1 overflow-x-auto px-1"><Comparison data={data} /></div>}
    </Pane>
  );
}

export function BeforeAfter({ className }: { className?: string }) {
  return (
    <Standalone>
      <BeforeAfterPane className={className} />
    </Standalone>
  );
}
