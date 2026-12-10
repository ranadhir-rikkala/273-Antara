import { AssistantRuntimeProvider } from "@assistant-ui/react";
import {
  ActivityIcon, BellRingIcon, BoxesIcon, ChevronRightIcon, ChevronsUpDownIcon, ClipboardListIcon, FileTextIcon, HeadsetIcon, InboxIcon, KeyRoundIcon, LogOutIcon,
  MessageSquarePlusIcon, MoonIcon, NetworkIcon, PanelLeftIcon, PlugZapIcon, SirenIcon, SunIcon, UsersIcon, WorkflowIcon, WrenchIcon, XIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ComponentType, type ReactNode } from "react";
import { ThreadListItems, ThreadListRoot } from "@/components/assistant-ui/elements/thread-list.aui";
import { NotificationBell } from "@/components/notification-bell";
import { PersonInitial } from "@/components/person";
import { PreviewProvider } from "@/components/preview";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarGroupLabel, SidebarHeader, SidebarMenu,
  SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, SidebarProvider, useSidebar,
} from "@/components/ui/sidebar";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ChatContext } from "@/chat/assistant-message";
import { useAntaraChat } from "@/chat/use-antara-chat";
import { AskContext } from "@/chat/welcome";
import { api, passwordLogin, signOut } from "@/lib/api";
import { DEMO_PEOPLE, roleOf } from "@/lib/antara";
import { AUDIT_READERS } from "@/lib/audit";
import { requestCounts } from "@/lib/requests";
import { SessionProvider, usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { AlertsPage } from "@/pages/alerts";
import { ApprovalsPage, useApprovals } from "@/pages/approvals";
import { ArchitecturePage } from "@/pages/architecture";
import { AuditIcon, AuditPage } from "@/pages/audit";
import { CatalogPage } from "@/pages/catalog";
import { GkeArchitecturePage } from "@/pages/gke-architecture";
import { GovernanceIcon, GovernancePage } from "@/pages/governance";
import { HomeIcon, HomePage } from "@/pages/home";
import { InsightsIcon, InsightsPage } from "@/pages/insights";
import { IntegrationsPage } from "@/pages/integrations";
import { NotificationSettingsPage } from "@/pages/notification-settings";
import { AssistantPage } from "@/pages/assistant";
import { DeskPage, useDeskQueue } from "@/pages/desk";
import { DocumentsPage, useDocuments } from "@/pages/documents";
import { OperationsPage } from "@/pages/operations";
import { PeoplePage } from "@/pages/people";
import { RequestsPage, RequestsProvider, useRequests } from "@/pages/requests";

type PageKey = "home" | "assistant" | "requests" | "desk" | "documents" | "approvals" | "operations" | "architecture" | "people" | "catalog" | "insights" | "integrations" | "notifications" | "alerts" | "governance" | "audit";
const PAGES: Record<PageKey, ComponentType> = {
  home: HomePage, assistant: AssistantPage, requests: RequestsPage, desk: DeskPage, documents: DocumentsPage, approvals: ApprovalsPage, operations: OperationsPage, architecture: ArchitectureForDeployment, people: PeoplePage, catalog: CatalogPage,
  insights: InsightsPage, integrations: IntegrationsPage, notifications: NotificationSettingsPage, alerts: AlertsPage, governance: GovernancePage, audit: AuditPage,
};

/** Each deployment draws its own architecture: GKE when serving from GKE, the two VMs otherwise. */
function ArchitectureForDeployment() {
  const { config } = useSession();
  return config?.deployment === "GKE" ? <GkeArchitecturePage /> : <ArchitecturePage />;
}

function useHashPage(allowed: (page: PageKey) => boolean): PageKey {
  const read = () => {
    const page = location.hash.replace(/^#/, "") as PageKey;
    return page in PAGES ? page : "assistant";
  };
  const [page, setPage] = useState<PageKey>(read);
  useEffect(() => {
    const onChange = () => setPage(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return allowed(page) ? page : "assistant";
}

export default function App() {
  return (
    <SessionProvider>
      <TooltipProvider>
        <ChatShell />
        <SignInDialog />
      </TooltipProvider>
    </SessionProvider>
  );
}

/** The chat runtime lives above the layout so the sidebar's chat list and the thread share it. */
function ChatShell() {
  const { identity } = useSession();
  const { runtime, byId, ask, error, clearError, newChat } = useAntaraChat(identity);
  const { data: docs } = usePolled(() => api<{ document_id: string; title: string }[]>("/documents"));
  const docTitles = useMemo(() => new Map((docs || []).map((doc) => [doc.document_id, doc.title])), [docs]);
  const chat = useMemo(() => ({ byId, docTitles }), [byId, docTitles]);
  const askHere = useCallback(
    (question: string) => {
      if (location.hash && location.hash !== "#assistant") location.hash = "assistant";
      ask(question);
    },
    [ask],
  );
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ChatContext.Provider value={chat}>
        <AskContext.Provider value={askHere}>
          <PreviewProvider>
            <Shell newChat={newChat} chatError={error} clearChatError={clearError} />
          </PreviewProvider>
        </AskContext.Provider>
      </ChatContext.Provider>
    </AssistantRuntimeProvider>
  );
}

function Shell({ newChat, chatError, clearChatError }: { newChat: () => void; chatError: string | null; clearChatError: () => void }) {
  const { identity, has } = useSession();
  const allowed = (page: PageKey) =>
    page === "desk" ? has("service-desk") : page === "approvals" ? has("managers", "security-leads") : page === "operations" ? has("operators") : page === "insights" ? has("managers", "operators", "security-leads", "service-desk", "executives", "auditors") : page === "integrations" ? has("operators", "security-leads") : page === "governance" ? has("managers", "security-leads", "auditors") : page === "audit" ? has(...AUDIT_READERS) : page === "architecture" ? !has("contractors") : true;
  const page = useHashPage(allowed);
  const Current = PAGES[page];
  const startChat = useCallback(() => {
    newChat();
    location.hash = "assistant";
  }, [newChat]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        startChat();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [startChat]);

  return (
    <SidebarProvider className="bg-shell">
      <RequestsProvider>
        <AppSidebar page={page} startChat={startChat} />
        <main className="flex h-svh min-w-0 flex-1 flex-col p-2 ps-0 max-md:ps-2">
          <div className="bg-background shadow-sheet relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl">
            <TopBar />
            <div className={cn("min-h-0 flex-1", page === "assistant" ? "overflow-hidden" : "overflow-y-auto")}>
              {identity ? <Current key={identity.user} /> : null}
            </div>
            {chatError && page === "assistant" && (
              <div role="alert" className="bg-popover border-destructive/40 text-destructive absolute bottom-28 left-1/2 flex -translate-x-1/2 items-center gap-3 rounded-xl border px-4 py-2.5 text-sm shadow-lg">
                {chatError}
                <button type="button" className="text-muted-foreground hover:text-foreground" onClick={clearChatError}>Dismiss</button>
              </div>
            )}
          </div>
        </main>
      </RequestsProvider>
    </SidebarProvider>
  );
}

function TopBar() {
  const { toggleSidebar, open, isMobile } = useSidebar();
  if (isMobile) {
    return (
      <header className="border-border/70 flex h-12 shrink-0 items-center gap-2 border-b px-2">
        <Button variant="ghost" size="icon" className="text-muted-foreground size-8" onClick={toggleSidebar} aria-label="Show sidebar">
          <PanelLeftIcon />
        </Button>
        <a href="#assistant" aria-label="Antara home" className="flex items-center gap-2 rounded-lg pe-2">
          <BoundaryMark className="size-6 rounded-[8px]" />
          <span className="font-wordmark text-[12px] font-[700] tracking-[0.14em]">ANTARA</span>
        </a>
      </header>
    );
  }
  if (open) return null;
  return (
    <Button variant="ghost" size="icon" className="text-muted-foreground absolute top-3 left-3 z-20 size-8" onClick={toggleSidebar} aria-label="Show sidebar">
      <PanelLeftIcon />
    </Button>
  );
}

function AppSidebar({ page, startChat }: { page: PageKey; startChat: () => void }) {
  const { has } = useSession();
  const { toggleSidebar, setOpenMobile } = useSidebar();
  const closeOnPhone = () => setOpenMobile(false);
  const { data: requests } = useRequests();
  const { data: queue } = useDeskQueue("open");
  const { data: docs } = useDocuments();
  const { data: approvals } = useApprovals();
  const counts: Partial<Record<PageKey, [number, boolean]>> = {
    requests: [requestCounts(requests).open, false],
    desk: [(queue || []).filter((ticket) => ticket.status === "OPEN").length, true],
    documents: [(docs || []).length, false],
    approvals: [(approvals || []).length, true],
  };
  const sections: { label?: string; items: { key: PageKey; label: string; icon: ComponentType; show: boolean }[] }[] = [
    {
      items: [
        { key: "home", label: "Home", icon: HomeIcon, show: true },
        { key: "requests", label: "My requests", icon: ClipboardListIcon, show: true },
        { key: "catalog", label: "Access catalog", icon: KeyRoundIcon, show: true },
        { key: "documents", label: "Documents", icon: FileTextIcon, show: true },
      ],
    },
    {
      label: "Teams",
      items: [
        { key: "desk", label: "Service desk", icon: HeadsetIcon, show: has("service-desk") },
        { key: "approvals", label: "Approvals", icon: InboxIcon, show: has("managers", "security-leads") },
        { key: "operations", label: "Operations", icon: WrenchIcon, show: has("operators") },
        { key: "alerts", label: "Alerts", icon: SirenIcon, show: has("operators", "security-leads") },
        { key: "governance", label: "Governance", icon: GovernanceIcon, show: has("managers", "security-leads", "auditors") },
        { key: "audit", label: "Audit trail", icon: AuditIcon, show: has(...AUDIT_READERS) },
        { key: "insights", label: "Insights", icon: InsightsIcon, show: has("managers", "operators", "security-leads", "service-desk", "executives", "auditors") },
        { key: "integrations", label: "Integrations", icon: PlugZapIcon, show: has("operators", "security-leads") },
      ],
    },
    {
      label: "Company",
      items: [
        { key: "people", label: "People & roles", icon: UsersIcon, show: true },
        { key: "notifications", label: "Notification settings", icon: BellRingIcon, show: true },
        { key: "architecture", label: "Architecture", icon: NetworkIcon, show: !has("contractors") },
      ],
    },
  ];

  return (
    <Sidebar collapsible="offcanvas" className="border-none">
      <SidebarHeader className="gap-4 px-3 pt-3.5">
        <div className="flex items-center justify-between">
          <a href="#assistant" aria-label="Antara home" onClick={closeOnPhone} className="flex items-center gap-2.5 rounded-lg pe-2">
            <BoundaryMark />
            <span className="grid leading-none">
              <span className="font-wordmark text-[13px] font-[700] tracking-[0.14em]">ANTARA</span>
              <span className="text-faint mt-1 text-[11px] whitespace-nowrap">Private IT desk</span>
            </span>
          </a>
          <div className="flex items-center gap-0.5">
            <NotificationBell />
            <Button variant="ghost" size="icon" className="text-muted-foreground size-8" onClick={toggleSidebar} aria-label="Hide sidebar">
              <PanelLeftIcon />
            </Button>
          </div>
        </div>
        <button
          type="button"
          onClick={() => {
            closeOnPhone();
            startChat();
          }}
          className="bg-primary text-primary-foreground hover:bg-primary/90 flex h-10 items-center gap-2.5 rounded-xl px-3.5 text-sm font-medium shadow-[0_1px_2px_rgb(30_34_56/0.18)] transition-[background-color,scale] active:scale-[0.98]"
        >
          <MessageSquarePlusIcon className="size-4" />
          New chat
          <span className="ms-auto flex gap-1">
            <kbd className="bg-primary-foreground/15 text-primary-foreground/80 rounded px-1.5 font-sans text-[11px] leading-5">⌘</kbd>
            <kbd className="bg-primary-foreground/15 text-primary-foreground/80 rounded px-1.5 font-sans text-[11px] leading-5">K</kbd>
          </span>
        </button>
      </SidebarHeader>
      <SidebarContent className="side-nav gap-0 px-1 pt-1">
        {sections.map((section) => {
          const shown = section.items.filter((item) => item.show);
          if (!shown.length) return null;
          return (
            <SidebarGroup key={section.label ?? "you"} className="py-1.5">
              {section.label && <SidebarGroupLabel className="text-faint h-7 px-2.5 text-[11px] font-medium tracking-[0.08em] uppercase">{section.label}</SidebarGroupLabel>}
              <SidebarGroupContent>
                <SidebarMenu className="gap-0.5">
                  {shown.map((item) => {
                    const [count, alert] = counts[item.key] || [0, false];
                    return (
                      <SidebarMenuItem key={item.key}>
                        <SidebarMenuButton
                          asChild
                          isActive={page === item.key}
                          className="text-sidebar-foreground hover:bg-foreground/[0.045] hover:text-foreground data-active:bg-sidebar-accent data-active:text-sidebar-accent-foreground [&_svg]:text-faint data-active:[&_svg]:text-sidebar-accent-foreground h-9 rounded-lg px-2.5"
                        >
                          <a href={`#${item.key}`} data-page={item.key} id={item.key === "approvals" ? "nav-approvals" : undefined} onClick={closeOnPhone}>
                            <item.icon />
                            {item.label}
                          </a>
                        </SidebarMenuButton>
                        {count > 0 && (
                          <SidebarMenuBadge
                            className={cn(
                              "top-2! right-2 h-5 rounded-full px-1.5 text-[11px] font-medium",
                              alert ? "bg-waiting/15 text-waiting peer-hover/menu-button:text-waiting peer-data-active/menu-button:text-waiting" : "text-faint",
                            )}
                          >
                            {count}
                          </SidebarMenuBadge>
                        )}
                      </SidebarMenuItem>
                    );
                  })}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          );
        })}
        <SidebarGroup className="min-h-0 flex-1 py-1.5">
          <SidebarGroupLabel className="text-faint h-7 px-2.5 text-[11px] font-medium tracking-[0.08em] uppercase">Chats</SidebarGroupLabel>
          <SidebarGroupContent className="min-h-0 overflow-y-auto" onClickCapture={(event) => {
              if ((event.target as Element).closest('[data-slot="aui_thread-list-item-trigger"]')) closeOnPhone();
              if (page !== "assistant") location.hash = "assistant";
            }}>
            <ThreadListRoot>
              <ThreadListItems />
            </ThreadListRoot>
            <ChatsEmpty />
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter className="gap-2 px-3 pb-3">
        <MenuCard />
        <RefusedPerson />
        <Identity />
      </SidebarFooter>
    </Sidebar>
  );
}

/** Antara's mark: a sealed boundary with the work held inside it. */
function BoundaryMark({ className }: { className?: string }) {
  return (
    <span className={cn("bg-primary text-primary-foreground flex size-8 shrink-0 items-center justify-center rounded-[10px] shadow-[inset_0_0_0_1px_rgb(255_255_255/0.12)]", className)} aria-hidden>
      <svg width="18" height="18" viewBox="0 0 32 32"><rect x="3" y="3" width="26" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="3.4" /><circle cx="16" cy="16" r="5" fill="currentColor" /></svg>
    </span>
  );
}

function ChatsEmpty() {
  return <p className="text-faint px-2 py-1 text-xs only:block [:not(:only-child)]:hidden">Your chats appear here.</p>;
}

function MenuRow({ icon: Icon, children, href, onClick }: { icon: ComponentType<{ className?: string }>; children: ReactNode; href?: string; onClick?: () => void }) {
  const body = (
    <>
      <Icon className="text-faint size-4" />
      <span className="flex-1 text-start">{children}</span>
      <ChevronRightIcon className="text-faint size-3.5" />
    </>
  );
  const className = "hover:bg-foreground/[0.045] text-sidebar-foreground flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors";
  return href ? (
    <a href={href} target="_blank" rel="noopener" className={className}>{body}</a>
  ) : (
    <button type="button" onClick={onClick} className={className}>{body}</button>
  );
}

function MenuCard() {
  const { config, has } = useSession();
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    try {
      localStorage.setItem("antara.look", dark ? "night" : "day");
    } catch {
      /* private mode */
    }
  }, [dark]);
  return (
    <div className="bg-background/55 shadow-raised rounded-xl p-1">
      {has("operators") && config?.signoz_url && <MenuRow icon={ActivityIcon} href="/ops">Dashboards</MenuRow>}
      {has("operators") && config?.signoz_url && config.environment.includes("k3s") && <MenuRow icon={BoxesIcon} href="/ops/kubernetes">Kubernetes</MenuRow>}
      {has("operators") && config?.temporal_url && <MenuRow icon={WorkflowIcon} href={config.temporal_url}>Workflows</MenuRow>}
      <button
        type="button"
        onClick={() => setDark(!dark)}
        aria-label={dark ? "Use light theme" : "Use dark theme"}
        className="theme-toggle hover:bg-foreground/[0.045] text-sidebar-foreground flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors"
      >
        {dark ? <MoonIcon className="text-faint size-4" /> : <SunIcon className="text-faint size-4" />}
        <span className="flex-1 text-start">Theme</span>
        <span className="text-faint text-xs">{dark ? "Night" : "Day"}</span>
      </button>
      <BoundaryStatus />
    </div>
  );
}

/** The promise the product is built on, kept in view: answers stay inside the network. */
function BoundaryStatus() {
  const { config } = useSession();
  return (
    <div className="border-border/70 mt-1 flex items-center gap-2 border-t px-2.5 pt-2 pb-1.5 text-[11px]" title="The model, the documents and every answer stay inside this cluster">
      <span className="bg-signal live-dot size-1.5 shrink-0 rounded-full" aria-hidden />
      <span className="text-muted-foreground">Sealed network</span>
      {config?.environment && <span className="text-faint ms-auto truncate">{config.environment}</span>}
    </div>
  );
}

function Avatar({ name }: { name: string }) {
  return <PersonInitial name={name} />;
}

function RefusedPerson() {
  const { identity, refused, dismissRefused } = useSession();
  if (!refused || !identity) return null;
  return (
    <div role="alert" className="border-waiting/40 bg-waiting/10 flex items-start gap-2 rounded-xl border px-3 py-2 text-xs">
      <span className="flex-1">
        No person called <b>{refused}</b>. Still signed in as <b>{identity.user}</b>; pick someone below.
      </span>
      <button type="button" aria-label="Dismiss" onClick={dismissRefused} className="text-faint hover:text-foreground">
        <XIcon className="size-3.5" />
      </button>
    </div>
  );
}

function Identity() {
  const { config, identity, setIdentity, setSignInMessage } = useSession();
  const [liveRoles, setLiveRoles] = useState<Map<string, string>>(new Map());
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const user = identity?.user;
  useEffect(() => {
    if (!user) return;
    let live = true;
    api<{ people: { user_id: string; display_name: string }[] }>("/directory")
      .then((view) => live && setNames(new Map(view.people.map((person) => [person.user_id, person.display_name]))))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [user]);
  if (!config || !identity) return null;
  const role = roleOf(identity.groups);
  const name = names.get(identity.user);
  const trigger = (
    <button id="who" type="button" aria-label="Signed in as" className="hover:bg-foreground/[0.045] flex h-12 w-full items-center gap-2.5 rounded-xl px-1.5 text-start transition-colors">
      <Avatar name={identity.user} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{name ?? identity.user}</span>
        <span className="text-faint block truncate text-xs">{name ? `${identity.user} · ${role}` : role}</span>
      </span>
      <ChevronsUpDownIcon className="text-faint size-4" />
    </button>
  );
  const loadRoles = (open: boolean) => {
    if (open && config.mode === "headers") {
      api<{ people: { user_id: string; groups: string[] }[] }>("/directory")
        .then((view) => setLiveRoles(new Map(view.people.map((person) => [person.user_id, roleOf(person.groups)]))))
        .catch(() => undefined);
    }
  };
  return (
    <DropdownMenu onOpenChange={loadRoles}>
      <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="w-(--radix-dropdown-menu-trigger-width) min-w-60">
        {config.mode === "headers" ? (
          <>
            <DropdownMenuLabel className="text-faint text-xs font-normal">Switch person</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={identity.user} onValueChange={(user) => {
              const item = DEMO_PEOPLE.find((person) => person.user === user);
              if (item) setIdentity({ user: item.user, groups: item.groups });
            }}>
              {DEMO_PEOPLE.map((item) => (
                <DropdownMenuRadioItem key={item.user} value={item.user} className="gap-2.5">
                  <Avatar name={item.user} />
                  <span className="grid">
                    <span>{item.user} · {liveRoles.get(item.user) ?? item.role}</span>
                    <span className="text-faint text-xs">{item.can}</span>
                  </span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
          </>
        ) : (
          <>
            <DropdownMenuLabel className="text-faint text-xs font-normal">{identity.groups.join(", ")}</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={async () => {
                await signOut();
                setIdentity(null);
                setSignInMessage("Sign in with your account.");
              }}
            >
              <LogOutIcon /> Sign out
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function SignInDialog() {
  const { config, signInMessage, setSignInMessage, setIdentity } = useSession();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const open = config?.mode === "password" && Boolean(signInMessage);
  return (
    <Dialog open={open}>
      <DialogContent showCloseButton={false} onInteractOutside={(event) => event.preventDefault()} className="sm:max-w-sm">
        <form
          className="grid gap-4"
          onSubmit={async (event) => {
            event.preventDefault();
            setBusy(true);
            setProblem(null);
            try {
              const identity = await passwordLogin(username.trim(), password);
              setPassword("");
              setSignInMessage(null);
              setIdentity(identity);
            } catch (failure) {
              setProblem((failure as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <DialogHeader>
            <DialogTitle className="font-wordmark text-xl tracking-[0.12em]">ANTARA</DialogTitle>
            <DialogDescription>{signInMessage}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="login-user">Username</Label>
            <Input id="login-user" value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" required list="login-users" />
            <datalist id="login-users">{(config?.users || []).map((user) => <option key={user} value={user} />)}</datalist>
          </div>
          <div className="grid gap-2">
            <Label htmlFor="login-password">Password</Label>
            <Input id="login-password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required />
          </div>
          {problem && <p role="alert" className="text-destructive text-sm">{problem}</p>}
          <DialogFooter>
            <Button type="submit" disabled={busy} className="w-full">Sign in</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
