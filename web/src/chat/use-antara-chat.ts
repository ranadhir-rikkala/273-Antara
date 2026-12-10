import { useExternalStoreRuntime, type AppendMessage, type ThreadMessageLike } from "@assistant-ui/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, postJson, type Identity } from "@/lib/api";
import { HELD, TERMINAL, sleep, type RunState } from "@/lib/antara";

// Chats are threads of questions. Each question is a Temporal agent run that the assistant message
// follows by polling /agent/runs/{id}, so an answer survives a reload, an outage or a closed tab.
// Threads live in this browser, per person; the runs themselves live on the server.

export type Phase = "sending" | "working" | "unavailable" | "done" | "gone";
export type ChatItem = {
  id: string;
  role: "user" | "assistant";
  text: string;
  runId?: string;
  traceId?: string | null;
  question?: string;
  askedAt: number;
  phase?: Phase;
  state?: RunState;
  waited?: boolean;
};

type SavedRun = { run_id: string; trace_id: string | null; question: string; asked: number };
export type ChatThread = { id: string; title: string; updated: number; archived?: boolean; runs: SavedRun[] };

const UNAVAILABLE_AFTER_MS = 5000;
const FAST_POLLS = 40;
const MAX_THREADS = 50;
const MAX_RUNS = 40;

const threadsKey = (user: string) => `antara.threads.${user}`;
const currentKey = (user: string) => `antara.thread.${user}`;

function loadThreads(user: string): ChatThread[] {
  try {
    const saved = JSON.parse(localStorage.getItem(threadsKey(user)) || "[]");
    return Array.isArray(saved) ? saved : [];
  } catch {
    return [];
  }
}

function saveThreads(user: string, threads: ChatThread[]) {
  try {
    localStorage.setItem(threadsKey(user), JSON.stringify(threads.slice(0, MAX_THREADS)));
  } catch {
    /* storage full or blocked: chats last for this tab only */
  }
}

function rememberCurrent(user: string, id: string | null) {
  try {
    if (id) localStorage.setItem(currentKey(user), id);
    else localStorage.removeItem(currentKey(user));
  } catch {
    /* best effort */
  }
}

export function placeholder(item: ChatItem) {
  const state = item.state;
  if (item.phase === "gone") return "This question is no longer available.";
  if (item.phase === "sending" || !state) return "Searching documents";
  if (HELD.has(state.status)) {
    return `Your request is waiting for a manager's approval${state.escalated ? " (escalated to security leads)" : ""}.`;
  }
  if (state.answer) return state.answer;
  return TERMINAL.has(state.status) ? "No answer." : "Searching documents";
}

const itemsFor = (thread: ChatThread | undefined): ChatItem[] =>
  (thread?.runs || []).flatMap((run) => [
    { id: `${run.run_id}:q`, role: "user" as const, text: run.question, askedAt: run.asked },
    {
      id: `${run.run_id}:a`, role: "assistant" as const, text: "", runId: run.run_id, traceId: run.trace_id,
      question: run.question, askedAt: run.asked, phase: "working" as const,
    },
  ]);

export function useAntaraChat(identity: Identity | null) {
  const user = identity?.user ?? "";
  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [items, setItems] = useState<ChatItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);
  const threadsRef = useRef<ChatThread[]>([]);
  const currentRef = useRef<string | null>(null);

  const writeThreads = useCallback(
    (change: (all: ChatThread[]) => ChatThread[]) => {
      const next = change(threadsRef.current).sort((a, b) => b.updated - a.updated);
      threadsRef.current = next;
      setThreads(next);
      if (user) saveThreads(user, next);
    },
    [user],
  );

  const patch = useCallback((id: string, change: Partial<ChatItem>) => {
    setItems((all) => all.map((item) => (item.id === id ? { ...item, ...change } : item)));
  }, []);

  const follow = useCallback(
    async (run: SavedRun, threadId: string, mine: number, botId = `${run.run_id}:a`) => {
      let unavailableSince: number | null = null;
      let waited = false;
      for (let attempt = 0; attempt < 2400 && generation.current === mine; attempt++) {
        try {
          const state = await api<RunState>(`/agent/runs/${run.run_id}`);
          if (generation.current !== mine) return;
          unavailableSince = null;
          const done = TERMINAL.has(state.status);
          patch(botId, { state, phase: done ? "done" : "working" });
          if (done) return;
        } catch (failure) {
          const status = failure instanceof ApiError ? failure.status : 0;
          if (status === 404) {
            if (generation.current !== mine) return;
            // The server no longer has this run (expired or reset): drop it from the chat.
            const userId = botId.replace(/:a$/, ":q");
            setItems((all) => all.filter((item) => item.id !== botId && item.id !== userId));
            writeThreads((all) => all.map((thread) => (thread.id === threadId ? { ...thread, runs: thread.runs.filter((r) => r.run_id !== run.run_id) } : thread)));
            return;
          }
          if (status === 503) {
            unavailableSince ??= Date.now();
            if (Date.now() - unavailableSince >= UNAVAILABLE_AFTER_MS || waited) {
              waited = true;
              patch(botId, { phase: "unavailable", waited: true });
            }
          }
        }
        await sleep(attempt < FAST_POLLS ? 500 : 1500);
      }
    },
    [patch, writeThreads],
  );

  const switchTo = useCallback(
    (id: string | null) => {
      const mine = ++generation.current;
      const thread = threadsRef.current.find((item) => item.id === id);
      const target = thread ? thread.id : null;
      currentRef.current = target;
      setCurrentId(target);
      setError(null);
      if (user) rememberCurrent(user, target);
      setItems(itemsFor(thread));
      for (const run of thread?.runs || []) follow(run, thread!.id, mine);
    },
    [follow, user],
  );

  // A different person: their own chats, opened where they left off.
  useEffect(() => {
    const saved = user ? loadThreads(user) : [];
    threadsRef.current = saved;
    setThreads(saved);
    let last: string | null = null;
    try {
      last = user ? localStorage.getItem(currentKey(user)) : null;
    } catch {
      last = null;
    }
    switchTo(saved.some((thread) => thread.id === last) ? last : null);
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  const ask = useCallback(
    async (question: string) => {
      question = question.trim();
      if (!question || !user) return;
      let threadId = currentRef.current;
      if (!threadId) {
        threadId = `chat-${Date.now().toString(36)}`;
        const created: ChatThread = { id: threadId, title: question.slice(0, 80), updated: Date.now(), runs: [] };
        writeThreads((all) => [created, ...all]);
        currentRef.current = threadId;
        setCurrentId(threadId);
        rememberCurrent(user, threadId);
      }
      const mine = generation.current;
      const stamp = Date.now();
      const local = `local-${stamp}`;
      setError(null);
      setItems((all) => [
        ...all,
        { id: `${local}:q`, role: "user", text: question, askedAt: stamp },
        { id: `${local}:a`, role: "assistant", text: "", question, askedAt: stamp, phase: "sending" },
      ]);
      const history = items
        .filter((item) => item.role === "assistant" && item.phase === "done" && item.state?.answer && item.question)
        .slice(-3)
        .map((item) => ({ question: item.question!, answer: item.state!.answer! }));
      const last = items.findLast((item) => item.role === "assistant");
      const reply_to = last?.phase === "done" && last.state?.clarify ? last.runId : undefined;
      try {
        const { run_id, trace_id } = await postJson<{ run_id: string; trace_id: string | null }>("/agent/runs", { question, history, ...(reply_to && { reply_to }) });
        const run: SavedRun = { run_id, trace_id, question, asked: stamp };
        const owner = threadId;
        writeThreads((all) =>
          all.map((thread) => (thread.id === owner ? { ...thread, updated: Date.now(), runs: [...thread.runs, run].slice(-MAX_RUNS) } : thread)),
        );
        if (generation.current !== mine) return;
        // Message ids stay as they were: a changed id would look like a second branch to the runtime.
        patch(`${local}:a`, { runId: run_id, traceId: trace_id, phase: "working" });
        await follow(run, owner, mine, `${local}:a`);
      } catch (failure) {
        setItems((all) => all.filter((item) => !item.id.startsWith(`${local}:`)));
        setError((failure as Error).message);
      }
    },
    [follow, items, patch, user, writeThreads],
  );

  const onNew = useCallback(
    async (message: AppendMessage) => {
      await ask(message.content.map((part) => (part.type === "text" ? part.text : "")).join("\n"));
    },
    [ask],
  );

  const convertMessage = useCallback(
    (item: ChatItem): ThreadMessageLike => ({
      id: item.id,
      role: item.role,
      createdAt: new Date(item.askedAt),
      content: [{ type: "text", text: item.role === "user" ? item.text : placeholder(item) }],
      ...(item.role === "assistant" && {
        status:
          item.phase === "done" || item.phase === "gone" || (item.state && HELD.has(item.state.status))
            ? { type: "complete", reason: "stop" }
            : { type: "running" },
      }),
    }),
    [],
  );

  const removeThread = useCallback(
    (id: string) => {
      writeThreads((all) => all.filter((thread) => thread.id !== id));
      if (currentRef.current === id) switchTo(null);
    },
    [switchTo, writeThreads],
  );

  const setArchived = useCallback(
    (id: string, archived: boolean) => {
      writeThreads((all) => all.map((thread) => (thread.id === id ? { ...thread, archived } : thread)));
      if (archived && currentRef.current === id) switchTo(null);
    },
    [switchTo, writeThreads],
  );

  const isRunning = items.some((item) => item.role === "assistant" && item.phase === "sending");
  const runtime = useExternalStoreRuntime<ChatItem>({
    messages: items,
    isRunning,
    convertMessage,
    onNew,
    isDisabled: !identity,
    unstable_capabilities: { copy: true },
    adapters: {
      threadList: {
        threadId: currentId ?? undefined,
        threads: threads.filter((thread) => !thread.archived).map((thread) => ({ status: "regular" as const, id: thread.id, title: thread.title })),
        archivedThreads: threads.filter((thread) => thread.archived).map((thread) => ({ status: "archived" as const, id: thread.id, title: thread.title })),
        onSwitchToNewThread: () => switchTo(null),
        onSwitchToThread: (id: string) => switchTo(id),
        onRename: (id: string, title: string) => writeThreads((all) => all.map((thread) => (thread.id === id ? { ...thread, title } : thread))),
        onArchive: (id: string) => setArchived(id, true),
        onUnarchive: (id: string) => setArchived(id, false),
        onDelete: (id: string) => removeThread(id),
      },
    },
  });
  const byId = useMemo(() => new Map(items.map((item) => [item.id, item])), [items]);
  return { runtime, byId, ask, error, clearError: () => setError(null), newChat: () => switchTo(null) };
}
