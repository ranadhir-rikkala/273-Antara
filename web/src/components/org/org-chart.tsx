import {
  ChevronRightIcon,
  ChevronsDownUpIcon,
  ChevronsUpDownIcon,
  LocateFixedIcon,
  MaximizeIcon,
  MinimizeIcon,
  ScanIcon,
  SearchIcon,
  XIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "lucide-react";
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode, type RefObject } from "react";
import { Filter } from "@/components/page";
import { frameView, visiblePort } from "@/lib/org-view";
import { cn } from "@/lib/utils";
import type { ActionContext, PersonAction } from "./actions";
import { HOVER_CARD_W, PersonHoverCard } from "./hover-card";
import { CARD_H, CARD_W, DEPT_VAR, chainOf, departmentStyle, elbow, layoutOrg, matches, withReports, type Org, type Person, type Placed } from "./model";
import { Avatar, DepartmentChip, GroupBadge, badgeGroups } from "./person-bits";

type View = { x: number; y: number; k: number };
type Props = {
  org: Org;
  context: ActionContext;
  actions: PersonAction[];
  teamRoot: string | null;
  onTeamRoot: (id: string | null) => void;
  reveal: { id: string; at: number } | null;
  onOpen: (id: string) => void;
  onAction: (action: PersonAction, person: Person) => void;
};

const MIN_K = 0.3;
const MAX_K = 1.6;
const PAD = 40;
const READABLE = 0.75;
const clampK = (k: number) => Math.min(MAX_K, Math.max(MIN_K, k));

export function OrgChart({ org, context, actions, teamRoot, onTeamRoot, reveal, onOpen, onAction }: Props) {
  const me = context.viewer?.user ?? "";
  const frameRef = useRef<HTMLDivElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const hoverRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const cardRefs = useRef(new Map<string, HTMLButtonElement>());
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [view, setView] = useState<View>({ x: PAD, y: PAD, k: 1 });
  const [glide, setGlide] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [highlight, setHighlight] = useState<string | null>(null);
  const [cardFor, setCardFor] = useState<string | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [department, setDepartment] = useState<string | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const pending = useRef<{ fit?: boolean; focus?: string[]; frame?: string[]; center?: string; anchor?: { id: string; sx: number; sy: number } }>({});
  const seeded = useRef("");
  const drag = useRef<{ id: number; sx: number; sy: number; x: number; y: number; moved: boolean } | null>(null);
  const swallowClick = useRef(false);
  const timers = useRef<{ open?: number; close?: number }>({});

  const roots = useMemo(() => (teamRoot && org.byId.has(teamRoot) ? [teamRoot] : org.roots), [org, teamRoot]);
  const layout = useMemo(() => layoutOrg(org, roots, expanded), [org, roots, expanded]);

  useEffect(() => {
    const key = `${me}|${org.byId.size > 0}`;
    if (!org.byId.size || seeded.current === key) return;
    seeded.current = key;
    const open = new Set(org.roots);
    if (org.byId.has(me)) {
      chainOf(org, me).forEach((id) => open.add(id));
      open.add(me);
    }
    setExpanded(open);
    pending.current.fit = true;
    pending.current.focus = org.byId.has(me) ? [me] : [];
  }, [org, me]);

  useEffect(() => {
    const element = viewportRef.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setSize({ w: element.clientWidth, h: element.clientHeight }));
    observer.observe(element);
    setSize({ w: element.clientWidth, h: element.clientHeight });
    return () => observer.disconnect();
  }, []);

  const fitTo = useCallback(
    (width: number, height: number) => {
      const element = viewportRef.current;
      if (!element) return null;
      const w = element.clientWidth;
      const h = element.clientHeight;
      const k = clampK(Math.min(1, (w - PAD * 2) / width, (h - PAD * 2) / height));
      return { k, x: Math.max(PAD, (w - width * k) / 2), y: Math.max(PAD / 2, (h - height * k) / 2) };
    },
    [],
  );

  const centreOn = useCallback((node: Placed, k: number) => {
    const element = viewportRef.current;
    if (!element) return null;
    return { k, x: element.clientWidth / 2 - (node.x + CARD_W / 2) * k, y: element.clientHeight / 2 - (node.y + CARD_H / 2) * k };
  }, []);

  useLayoutEffect(() => {
    if (teamRoot) setExpanded((current) => (current.has(teamRoot) ? current : new Set([...current, teamRoot])));
    pending.current.fit = true;
    setGlide(true);
  }, [teamRoot]);

  useLayoutEffect(() => {
    const want = pending.current;
    if (want.anchor) {
      const node = layout.byId.get(want.anchor.id);
      const { sx, sy } = want.anchor;
      if (node) setView((current) => ({ ...current, x: sx - node.x * current.k, y: sy - node.y * current.k }));
      want.anchor = undefined;
    }
    if (want.fit && layout.nodes.length && viewportRef.current) {
      const element = viewportRef.current;
      const focus = [roots[0], ...(want.focus ?? [])]
        .map((id) => layout.byId.get(id))
        .filter((node): node is Placed => !!node)
        .map((node) => ({ left: node.x, top: node.y, right: node.x + CARD_W, bottom: node.y + CARD_H }));
      const port = fullscreen ? { w: element.clientWidth, h: element.clientHeight } : visiblePort({ w: element.clientWidth, h: element.clientHeight, top: element.getBoundingClientRect().top }, window.innerHeight);
      setView(frameView(layout, port, { pad: PAD, floor: READABLE, ceil: 1 }, focus));
      want.fit = false;
      want.focus = undefined;
    }
    if (want.frame && viewportRef.current) {
      const nodes = want.frame.map((id) => layout.byId.get(id)).filter((node): node is Placed => !!node);
      if (nodes.length) {
        const left = Math.min(...nodes.map((node) => node.x));
        const top = Math.min(...nodes.map((node) => node.y));
        const width = Math.max(...nodes.map((node) => node.x)) + CARD_W - left;
        const height = Math.max(...nodes.map((node) => node.y)) + CARD_H - top;
        const w = viewportRef.current.clientWidth;
        const h = viewportRef.current.clientHeight;
        const k = clampK(Math.min(1, (w - PAD * 2) / width, (h - PAD * 2) / height));
        setView({ k, x: w / 2 - (left + width / 2) * k, y: h / 2 - (top + height / 2) * k });
      }
      want.frame = undefined;
      want.fit = false;
    }
    if (want.center) {
      const node = layout.byId.get(want.center);
      if (node) {
        setView((current) => centreOn(node, Math.max(current.k, 0.85)) ?? current);
        want.center = undefined;
      }
    }
  }, [layout, roots, centreOn]);

  const showPerson = useCallback(
    (id: string) => {
      if (!org.byId.has(id)) return;
      if (teamRoot && teamRoot !== id && !chainOf(org, id).includes(teamRoot)) onTeamRoot(null);
      setExpanded((current) => new Set([...current, ...chainOf(org, id)]));
      setHighlight(id);
      setFocusId(id);
      setGlide(true);
      pending.current.center = id;
    },
    [org, teamRoot, onTeamRoot],
  );

  useEffect(() => {
    if (reveal) showPerson(reveal.id);
  }, [reveal, showPerson]);

  const toggle = (id: string, open?: boolean) => {
    const node = layout.byId.get(id);
    if (node) pending.current.anchor = { id, sx: view.x + node.x * view.k, sy: view.y + node.y * view.k };
    setGlide(false);
    setExpanded((current) => {
      const next = new Set(current);
      if (open ?? !next.has(id)) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const zoomBy = (factor: number) => {
    setGlide(true);
    setView((current) => {
      const k = clampK(current.k * factor);
      const px = size.w / 2;
      const py = size.h / 2;
      return { k, x: px - ((px - current.x) * k) / current.k, y: py - ((py - current.y) * k) / current.k };
    });
  };

  const fit = () => {
    const next = fitTo(layout.width, layout.height);
    if (next) {
      setGlide(true);
      setView(next);
    }
  };

  useEffect(() => {
    const element = viewportRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setGlide(false);
      setCardFor(null);
      const scale = event.deltaMode === 1 ? 16 : 1;
      if (event.ctrlKey || event.metaKey) {
        const rect = element.getBoundingClientRect();
        const px = event.clientX - rect.left;
        const py = event.clientY - rect.top;
        setView((current) => {
          const k = clampK(current.k * Math.exp(-event.deltaY * scale * 0.0025));
          return { k, x: px - ((px - current.x) * k) / current.k, y: py - ((py - current.y) * k) / current.k };
        });
      } else {
        setView((current) => ({ ...current, x: current.x - event.deltaX * scale, y: current.y - event.deltaY * scale }));
      }
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, []);

  useEffect(() => {
    const onChange = () => {
      setFullscreen(document.fullscreenElement === frameRef.current);
      pending.current.fit = true;
      setExpanded((current) => new Set(current));
    };
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (event.key !== "/" || event.metaKey || event.ctrlKey || target?.closest("input, textarea, [contenteditable=true], [role=dialog]")) return;
      event.preventDefault();
      searchRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => () => {
    window.clearTimeout(timers.current.open);
    window.clearTimeout(timers.current.close);
  }, []);

  const leaveFullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
  };

  const hoverIn = (id: string) => {
    if (drag.current?.moved) return;
    window.clearTimeout(timers.current.close);
    window.clearTimeout(timers.current.open);
    if (cardFor) setCardFor(id);
    else timers.current.open = window.setTimeout(() => setCardFor(id), 320);
  };
  const hoverOut = () => {
    window.clearTimeout(timers.current.open);
    window.clearTimeout(timers.current.close);
    timers.current.close = window.setTimeout(() => {
      if (!hoverRef.current?.contains(document.activeElement)) setCardFor(null);
    }, 180);
  };
  const keepCard = () => window.clearTimeout(timers.current.close);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || (event.target as HTMLElement).closest("[data-no-pan]")) return;
    drag.current = { id: event.pointerId, sx: event.clientX, sy: event.clientY, x: view.x, y: view.y, moved: false };
  };
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    const dx = event.clientX - current.sx;
    const dy = event.clientY - current.sy;
    if (!current.moved) {
      if (Math.hypot(dx, dy) < 4) return;
      current.moved = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(true);
      setGlide(false);
      setCardFor(null);
    }
    setView((view) => ({ ...view, x: current.x + dx, y: current.y + dy }));
  };
  const onPointerUp = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current;
    drag.current = null;
    if (!current) return;
    if (current.moved) {
      swallowClick.current = true;
      setDragging(false);
      if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    } else if (!(event.target as HTMLElement).closest("[data-node], [data-no-pan]")) {
      setHighlight(null);
    }
  };

  const ensureVisible = (id: string) => {
    const node = layout.byId.get(id);
    if (!node) return;
    const left = view.x + node.x * view.k;
    const top = view.y + node.y * view.k;
    const right = left + CARD_W * view.k;
    const bottom = top + CARD_H * view.k;
    const margin = 24;
    let dx = 0;
    let dy = 0;
    if (left < margin) dx = margin - left;
    else if (right > size.w - margin) dx = size.w - margin - right;
    if (top < margin) dy = margin - top;
    else if (bottom > size.h - margin) dy = size.h - margin - bottom;
    if (dx || dy) {
      setGlide(true);
      setView((current) => ({ ...current, x: current.x + dx, y: current.y + dy }));
    }
  };

  const moveFocus = (id: string | undefined) => {
    if (!id) return;
    setFocusId(id);
    cardRefs.current.get(id)?.focus({ preventScroll: true });
    ensureVisible(id);
    setCardFor(id);
  };

  const onTreeKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const id = focusId && layout.byId.has(focusId) ? focusId : layout.order[0];
    if (!id) return;
    const index = layout.order.indexOf(id);
    const kids = org.children.get(id) ?? [];
    const open = expanded.has(id);
    const handled = () => {
      event.preventDefault();
      event.stopPropagation();
    };
    switch (event.key) {
      case "ArrowDown":
        handled();
        moveFocus(layout.order[index + 1]);
        break;
      case "ArrowUp":
        handled();
        moveFocus(layout.order[index - 1]);
        break;
      case "ArrowRight":
        handled();
        if (kids.length && !open) toggle(id, true);
        else if (kids.length) moveFocus(kids.find((kid) => layout.byId.has(kid)));
        break;
      case "ArrowLeft": {
        handled();
        const boss = org.parent.get(id);
        if (kids.length && open) toggle(id, false);
        else if (boss && layout.byId.has(boss)) moveFocus(boss);
        break;
      }
      case "Home":
        handled();
        moveFocus(layout.order[0]);
        break;
      case "End":
        handled();
        moveFocus(layout.order[layout.order.length - 1]);
        break;
      case " ":
        handled();
        if (kids.length) toggle(id);
        break;
      case "Enter":
        handled();
        leaveFullscreen();
        onOpen(id);
        break;
      case "Escape":
        setCardFor(null);
        setHighlight(null);
        break;
    }
  };

  const target = highlight ?? cardFor;
  const chain = useMemo(() => (target && layout.byId.has(target) ? new Set([target, ...chainOf(org, target)]) : new Set<string>()), [target, org, layout]);
  const departments = useMemo(() => {
    const counts = new Map<string, number>();
    org.byId.forEach((person) => counts.set(person.department, (counts.get(person.department) ?? 0) + 1));
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [org]);

  const pickDepartment = (name: string | null) => {
    setDepartment(name);
    if (!name) return;
    const open = new Set(expanded);
    org.byId.forEach((person) => {
      if (person.department === name) chainOf(org, person.user_id).forEach((id) => open.add(id));
    });
    if (teamRoot) onTeamRoot(null);
    setExpanded(open);
    setGlide(true);
    pending.current.frame = [...org.byId.values()].filter((person) => person.department === name).map((person) => person.user_id);
  };

  const myTeamRoot = org.children.has(me) ? me : (org.parent.get(me) ?? me);
  const hovered = cardFor ? org.byId.get(cardFor) : undefined;
  const hoveredAt = cardFor ? layout.byId.get(cardFor) : undefined;
  const allOpen = withReports(org).every((id) => expanded.has(id));

  const hoverStyle = (() => {
    if (!hoveredAt) return {};
    const left = view.x + hoveredAt.x * view.k;
    const top = view.y + hoveredAt.y * view.k;
    const right = left + CARD_W * view.k + 14;
    const x = right + HOVER_CARD_W < size.w - 8 ? right : Math.max(8, left - HOVER_CARD_W - 14);
    const y = Math.min(Math.max(8, top + (CARD_H * view.k) / 2 - 150), Math.max(8, size.h - 360));
    return { left: x, top: y, maxHeight: size.h - 16, overflowY: "auto" as const };
  })();

  return (
    <div
      ref={frameRef}
      className={cn("bg-card/60 flex flex-col overflow-hidden rounded-2xl border", fullscreen && "bg-background rounded-none border-0")}
    >
      <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2.5">
        <Filter
          value={teamRoot ? "team" : "company"}
          onChange={(value) => onTeamRoot(value === "team" ? myTeamRoot : null)}
          options={[
            ["company", "Whole company"],
            ["team", "My team"],
          ]}
        />
        {teamRoot && <Breadcrumb org={org} id={teamRoot} onPick={onTeamRoot} />}
        <div className="ms-auto flex flex-wrap items-center gap-1.5">
          <SearchBox org={org} inputRef={searchRef} onPick={showPerson} />
          <ToolButton onClick={() => {
            setGlide(true);
            pending.current.fit = true;
            setExpanded(allOpen ? new Set(org.roots) : new Set(withReports(org)));
          }} label={allOpen ? "Collapse all" : "Expand all"}>
            {allOpen ? <ChevronsDownUpIcon /> : <ChevronsUpDownIcon />}
            <span className="hidden sm:inline">{allOpen ? "Collapse all" : "Expand all"}</span>
          </ToolButton>
          {org.byId.has(me) && (
            <ToolButton onClick={() => showPerson(me)} label="Find me on the chart">
              <LocateFixedIcon />
              <span className="hidden sm:inline">Me</span>
            </ToolButton>
          )}
        </div>
      </div>

      <div
        ref={viewportRef}
        className={cn(
          "bg-background/70 relative touch-none overflow-hidden select-none",
          fullscreen ? "min-h-0 flex-1" : "h-[clamp(440px,64vh,720px)]",
          dragging ? "cursor-grabbing" : "cursor-grab",
        )}
        style={{
          backgroundImage: "radial-gradient(circle at 1px 1px, color-mix(in oklab, var(--foreground) 9%, transparent) 1px, transparent 0)",
          backgroundSize: `${22 * view.k}px ${22 * view.k}px`,
          backgroundPosition: `${view.x}px ${view.y}px`,
        }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onClickCapture={(event) => {
          if (swallowClick.current) {
            swallowClick.current = false;
            event.stopPropagation();
            event.preventDefault();
          }
        }}
      >
        <div
          role="tree"
          aria-label="Org chart"
          onKeyDown={onTreeKey}
          className={cn("absolute top-0 left-0 origin-top-left", glide && "transition-transform duration-300 ease-[cubic-bezier(0.23,1,0.32,1)] motion-reduce:transition-none")}
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`, width: layout.width, height: layout.height }}
        >
          <svg className="pointer-events-none absolute top-0 left-0 overflow-visible" width={layout.width} height={layout.height} aria-hidden>
            {layout.edges.map((edge) => {
              const from = layout.byId.get(edge.from)!;
              const to = layout.byId.get(edge.to)!;
              const lit = chain.has(edge.from) && chain.has(edge.to);
              return (
                <path
                  key={`${edge.from}-${edge.to}`}
                  d={elbow(from, to)}
                  fill="none"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  style={{
                    stroke: lit ? "var(--primary)" : "color-mix(in oklab, var(--foreground) 20%, transparent)",
                    strokeWidth: lit ? 2 : 1.25,
                    opacity: department && !lit ? 0.45 : 1,
                  }}
                />
              );
            })}
          </svg>
          {layout.nodes.map((node) => {
            const person = org.byId.get(node.id)!;
            const kids = org.children.get(node.id) ?? [];
            const siblings = org.parent.get(node.id) ? org.children.get(org.parent.get(node.id)!) ?? [] : roots;
            return (
              <OrgCard
                key={node.id}
                node={node}
                person={person}
                reports={kids.length}
                team={org.teamSize.get(node.id) ?? 0}
                open={expanded.has(node.id)}
                self={node.id === me}
                found={highlight === node.id}
                inChain={chain.has(node.id)}
                dimmed={!!department && person.department !== department}
                tabbable={(focusId && layout.byId.has(focusId) ? focusId : layout.order[0]) === node.id}
                level={node.depth + 1}
                position={siblings.indexOf(node.id) + 1}
                setSize={siblings.length}
                cardRef={(element) => {
                  if (element) cardRefs.current.set(node.id, element);
                  else cardRefs.current.delete(node.id);
                }}
                onOpen={() => {
                  setFocusId(node.id);
                  leaveFullscreen();
                  onOpen(node.id);
                }}
                onToggle={() => toggle(node.id)}
                onHover={() => hoverIn(node.id)}
                onLeave={hoverOut}
                onFocus={() => {
                  setFocusId(node.id);
                  window.clearTimeout(timers.current.close);
                  setCardFor(node.id);
                }}
                onBlur={(next) => {
                  if (!hoverRef.current?.contains(next) && !next?.closest("[data-node]")) setCardFor(null);
                }}
              />
            );
          })}
        </div>

        {hovered && !dragging && (
          <PersonHoverCard
            key={hovered.user_id}
            ref={hoverRef}
            person={hovered}
            context={context}
            actions={actions}
            style={hoverStyle}
            onAction={(action, person) => {
              setCardFor(null);
              leaveFullscreen();
              onAction(action, person);
            }}
            onPointerEnter={keepCard}
            onPointerLeave={hoverOut}
            onBlur={(event) => {
              const next = event.relatedTarget as HTMLElement | null;
              if (!event.currentTarget.contains(next) && !next?.closest("[data-node]")) setCardFor(null);
            }}
            onEscape={() => {
              const id = cardFor;
              setCardFor(null);
              if (id) cardRefs.current.get(id)?.focus({ preventScroll: true });
            }}
          />
        )}

        {org.byId.size > 0 && layout.nodes.length === 0 && (
          <div className="text-muted-foreground absolute inset-0 flex items-center justify-center text-sm">Nobody to show here.</div>
        )}

        <div data-no-pan className="bg-popover/95 shadow-raised absolute right-3 bottom-3 flex items-center gap-0.5 rounded-full border p-1 backdrop-blur">
          <ZoomButton label="Zoom out" onClick={() => zoomBy(1 / 1.2)} disabled={view.k <= MIN_K + 0.001}>
            <ZoomOutIcon />
          </ZoomButton>
          <button
            type="button"
            onClick={() => {
              setGlide(true);
              setView((current) => {
                const px = size.w / 2;
                const py = size.h / 2;
                return { k: 1, x: px - (px - current.x) / current.k, y: py - (py - current.y) / current.k };
              });
            }}
            className="text-muted-foreground hover:text-foreground hover:bg-accent h-8 w-12 rounded-full text-xs font-medium tabular-nums transition-colors"
            aria-label="Reset zoom to 100%"
          >
            {Math.round(view.k * 100)}%
          </button>
          <ZoomButton label="Zoom in" onClick={() => zoomBy(1.2)} disabled={view.k >= MAX_K - 0.001}>
            <ZoomInIcon />
          </ZoomButton>
          <span className="bg-border mx-0.5 h-5 w-px" aria-hidden />
          <ZoomButton label="Fit to screen" onClick={fit}>
            <ScanIcon />
          </ZoomButton>
          <ZoomButton
            label={fullscreen ? "Leave full screen" : "Full screen"}
            onClick={() => (document.fullscreenElement ? void document.exitFullscreen() : void frameRef.current?.requestFullscreen?.())}
          >
            {fullscreen ? <MinimizeIcon /> : <MaximizeIcon />}
          </ZoomButton>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Colour by department">
          {departments.map(([name, count]) => (
            <button
              key={name}
              type="button"
              aria-pressed={department === name}
              onClick={() => pickDepartment(department === name ? null : name)}
              className={cn(
                "rounded-full transition-[opacity,box-shadow]",
                department && department !== name && "opacity-50 hover:opacity-100",
                department === name && "ring-primary/40 ring-2",
              )}
            >
              <DepartmentChip department={name} className="h-6 cursor-pointer px-2.5">
                {count}
              </DepartmentChip>
            </button>
          ))}
          {department && (
            <button type="button" onClick={() => pickDepartment(null)} className="text-muted-foreground hover:text-foreground inline-flex h-6 items-center gap-1 px-1 text-xs">
              <XIcon className="size-3" /> Clear
            </button>
          )}
        </div>
        <p className="text-faint ms-auto hidden text-[11px] lg:block">Drag or scroll to move · ⌘ or Ctrl + scroll to zoom · / to search · arrow keys to walk the tree</p>
      </div>
    </div>
  );
}

type CardProps = {
  node: Placed;
  person: Person;
  reports: number;
  team: number;
  open: boolean;
  self: boolean;
  found: boolean;
  inChain: boolean;
  dimmed: boolean;
  tabbable: boolean;
  level: number;
  position: number;
  setSize: number;
  cardRef: (element: HTMLButtonElement | null) => void;
  onOpen: () => void;
  onToggle: () => void;
  onHover: () => void;
  onLeave: () => void;
  onFocus: () => void;
  onBlur: (next: HTMLElement | null) => void;
};

function OrgCard({ node, person, reports, team, open, self, found, inChain, dimmed, tabbable, level, position, setSize, cardRef, onOpen, onToggle, onHover, onLeave, onFocus, onBlur }: CardProps) {
  const groups = badgeGroups(person.groups);
  return (
    <div
      data-node
      className={cn(DEPT_VAR, "group/node animate-in fade-in-0 absolute top-0 left-0 duration-200 motion-reduce:animate-none", dimmed && "opacity-35")}
      style={{ ...departmentStyle(person.department), transform: `translate(${node.x}px, ${node.y}px)`, width: CARD_W, height: CARD_H }}
      onPointerEnter={onHover}
      onPointerLeave={onLeave}
    >
      {reports > 0 && !open && (
        <span className="bg-card absolute inset-0 translate-x-[5px] translate-y-[5px] rounded-xl border opacity-80" aria-hidden />
      )}
      <button
        ref={cardRef}
        type="button"
        role="treeitem"
        aria-level={level}
        aria-posinset={position}
        aria-setsize={setSize}
        aria-expanded={reports ? open : undefined}
        aria-selected={found}
        aria-label={`${person.display_name}, ${person.title}, ${person.department}${reports ? `, ${reports} direct reports` : ""}${self ? ", you" : ""}`}
        tabIndex={tabbable ? 0 : -1}
        onClick={onOpen}
        onFocus={onFocus}
        onBlur={(event) => onBlur(event.relatedTarget as HTMLElement | null)}
        className={cn(
          "bg-card relative flex size-full items-center gap-3 overflow-hidden rounded-xl border ps-4 pe-5 text-start outline-none",
          "transition-[box-shadow,border-color,background-color] duration-150",
          "hover:shadow-raised hover:border-primary/30 focus-visible:ring-ring/60 focus-visible:ring-offset-background focus-visible:ring-2 focus-visible:ring-offset-2",
          self && "bg-[color-mix(in_oklab,var(--primary)_5%,var(--card))]",
          inChain && "border-primary/45",
          found && "ring-primary ring-offset-background shadow-raised ring-2 ring-offset-2",
        )}
      >
        <span className="absolute top-3 bottom-3 left-0 w-[3px] rounded-r-full bg-(--dept)" aria-hidden />
        <Avatar name={person.display_name} department={person.department} />
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex items-center gap-1.5">
            <span className="truncate text-sm leading-5 font-semibold">{person.display_name}</span>
            {self && <span className="bg-primary text-primary-foreground shrink-0 rounded-full px-1.5 text-[10px] leading-4 font-semibold">You</span>}
          </span>
          <span className="text-muted-foreground truncate text-xs leading-4" title={person.title || undefined}>{person.title || "No title"}</span>
          <span className="mt-1 flex min-w-0 items-center gap-1">
            <DepartmentChip department={person.department} className="min-w-0 shrink" />
            {groups.slice(0, 3).map((group) => (
              <GroupBadge key={group} group={group} compact />
            ))}
          </span>
        </span>
      </button>
      {reports > 0 && (
        <button
          type="button"
          data-no-pan
          tabIndex={-1}
          onClick={onToggle}
          aria-label={`${open ? "Hide" : "Show"} ${person.display_name}'s ${reports} direct reports`}
          title={`${reports} direct · ${team} in total`}
          className={cn(
            "absolute top-1/2 -right-3.5 z-10 flex h-6 min-w-7 -translate-y-1/2 items-center justify-center gap-0.5 rounded-full border px-1.5 text-[11px] font-semibold tabular-nums shadow-[0_1px_2px_rgb(30_34_56/0.08)] transition-colors",
            open ? "bg-card text-muted-foreground hover:text-foreground hover:bg-accent" : "bg-accent text-primary border-primary/30 hover:bg-primary hover:text-primary-foreground",
          )}
        >
          {open ? reports : `+${reports}`}
          <ChevronRightIcon className={cn("size-3 transition-transform duration-200", open && "rotate-180")} aria-hidden />
        </button>
      )}
    </div>
  );
}

function SearchBox({ org, inputRef, onPick }: { org: Org; inputRef: RefObject<HTMLInputElement | null>; onPick: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const list = useId();
  const results = useMemo(() => (query.trim() ? [...org.byId.values()].filter((person) => matches(person, query)).slice(0, 8) : []), [org, query]);
  const pick = (person: Person | undefined) => {
    if (!person) return;
    onPick(person.user_id);
    setQuery("");
    setOpen(false);
    inputRef.current?.blur();
  };
  return (
    <div className="relative" data-no-pan>
      <SearchIcon className="text-faint pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" aria-hidden />
      <input
        ref={inputRef}
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 120)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setActive((index) => Math.min(index + 1, results.length - 1));
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setActive((index) => Math.max(index - 1, 0));
          } else if (event.key === "Enter") {
            event.preventDefault();
            pick(results[active]);
          } else if (event.key === "Escape") {
            setQuery("");
            setOpen(false);
          }
        }}
        role="combobox"
        aria-expanded={open && results.length > 0}
        aria-controls={list}
        aria-activedescendant={open && results[active] ? `${list}-${results[active].user_id}` : undefined}
        aria-autocomplete="list"
        aria-label="Find a person"
        placeholder="Find a person"
        className="border-input focus-visible:border-ring focus-visible:ring-ring/40 placeholder:text-muted-foreground dark:bg-input/30 h-8 w-48 rounded-full border bg-transparent ps-9 pe-8 text-sm outline-none focus-visible:ring-3 sm:w-60"
      />
      <kbd className="text-faint pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 font-sans text-[11px]">/</kbd>
      {open && results.length > 0 && (
        <ul id={list} role="listbox" className="bg-popover shadow-sheet absolute top-full right-0 z-40 mt-1.5 w-72 overflow-hidden rounded-xl border p-1">
          {results.map((person, index) => (
            <li
              key={person.user_id}
              id={`${list}-${person.user_id}`}
              role="option"
              aria-selected={index === active}
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => pick(person)}
              onPointerEnter={() => setActive(index)}
              className={cn("flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5", index === active && "bg-accent")}
            >
              <Avatar name={person.display_name} department={person.department} size="sm" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">{person.display_name}</span>
                <span className="text-muted-foreground block truncate text-xs" title={`${person.title} · ${person.department}`}>
                  {person.title} · {person.department}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {open && query.trim() && !results.length && (
        <div className="bg-popover shadow-sheet text-muted-foreground absolute top-full right-0 z-40 mt-1.5 w-72 rounded-xl border px-3 py-2.5 text-sm">Nobody matches "{query.trim()}".</div>
      )}
    </div>
  );
}

function Breadcrumb({ org, id, onPick }: { org: Org; id: string; onPick: (id: string | null) => void }) {
  const above = chainOf(org, id).reverse();
  const person = org.byId.get(id);
  return (
    <nav aria-label="Team" className="text-muted-foreground flex min-w-0 flex-wrap items-center gap-1 text-xs">
      {above.map((boss) => (
        <span key={boss} className="flex items-center gap-1">
          <button type="button" className="hover:text-foreground rounded px-1 hover:underline" onClick={() => onPick(boss)}>
            {org.byId.get(boss)?.display_name}
          </button>
          <ChevronRightIcon className="text-faint size-3" aria-hidden />
        </span>
      ))}
      <span className="text-foreground px-1 font-medium">{person?.display_name}'s team</span>
    </nav>
  );
}

function ToolButton({ onClick, label, children }: { onClick: () => void; label: string; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="text-muted-foreground hover:text-foreground hover:bg-accent focus-visible:ring-ring/50 inline-flex h-8 items-center gap-1.5 rounded-full px-2.5 text-xs font-medium outline-none transition-colors focus-visible:ring-2 [&_svg]:size-4"
    >
      {children}
    </button>
  );
}

function ZoomButton({ onClick, label, disabled, children }: { onClick: () => void; label: string; disabled?: boolean; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="text-muted-foreground hover:text-foreground hover:bg-accent focus-visible:ring-ring/50 flex size-8 items-center justify-center rounded-full outline-none transition-colors focus-visible:ring-2 disabled:opacity-40 [&_svg]:size-4"
    >
      {children}
    </button>
  );
}
