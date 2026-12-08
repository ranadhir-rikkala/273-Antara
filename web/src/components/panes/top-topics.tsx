import { BarList, COLORS, DataTable } from "@/components/insights/charts";
import { Pane, Standalone } from "./impact";
import type { Impact } from "./impact-data";

function rows(data: Impact) {
  return data.topics.map((topic) => ({
    key: topic.key,
    label: topic.key,
    values: [topic.count],
    note: `${topic.tickets} ticket${topic.tickets === 1 ? "" : "s"} filed on the same topic`,
  }));
}

function TopTopicsPane({ className }: { className?: string }) {
  return (
    <Pane
      className={className}
      title="What people ask about"
      why="Questions by topic, with the tickets filed on the same topic. A topic with many tickets is where a better document pays off next."
      empty={(data) => (data.topics.length ? null : "No questions in this window yet.")}
      table={(data) => <DataTable columns={["Topic", "Questions", "Tickets"]} rows={data.topics.map((topic) => [topic.key, topic.count, topic.tickets])} />}
    >
      {(data) => <BarList rows={rows(data)} segments={[{ key: "questions", label: "questions", color: COLORS[0] }]} />}
    </Pane>
  );
}

export function TopTopics({ className }: { className?: string }) {
  return (
    <Standalone>
      <TopTopicsPane className={className} />
    </Standalone>
  );
}
