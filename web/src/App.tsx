import { AssistantRuntimeProvider } from "@assistant-ui/react";
import {
  ActivityIcon, BellRingIcon, BoxesIcon, ChevronRightIcon, ChevronsUpDownIcon, ClipboardListIcon, FileTextIcon, HeadsetIcon, InboxIcon, KeyRoundIcon, LogOutIcon,
  MessageSquarePlusIcon, MoonIcon, NetworkIcon, PanelLeftIcon, PlugZapIcon, SunIcon, UsersIcon, WorkflowIcon, WrenchIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ComponentType, type ReactNode } from "react";
import { ThreadListItems, ThreadListRoot } from "@/components/assistant-ui/elements/thread-list.aui";
import { NotificationBell } from "@/components/notification-bell";
import { PreviewProvider } from "@/components/preview";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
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
import { SessionProvider, usePolled, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { ApprovalsPage, useApprovals } from "@/pages/approvals";
import { ArchitecturePage } from "@/pages/architecture";
import { CatalogPage } from "@/pages/catalog";
import { GkeArchitecturePage } from "@/pages/gke-architecture";
import { InsightsIcon, InsightsPage } from "@/pages/insights";
import { IntegrationsPage } from "@/pages/integrations";
import { NotificationSettingsPage } from "@/pages/notification-settings";
import { AssistantPage } from "@/pages/assistant";
import { DeskPage, useDeskQueue } from "@/pages/desk";
import { DocumentsPage, useDocuments } from "@/pages/documents";
import { OperationsPage } from "@/pages/operations";
import { PeoplePage } from "@/pages/people";
import { RequestsPage, useRequests } from "@/pages/requests";

type PageKey = "assistant" | "requests" | "desk" | "documents" | "approvals" | "operations" | "architecture" | "people" | "catalog" | "insights" | "integrations" | "notifications";
const PAGES: Record<PageKey, ComponentType> = {
  assistant: AssistantPage, requests: RequestsPage, desk: DeskPage, documents: DocumentsPage, approvals: ApprovalsPage, operations: OperationsPage, architecture: ArchitectureForDeployment, people: PeoplePage, catalog: CatalogPage,
  insights: InsightsPage, integrations: IntegrationsPage, notifications: NotificationSettingsPage,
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
    page === "desk" ? has("service-desk") : page === "approvals" ? has("managers", "security-leads") : page === "operations" ? has("operators") : page === "insights" ? has("managers", "operators", "security-leads", "service-desk") : page === "integrations" ? has("operators", "security-leads") : true;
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
      <AppSidebar page={page} startChat={startChat} />
      <main className="flex h-svh min-w-0 flex-1 flex-col p-2 ps-0 max-md:ps-2">
        <div className="bg-background relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border">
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
    </SidebarProvider>
  );
}

function TopBar() {
  const { toggleSidebar, open, isMobile } = useSidebar();
  if (open && !isMobile) return null;
  return (
    <Button variant="ghost" size="icon" className="text-muted-foreground absolute top-3 left-3 z-20 size-8" onClick={toggleSidebar} aria-label="Show sidebar">
      <PanelLeftIcon />
    </Button>
  );
}

function AppSidebar({ page, startChat }: { page: PageKey; startChat: () => void }) {
  const { has } = useSession();
  const { toggleSidebar } = useSidebar();
  const { data: requests } = useRequests();
  const { data: queue } = useDeskQueue("open");
  const { data: docs } = useDocuments();
  const { data: approvals } = useApprovals();
  const counts: Partial<Record<PageKey, [number, boolean]>> = {
    requests: [(requests || []).filter((item) => item.open).length, false],
    desk: [(queue || []).filter((ticket) => ticket.status === "OPEN").length, true],
    documents: [(docs || []).length, false],
    approvals: [(approvals || []).length, true],
  };
  const nav: { key: PageKey; label: string; icon: ComponentType; show: boolean }[] = [
    { key: "requests", label: "My requests", icon: ClipboardListIcon, show: true },
    { key: "catalog", label: "Access catalog", icon: KeyRoundIcon, show: true },
    { key: "documents", label: "Documents", icon: FileTextIcon, show: true },
    { key: "desk", label: "Service desk", icon: HeadsetIcon, show: has("service-desk") },
    { key: "approvals", label: "Approvals", icon: InboxIcon, show: has("managers", "security-leads") },
    { key: "operations", label: "Operations", icon: WrenchIcon, show: has("operators") },
    { key: "insights", label: "Insights", icon: InsightsIcon, show: has("managers", "operators", "security-leads", "service-desk") },
    { key: "integrations", label: "Integrations", icon: PlugZapIcon, show: has("operators", "security-leads") },
    { key: "people", label: "People & roles", icon: UsersIcon, show: true },
    { key: "notifications", label: "Notification settings", icon: BellRingIcon, show: true },
    { key: "architecture", label: "Architecture", icon: NetworkIcon, show: true },
  ];

  return (
    <Sidebar collapsible="offcanvas" className="border-none">
      <SidebarHeader className="gap-3 px-3 pt-3">
        <div className="flex items-center justify-between">
          <a href="#assistant" aria-label="Antara home" className="bg-foreground text-background flex size-8 items-center justify-center rounded-lg">
            <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="3" width="26" height="26" rx="9" fill="none" stroke="currentColor" strokeWidth="3.4" /><circle cx="16" cy="16" r="5" fill="currentColor" /></svg>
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
          onClick={startChat}
          className="bg-background/40 hover:bg-sidebar-accent flex h-10 items-center gap-2.5 rounded-xl border px-3 text-sm transition-colors"
        >
          <MessageSquarePlusIcon className="size-4" />
          New chat
          <span className="ms-auto flex gap-1">
            <kbd className="text-faint bg-sidebar-accent/70 rounded px-1.5 font-sans text-[11px] leading-5">⌘</kbd>
            <kbd className="text-faint bg-sidebar-accent/70 rounded px-1.5 font-sans text-[11px] leading-5">K</kbd>
          </span>
        </button>
      </SidebarHeader>
      <SidebarContent className="side-nav gap-0 px-1">
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu className="gap-0.5">
              {nav.filter((item) => item.show).map((item) => {
                const [count, alert] = counts[item.key] || [0, false];
                return (
                  <SidebarMenuItem key={item.key}>
                    <SidebarMenuButton asChild isActive={page === item.key} className="h-9 rounded-lg">
                      <a href={`#${item.key}`} data-page={item.key} id={item.key === "approvals" ? "nav-approvals" : undefined}>
                        <item.icon />
                        {item.label}
                      </a>
                    </SidebarMenuButton>
                    {count > 0 && <SidebarMenuBadge className={cn("text-faint font-normal", alert && "text-waiting")}>{count}</SidebarMenuBadge>}
                  </SidebarMenuItem>
                );
              })}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
        <SidebarGroup className="min-h-0 flex-1">
          <SidebarGroupLabel className="text-faint px-2 text-xs font-normal">Chats</SidebarGroupLabel>
          <SidebarGroupContent className="min-h-0 overflow-y-auto" onClickCapture={() => page !== "assistant" && (location.hash = "assistant")}>
            <ThreadListRoot>
              <ThreadListItems />
            </ThreadListRoot>
            <ChatsEmpty />
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter className="gap-2 px-3 pb-3">
        <MenuCard />
        <Identity />
      </SidebarFooter>
    </Sidebar>
  );
}

function ChatsEmpty() {
  return <p className="text-faint px-2 py-1 text-xs only:block [:not(:only-child)]:hidden">Your chats appear here.</p>;
}

function MenuRow({ icon: Icon, children, href, onClick }: { icon: ComponentType<{ className?: string }>; children: ReactNode; href?: string; onClick?: () => void }) {
  const body = (
    <>
      <Icon className="size-4" />
      <span className="flex-1 text-start">{children}</span>
      <ChevronRightIcon className="text-faint size-3.5" />
    </>
  );
  const className = "hover:bg-sidebar-accent flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors";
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
      localStorage.setItem("antara.theme", dark ? "dark" : "light");
    } catch {
      /* private mode */
    }
  }, [dark]);
  return (
    <div className="bg-background/40 rounded-xl border p-1">
      {has("operators") && config?.signoz_url && <MenuRow icon={ActivityIcon} href="/ops">Dashboards</MenuRow>}
      {has("operators") && config?.signoz_url && config.environment.includes("k3s") && <MenuRow icon={BoxesIcon} href="/ops/kubernetes">Kubernetes</MenuRow>}
      {has("operators") && config?.temporal_url && <MenuRow icon={WorkflowIcon} href={config.temporal_url}>Workflows</MenuRow>}
      <button
        type="button"
        onClick={() => setDark(!dark)}
        aria-label={dark ? "Use light theme" : "Use dark theme"}
        className="theme-toggle hover:bg-sidebar-accent flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors"
      >
        {dark ? <MoonIcon className="size-4" /> : <SunIcon className="size-4" />}
        <span className="flex-1 text-start">Theme</span>
        <span className="text-faint text-xs">{dark ? "Dark" : "Light"}</span>
      </button>
    </div>
  );
}

function Avatar({ name }: { name: string }) {
  return (
    <span className="bg-sidebar-accent text-foreground flex size-8 shrink-0 items-center justify-center rounded-full text-sm font-medium uppercase" aria-hidden>
      {name.slice(0, 1)}
    </span>
  );
}

function Identity() {
  const { config, identity, setIdentity, setSignInMessage } = useSession();
  const [liveRoles, setLiveRoles] = useState<Map<string, string>>(new Map());
  if (!config || !identity) return null;
  const role = roleOf(identity.groups);
  const trigger = (
    <button id="who" type="button" aria-label="Signed in as" className="hover:bg-sidebar-accent flex h-12 w-full items-center gap-2.5 rounded-xl px-1.5 text-start transition-colors">
      <Avatar name={identity.user} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-medium">{identity.user}</span>
        <span className="text-faint block truncate text-xs">{role}</span>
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
            <DropdownMenuLabel className="text-faint text-xs font-normal">Switch demo person</DropdownMenuLabel>
            {DEMO_PEOPLE.map((item) => (
              <DropdownMenuItem key={item.user} role="option" onSelect={() => setIdentity({ user: item.user, groups: item.groups })} className="gap-2.5">
                <Avatar name={item.user} />
                <span className="grid">
                  <span>{item.user} · {liveRoles.get(item.user) ?? item.role}</span>
                  <span className="text-faint text-xs">{item.can}</span>
                </span>
              </DropdownMenuItem>
            ))}
          </>
        ) : (
          <>
            <DropdownMenuLabel className="text-faint text-xs font-normal">{identity.groups.join(", ")}</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={async () => {
                await signOut();
                setIdentity(null);
                setSignInMessage("Sign in with your demo account.");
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
            <DialogTitle className="font-wordmark text-xl tracking-wide">ANTARA</DialogTitle>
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
