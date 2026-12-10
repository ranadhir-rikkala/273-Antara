import { useMemo } from "react";
import { api } from "@/lib/api";
import { usePolled } from "@/lib/session";
import { cn } from "@/lib/utils";

const SERVICES: Record<string, string> = { policy: "Policy", system: "Antara", agent: "Assistant" };

export function usePeopleNames(): (id: string | null | undefined) => string {
  const { data } = usePolled(() => api<{ people: { user_id: string; display_name: string }[] }>("/directory"));
  return useMemo(() => {
    const names = new Map((data?.people || []).map((person) => [person.user_id, person.display_name]));
    return (id: string | null | undefined) => (id ? names.get(id) || SERVICES[id] || id : "");
  }, [data]);
}

const TONES = ["--series-1", "--series-3", "--series-2", "--series-4"];

function toneOf(name: string) {
  let hash = 0;
  for (const char of name.toLowerCase()) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return TONES[hash % TONES.length];
}

/** A person's initial on a tint that stays the same for them everywhere in the app. */
export function PersonInitial({ name, className }: { name: string; className?: string }) {
  const tone = toneOf(name);
  return (
    <span
      className={cn("flex size-8 shrink-0 items-center justify-center rounded-full text-[13px] font-semibold uppercase", className)}
      style={{
        background: `color-mix(in oklab, var(${tone}) 16%, var(--background))`,
        color: `color-mix(in oklab, var(${tone}) 72%, var(--foreground))`,
      }}
      aria-hidden
    >
      {name.slice(0, 1)}
    </span>
  );
}
