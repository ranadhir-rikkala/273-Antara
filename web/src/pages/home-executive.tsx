import type { ReactNode } from "react";
import { stamp } from "@/components/insights/format";
import { Empty, Filter, Page, PageHeader } from "@/components/page";
import {
  AccessFunnel, AccessHygiene, AdoptionTrend, BeforeAfter, DeflectionTrend, HoursSavedTrend, IMPACT_GROUPS, ImpactProvider, ResolutionFunnel,
  RoiCalculator, RoiHero, SyntheticBadge, TimeToAccessTrend, TopTopics, useImpact, WINDOWS,
} from "@/components/panes";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-3" aria-label={title}>
      <h2 className="text-faint text-[11px] font-medium tracking-wider uppercase">{title}</h2>
      {children}
    </section>
  );
}

function Pair({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return <div className={cn("grid items-start gap-4", wide ? "xl:grid-cols-2" : "lg:grid-cols-2")}>{children}</div>;
}

function WindowFilter() {
  const { settings, update } = useImpact();
  return <Filter value={settings.window} onChange={(window) => update({ window })} options={WINDOWS} />;
}

function Board({ embedded }: { embedded: boolean }) {
  const { data } = useImpact();
  return (
    <div className="grid gap-7">
      {embedded ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-muted-foreground max-w-xl text-sm">What Antara gave back to the business, measured from the audit log, tickets, approvals and grants.</p>
          <div className="flex items-center gap-2">
            {data && <SyntheticBadge share={data.synthetic_share} full />}
            <WindowFilter />
          </div>
        </div>
      ) : (
        <PageHeader title="Business impact">
          {data && <SyntheticBadge share={data.synthetic_share} full />}
          <WindowFilter />
        </PageHeader>
      )}
      <Section title="Return">
        <RoiHero />
        <BeforeAfter />
      </Section>
      <Section title="Funnels">
        <Pair wide>
          <ResolutionFunnel />
          <AccessFunnel />
        </Pair>
      </Section>
      <Section title="Trends">
        <Pair>
          <DeflectionTrend />
          <TimeToAccessTrend />
          <AdoptionTrend />
          <HoursSavedTrend />
        </Pair>
      </Section>
      <Section title="Hygiene and demand">
        <Pair wide>
          <AccessHygiene />
          <TopTopics />
        </Pair>
      </Section>
      <Section title="Calculator">
        <RoiCalculator />
      </Section>
      {data && <p className="text-faint text-xs">Read from Postgres at {stamp(data.generated_at)}. Nothing here leaves the network.</p>}
    </div>
  );
}

export function ExecutiveHome({ embedded = false }: { embedded?: boolean }) {
  const { has } = useSession();
  if (!has(...IMPACT_GROUPS)) {
    return (
      <Page>
        <Empty title="Business impact is for leaders, operators and auditors">The service desk sees desk metrics in Insights instead.</Empty>
      </Page>
    );
  }
  const board = (
    <ImpactProvider>
      <Board embedded={embedded} />
    </ImpactProvider>
  );
  return embedded ? board : <Page className="max-w-7xl">{board}</Page>;
}
