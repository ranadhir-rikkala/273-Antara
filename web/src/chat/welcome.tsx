import { BookOpenIcon, ChevronLeftIcon, ChevronRightIcon, FileTextIcon, LockIcon, SearchIcon, ShieldCheckIcon } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type FC } from "react";
import { McpConnect } from "@/components/mcp-connect";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { roleOf } from "@/lib/antara";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import suggestions from "../../../api/static/suggestions.json";

export const AskContext = createContext<(question: string) => void>(() => {});

// Shared with tests/test_suggestions.py, which checks every suggestion takes the path it promises.
type Prompt = { label: string; q: string; groups: string[]; note?: string };
const TIERS: { label: string; prompts: Prompt[] }[] = suggestions.tiers;
const BROWSE: { title: string; questions: { q: string; kind?: string }[] }[] = suggestions.browse;

function greeting(hour: number) {
  return hour < 5 ? "Working late" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

/** The empty chat: a greeting by name is the one loud thing on the page, set in the display serif. */
export const AntaraWelcome: FC = () => {
  const { identity } = useSession();
  const name = identity ? identity.user.charAt(0).toUpperCase() + identity.user.slice(1) : "";
  return (
    <div className="mb-7 flex flex-col items-center px-2 text-center">
      <span className="bg-accent text-primary mb-5 flex size-12 items-center justify-center rounded-2xl shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--primary)_14%,transparent)]" aria-hidden>
        <svg width="24" height="24" viewBox="0 0 32 32"><rect x="3" y="3" width="26" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="3" /><circle cx="16" cy="16" r="5" fill="currentColor" /></svg>
      </span>
      <h1 className="font-display text-[clamp(2rem,4.6vw,2.85rem)] leading-[1.08] font-[520] tracking-[-0.02em]">
        {greeting(new Date().getHours())}{name && `, ${name}`}
      </h1>
      <p className="text-muted-foreground mt-2.5 text-[0.95rem]">What do you need from IT or security today?</p>
    </div>
  );
};

function useRole() {
  const { identity } = useSession();
  return identity ? roleOf(identity.groups) : "";
}

/** Left of the composer's toolbar: whose permissions this search runs with. */
export const ComposerScope: FC = () => {
  const role = useRole();
  return (
    <span className="text-muted-foreground inline-flex h-7 items-center gap-1.5 rounded-full px-2 text-xs" title="Answers use only documents this role may read">
      <ShieldCheckIcon className="text-signal size-3.5" />
      Searching as {role}
    </span>
  );
};

/** Right of the composer's toolbar: the private model answering. */
export const ComposerModel: FC = () => {
  const { config, has } = useSession();
  return (
    <>
      <McpConnect label="Connect via MCP" compact />
      {config?.model && has("operators") && <span className="text-faint me-1 hidden text-xs sm:inline" title="Runs inside the company network">{config.model}</span>}
    </>
  );
};

/** Under the composer in an empty chat: the tray, the suggestion pills and the promise. */
export const AntaraEmptyFooter: FC = () => (
  <div className="flex flex-col items-center gap-6">
    <div className="bg-muted -mt-4 flex w-[calc(100%-2.5rem)] items-center gap-1 rounded-b-2xl border border-t-0 px-3 pt-5 pb-2">
      <BrowseQuestions />
      <a href="#documents" className="text-muted-foreground hover:text-foreground hover:bg-accent inline-flex h-8 items-center gap-2 rounded-lg px-2.5 text-sm transition-colors">
        <FileTextIcon className="size-4" />
        Documents you can search
      </a>
    </div>
    <SuggestionRow />
    <p className="text-muted-foreground flex max-w-md items-start gap-2 pt-5 text-start text-xs leading-relaxed">
      <LockIcon className="text-signal mt-0.5 size-3.5 shrink-0" />
      Answers come only from company documents you may read. Nothing you type leaves the company network.
    </p>
  </div>
);

const SuggestionRow: FC = () => {
  const ask = useContext(AskContext);
  const { has } = useSession();
  const strip = useRef<HTMLDivElement>(null);
  const prompts = TIERS.flatMap((tier) => tier.prompts).map((prompt) => ({ ...prompt, allowed: has(...prompt.groups) }));
  const ordered = [...prompts.filter((p) => p.allowed), ...prompts.filter((p) => !p.allowed)];
  const [edges, setEdges] = useState({ start: true, end: false });
  const measure = () => {
    const box = strip.current;
    if (box) setEdges({ start: box.scrollLeft < 4, end: box.scrollLeft + box.clientWidth >= box.scrollWidth - 4 });
  };
  useEffect(measure, []);
  const scroll = (direction: number) => strip.current?.scrollBy({ left: direction * 320, behavior: "smooth" });
  return (
    <div className="relative w-full">
      <div ref={strip} onScroll={measure} className="flex gap-2 overflow-x-auto scroll-smooth px-1 py-0.5 [scrollbar-width:none]" aria-label="Suggested questions">
        {ordered.map((prompt) => (
          <button
            key={prompt.label}
            type="button"
            title={prompt.allowed ? prompt.q : "Restricted for your role: the assistant will not find it"}
            onClick={() => ask(prompt.q)}
            className={cn(
              "sample bg-card hover:bg-accent hover:text-primary hover:border-primary/25 text-foreground/80 inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3.5 text-sm transition-colors",
              !prompt.allowed && "locked text-faint bg-transparent border-dashed",
            )}
          >
            {!prompt.allowed && <LockIcon className="size-3.5" />}
            {prompt.label}
            {prompt.allowed && prompt.note && <span className="text-faint text-xs">{prompt.note}</span>}
          </button>
        ))}
      </div>
      {!edges.start && (
        <>
          <div className="from-background pointer-events-none absolute inset-y-0 start-0 w-16 bg-linear-to-r" />
          <button type="button" aria-label="Earlier suggestions" onClick={() => scroll(-1)} className="bg-background hover:bg-accent absolute start-0 top-1/2 hidden size-8 -translate-y-1/2 items-center justify-center rounded-full border sm:flex">
            <ChevronLeftIcon className="size-4" />
          </button>
        </>
      )}
      {!edges.end && (
        <>
          <div className="from-background pointer-events-none absolute inset-y-0 end-0 w-16 bg-linear-to-l" />
          <button type="button" aria-label="More suggestions" onClick={() => scroll(1)} className="bg-background hover:bg-accent absolute end-0 top-1/2 hidden size-8 -translate-y-1/2 items-center justify-center rounded-full border sm:flex">
            <ChevronRightIcon className="size-4" />
          </button>
        </>
      )}
    </div>
  );
};

const BrowseQuestions: FC = () => {
  const ask = useContext(AskContext);
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const groups = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    return BROWSE.map((group) => ({ ...group, questions: group.questions.filter((item) => words.every((word) => item.q.toLowerCase().includes(word))) })).filter(
      (group) => group.questions.length,
    );
  }, [filter]);
  return (
    <Dialog open={open} onOpenChange={(next) => (setOpen(next), setFilter(""))}>
      <DialogTrigger asChild>
        <button id="browse-open" type="button" className="text-muted-foreground hover:text-foreground hover:bg-accent inline-flex h-8 items-center gap-2 rounded-lg px-2.5 text-sm transition-colors">
          <BookOpenIcon className="size-4" />
          Browse questions
        </button>
      </DialogTrigger>
      <DialogContent id="browse" className="bg-popover max-h-[85vh] gap-0 overflow-hidden p-0 sm:max-w-2xl">
        <DialogHeader className="border-b px-5 pt-5 pb-4">
          <DialogTitle>Browse questions</DialogTitle>
          <DialogDescription>Real scenarios from IT, security and engineering. Pick one to ask it.</DialogDescription>
          <div className="relative mt-3">
            <SearchIcon className="text-faint absolute start-3 top-1/2 size-4 -translate-y-1/2" />
            <input
              id="browse-filter"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter questions"
              aria-label="Filter questions"
              autoComplete="off"
              className="bg-card placeholder:text-faint focus:border-ring h-10 w-full rounded-xl border ps-9 pe-3 text-sm outline-none"
            />
          </div>
        </DialogHeader>
        <div className="max-h-[60vh] space-y-6 overflow-y-auto px-3 py-4">
          {groups.map((group) => (
            <section key={group.title} className="space-y-1">
              <h3 className="text-muted-foreground px-2.5 text-xs font-medium">{group.title}</h3>
              <ul>
                {group.questions.map((item) => (
                  <li key={item.q}>
                    <button
                      type="button"
                      className="browse-q hover:bg-accent flex w-full items-start justify-between gap-3 rounded-lg px-2.5 py-2 text-start text-sm transition-colors"
                      onClick={() => {
                        setOpen(false);
                        ask(item.q);
                      }}
                    >
                      <span>{item.q}</span>
                      {item.kind && <span className="text-faint shrink-0 pt-0.5 text-xs">{item.kind}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {!groups.length && <p className="text-muted-foreground py-8 text-center text-sm">No question matches that filter.</p>}
        </div>
      </DialogContent>
    </Dialog>
  );
};
