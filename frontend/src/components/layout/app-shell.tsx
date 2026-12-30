"use client";

import Link from "next/link";
import Image from "next/image";
import { usePathname, useRouter } from "next/navigation";
import {
  Activity, ArrowLeftRight, BarChart3, BookOpen, ChevronLeft, ChevronRight, Command,
  Download, Files, Flag, Gauge, LayoutDashboard, ListChecks, LogOut, Menu, Moon, PenLine, Plug, Search, Settings,
  GitCompare, ShieldCheck, Sparkles, Sun, Table2, Upload, UserCircle2, Users, X, type LucideIcon,
} from "lucide-react";
import appLogo from "@/app/icon.png";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAuthStore } from "@/stores/auth";
import { toast } from "@/components/ui/toaster";
import { cn } from "@/lib/utils";
import { useTheme } from "@/lib/theme";
import { UserAvatar } from "@/components/profile/user-avatar";
import { BrandSplash } from "@/components/ui/brand-splash";
import { NotificationBell } from "@/components/layout/notification-bell";
import { CommandPalette, ShortcutsDialog } from "@/components/layout/command-palette";
import { useInstallPrompt } from "@/components/layout/pwa";
import { Dialog } from "@/components/ui/dialog";
import { createSequenceTracker, isTypingTarget } from "@/lib/collaboration";
import TermsAndConditions from "@/components/layout/terms_and_conditions";

export type NavItem = { label: string; href: string; icon: LucideIcon; description?: string; adminOnly?: boolean };

const navigation: NavItem[] = [
  { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard, description: "Overview and recent activity" },
  { label: "AI Chat", href: "/chat", icon: Sparkles, description: "Ask grounded questions" },
  { label: "AI Search", href: "/search", icon: Search, description: "Search across documents" },
  { label: "Documents", href: "/documents", icon: Files, description: "Browse and manage files" },
  { label: "Upload", href: "/upload", icon: Upload, description: "Add new documents" },
  { label: "Convert", href: "/convert", icon: ArrowLeftRight, description: "Convert files between formats" },
  { label: "Compare", href: "/compare", icon: GitCompare, description: "Compare two documents side by side" },
  { label: "Extract", href: "/extract", icon: Table2, description: "Pull fields from documents into a table" },
  { label: "Write", href: "/write", icon: PenLine, description: "Draft a document from your documents" },
  { label: "Knowledge Bases", href: "/knowledge-bases", icon: BookOpen, description: "Curated collections" },
  { label: "Connectors", href: "/connectors", icon: Plug, description: "Drive, SharePoint, Confluence, Notion, Slack, websites" },
  { label: "Workspaces", href: "/workspaces", icon: Users, description: "Teams and access" },
];

const management: NavItem[] = [
  { label: "Users", href: "/users", icon: Users, description: "Roles and members" },
  { label: "Activity Logs", href: "/activity", icon: Activity, description: "Audit trail" },
  { label: "Analytics", href: "/analytics", icon: BarChart3, description: "Usage overview" },
  { label: "Answer Quality", href: "/admin/quality", icon: Gauge, description: "Accuracy over time, worst-rated answers", adminOnly: true },
  { label: "Review Queue", href: "/admin/reviews", icon: Flag, description: "Answers flagged as wrong", adminOnly: true },
  { label: "Jobs", href: "/admin/jobs", icon: ListChecks, description: "Processing queue, failures, re-indexing", adminOnly: true },
  // { label: "API & Webhooks", href: "/settings/developer", icon: KeyRound, description: "API keys and webhooks" },
  { label: "Settings", href: "/settings", icon: Settings, description: "Preferences" },
];

const adminItem: NavItem = { label: "Admin Panel", href: "/admin", icon: ShieldCheck, description: "Administration" };
const profileItem: NavItem = { label: "Profile", href: "/profile", icon: UserCircle2, description: "Your account" };

const SIDEBAR_HIDDEN_KEY = "ks_sidebar_hidden";
const RETURN_PATH_KEY = "ks_before_profile";
const DEFAULT_RETURN_PATH = "/dashboard";
const DESKTOP_QUERY = "(min-width: 1024px)"; // Tailwind's lg breakpoint

/** Only same-site paths other than the profile itself; anything else goes to the dashboard. */
function safeReturnPath(value: string | null) {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return DEFAULT_RETURN_PATH;
  const path = value.split(/[?#]/)[0];
  if (path === "/profile" || path.startsWith("/profile/")) return DEFAULT_RETURN_PATH;
  return value;
}

function isActive(pathname: string, href: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  // Individual selectors: subscribing to the whole store would re-render the
  // entire shell (and the page inside it) on every auth-store update.
  const user = useAuthStore((state) => state.user);
  const accessToken = useAuthStore((state) => state.accessToken);
  const isInitialized = useAuthStore((state) => state.isInitialized);
  const initialize = useAuthStore((state) => state.initialize);
  const logout = useAuthStore((state) => state.logout);
  const loadUser = useAuthStore((state) => state.loadUser);
  const queryClient = useQueryClient();
  const { theme, toggleTheme } = useTheme();
  const dark = theme === "dark";
  const [collapsed, setCollapsed] = useState(false);
  // Ctrl+B (Cmd+B on macOS) hides the whole sidebar on desktop; remembered across visits.
  const [sidebarHidden, setSidebarHidden] = useState(false);
  // Where the avatar goes back to when clicked again on the profile page.
  const [returnPath, setReturnPath] = useState(DEFAULT_RETURN_PATH);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [signOutOpen, setSignOutOpen] = useState(false);
  const { canInstall, install } = useInstallPrompt();
  const isSignedIn = isInitialized && Boolean(accessToken);
  const isAdmin = user?.role === "ADMIN";

  useEffect(() => {
    void initialize();
  }, [initialize]);

  useEffect(() => {
    if (isInitialized && !accessToken) {
      router.replace("/login");
    }
  }, [accessToken, isInitialized, router]);

  // Roles can change while the app is open: another administrator, the API or
  // scripts/create_admin.py. Re-read the account when the tab regains focus and
  // every minute, so navigation and permissions follow the database.
  useEffect(() => {
    if (!isSignedIn) return;
    const refresh = () => {
      if (document.visibilityState === "visible") void loadUser();
    };
    const timer = window.setInterval(refresh, 60_000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [isSignedIn, loadUser]);

  const role = user?.role;
  const previousRole = useRef(role);
  useEffect(() => {
    const before = previousRole.current;
    previousRole.current = role;
    if (before && role && before !== role) {
      toast.info(`Your role is now ${role.toLowerCase()}`, { description: "Pages and actions now follow your new access." });
      void queryClient.invalidateQueries();
    }
  }, [role, queryClient]);

  // Warm every section once signed in so switching between them is instant
  // (production builds; the dev server compiles routes on first visit instead).
  useEffect(() => {
    if (!isSignedIn) return;
    for (const item of [...navigation, ...management, profileItem, adminItem]) {
      if (!item.adminOnly || isAdmin) router.prefetch(item.href);
    }
  }, [isAdmin, isSignedIn, router]);

  useEffect(() => {
    try {
      setSidebarHidden(window.localStorage.getItem(SIDEBAR_HIDDEN_KEY) === "1");
      setReturnPath(safeReturnPath(window.sessionStorage.getItem(RETURN_PATH_KEY)));
    } catch {
      // Storage can be unavailable (private mode); the defaults are fine.
    }
  }, []);

  const toggleSidebar = () => {
    if (window.matchMedia(DESKTOP_QUERY).matches) {
      setSidebarHidden((hidden) => {
        try {
          window.localStorage.setItem(SIDEBAR_HIDDEN_KEY, hidden ? "0" : "1");
        } catch {
          // Not remembered, but still toggled.
        }
        return !hidden;
      });
    } else {
      setMobileOpen((open) => !open);
    }
  };
  const toggleSidebarRef = useRef(toggleSidebar);
  toggleSidebarRef.current = toggleSidebar;

  // On phones and tablets the sidebar is an off-canvas drawer: while closed it is
  // `inert` (out of the tab order and the accessibility tree); opening it moves focus in.
  const [isDesktop, setIsDesktop] = useState(true);
  const sidebarRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const query = window.matchMedia(DESKTOP_QUERY);
    const update = () => setIsDesktop(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    if (mobileOpen && !isDesktop) {
      sidebarRef.current?.querySelector<HTMLElement>("a[aria-current='page'], nav a")?.focus({ preventScroll: true });
    }
  }, [mobileOpen, isDesktop]);

  const anyDialogOpen = commandOpen || shortcutsOpen || signOutOpen;
  const anyDialogOpenRef = useRef(anyDialogOpen);
  anyDialogOpenRef.current = anyDialogOpen;

  useEffect(() => {
    const sequence = createSequenceTracker();
    const onKeyDown = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      if ((event.metaKey || event.ctrlKey) && key === "k") {
        event.preventDefault();
        setShortcutsOpen(false);
        setCommandOpen((open) => !open);
      } else if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && key === "b") {
        // Overrides the browser's bookmarks shortcut, as editors do.
        event.preventDefault();
        if (!event.repeat) toggleSidebarRef.current();
      } else if (event.key === "Escape") {
        setCommandOpen(false);
        setSignOutOpen(false);
        setMobileOpen(false);
      } else if (
        !event.metaKey && !event.ctrlKey && !event.altKey && !event.defaultPrevented && !event.repeat
        && !anyDialogOpenRef.current && !isTypingTarget(event.target as HTMLElement | null)
      ) {
        // Single-key shortcuts: "?" for help, "g" then a letter to go somewhere.
        if (event.key === "?") {
          event.preventDefault();
          setShortcutsOpen(true);
          return;
        }
        const destination = sequence(event.key);
        if (destination) {
          event.preventDefault();
          setMobileOpen(false);
          router.push(destination);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [router]);

  const allItems = useMemo(
    () => [...navigation, ...management.filter((item) => !item.adminOnly || isAdmin), profileItem, ...(isAdmin ? [adminItem] : [])],
    [isAdmin],
  );
  const visibleManagement = allItems.filter((item) => management.includes(item));
  const current = allItems.find((item) => isActive(pathname, item.href));
  const onProfile = isActive(pathname, "/profile");
  // The avatar toggles: to the profile, and from the profile back to where you were.
  const profileHref = onProfile ? returnPath : "/profile";
  const onAvatarClick = () => {
    setMobileOpen(false);
    if (onProfile) return;
    const here = safeReturnPath(`${window.location.pathname}${window.location.search}${window.location.hash}`);
    setReturnPath(here);
    try {
      window.sessionStorage.setItem(RETURN_PATH_KEY, here);
    } catch {
      // Falls back to the dashboard after a reload.
    }
  };

  if (!isSignedIn) {
    return <BrandSplash />;
  }

  const navLink = (item: NavItem) => {
    const active = isActive(pathname, item.href);
    const Icon = item.icon;
    return (
      <Link
        key={item.href}
        href={item.href}
        title={collapsed ? item.label : undefined}
        onClick={() => setMobileOpen(false)}
        aria-current={active ? "page" : undefined}
        className={cn(
          "group relative flex h-10 items-center gap-3 rounded-xl px-3 text-sm font-medium transition-all duration-200",
          active
            ? "bg-gradient-to-r from-brand-500/[0.14] via-brand-500/[0.06] to-transparent text-brand-700 dark:from-brand-400/20 dark:via-brand-400/[0.07] dark:text-white"
            : "text-slate-600 hover:bg-slate-900/[0.04] hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-white/[0.05] dark:hover:text-zinc-100",
          collapsed && "lg:justify-center lg:px-0",
        )}
      >
        <span
          className={cn(
            "absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-gradient-to-b from-brand-400 to-cyan-400 transition-all duration-300",
            active ? "opacity-100" : "h-0 opacity-0",
          )}
        />
        <Icon
          className={cn(
            "h-[18px] w-[18px] shrink-0 transition-transform duration-200 group-hover:scale-110",
            active && "text-brand-600 dark:text-brand-300",
          )}
        />
        <span className={cn("truncate", collapsed && "lg:hidden")}>{item.label}</span>
      </Link>
    );
  };

  const sectionLabel = (label: string) => (
    <div className={cn("mb-2 px-3 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-400 dark:text-zinc-500", collapsed && "lg:hidden")}>
      {label}
    </div>
  );

  return (
    <div className="relative min-h-screen lg:flex">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[90] focus:rounded-xl focus:bg-white focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-brand-700 focus:shadow-xl dark:focus:bg-zinc-900 dark:focus:text-brand-200"
      >
        Skip to main content
      </a>
      {/* Ambient gradient backdrop */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 -z-10"
        style={{
          background:
            "radial-gradient(56rem 36rem at 92% -12%, var(--glow-a), transparent 60%), radial-gradient(44rem 30rem at -8% 108%, var(--glow-b), transparent 60%), radial-gradient(30rem 20rem at 50% 50%, var(--glow-c), transparent 70%)",
        }}
      />

      <aside
        ref={sidebarRef}
        id="app-sidebar"
        aria-label="Main navigation"
        inert={!isDesktop && !mobileOpen ? true : undefined}
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-[264px] max-w-[85vw] flex-col pb-[env(safe-area-inset-bottom)] pt-[env(safe-area-inset-top)] print:hidden border-r border-slate-200/70 bg-white/80 backdrop-blur-2xl transition-[width,transform] duration-300 ease-out dark:border-white/[0.06] dark:bg-[#0a0b14]/80 lg:sticky lg:top-0 lg:h-screen",
          collapsed && "lg:w-[76px]",
          mobileOpen ? "translate-x-0 shadow-2xl" : "-translate-x-full lg:translate-x-0",
          sidebarHidden && "lg:hidden",
        )}
      >
        <div className={cn("flex h-16 items-center px-4", collapsed && "lg:justify-center lg:px-0")}>
          <Link href="/dashboard" className="flex min-w-0 items-center gap-3">
            <Image src={appLogo} alt="" className="h-9 w-9 shrink-0 rounded-xl object-contain" />
            <div className={cn("min-w-0", collapsed && "lg:hidden")}>
              <div className="truncate text-sm font-semibold tracking-tight">KnowledgeSphere</div>
              <div className="text-[11px] font-medium text-brand-600 dark:text-brand-300">Enterprise AI</div>
            </div>
          </Link>
          <button className="ghost-icon-button ml-auto lg:hidden" onClick={() => setMobileOpen(false)} aria-label="Close navigation">
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav aria-label="Sections" className="flex-1 overflow-y-auto px-3 pb-3 pt-2">
          {sectionLabel("Workspace")}
          <div className="space-y-0.5">{navigation.map(navLink)}</div>
          <div className="mt-6">
            {sectionLabel("Management")}
            <div className="space-y-0.5">{visibleManagement.map(navLink)}</div>
          </div>
          {isAdmin && (
            <div className="mt-6">
              {sectionLabel("Administration")}
              {navLink(adminItem)}
            </div>
          )}
        </nav>

        <div className="border-t border-slate-200/70 p-3 dark:border-white/[0.06]">
          <Link
            href={profileHref}
            onClick={onAvatarClick}
            className={cn(
              "flex items-center gap-3 rounded-xl p-2 transition hover:bg-slate-900/[0.04] dark:hover:bg-white/[0.05]",
              collapsed && "lg:justify-center",
            )}
            title={onProfile ? "Back to the previous page" : "Profile"}
          >
            <UserAvatar avatarUrl={user?.avatar_url} name={user?.full_name || user?.email || "User"} className="h-9 w-9 text-xs ring-2 ring-white dark:ring-zinc-900" />
            <div className={cn("min-w-0 flex-1", collapsed && "lg:hidden")}>
              <p className="truncate text-sm font-medium">{user?.full_name || "Your account"}</p>
              <p className="truncate text-xs text-slate-500 dark:text-zinc-500">{user?.email}</p>
            </div>
          </Link>
          {canInstall && (
            <button
              type="button"
              onClick={async () => {
                if (await install()) toast.success("KnowledgeSphere AI installed", { description: "Open it from your home screen or app list." });
              }}
              className={cn(
                "mt-2 flex h-9 w-full items-center justify-center gap-2 rounded-xl border border-brand-200 text-sm font-medium text-brand-700 transition hover:bg-brand-50 dark:border-brand-400/30 dark:text-brand-200 dark:hover:bg-brand-400/10",
                collapsed && "lg:px-0",
              )}
              title="Install the app on this device"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              <span className={cn(collapsed && "lg:sr-only")}>Install app</span>
            </button>
          )}
          <div className={cn("mt-2 flex gap-1", collapsed && "lg:flex-col")}>
            <button
              onClick={toggleTheme}
              className="ghost-icon-button h-9 flex-1"
              aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
              title={dark ? "Light mode" : "Dark mode"}
            >
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            <button onClick={() => setSignOutOpen(true)} className="ghost-icon-button h-9 flex-1 hover:!text-red-500" aria-label="Sign out" title="Sign out">
              <LogOut className="h-4 w-4" />
            </button>
            <button
              onClick={() => setCollapsed((value) => !value)}
              className="ghost-icon-button hidden h-9 flex-1 lg:inline-flex"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar (Ctrl+B hides it)" : "Collapse sidebar (Ctrl+B hides it)"}
            >
              {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </aside>

      {mobileOpen && (
        <button className="fixed inset-0 z-30 animate-fade-in bg-slate-950/40 backdrop-blur-sm lg:hidden" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />
      )}

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex h-[calc(4rem+env(safe-area-inset-top))] pt-[env(safe-area-inset-top)] print:hidden items-center gap-3 border-b border-slate-200/70 bg-white/70 px-4 backdrop-blur-2xl dark:border-white/[0.06] dark:bg-[#07080f]/70 sm:px-6">
          <button
            className={cn("ghost-icon-button h-9 w-9", !sidebarHidden && "lg:hidden")}
            onClick={toggleSidebar}
            aria-label="Show navigation"
            aria-controls="app-sidebar"
            aria-expanded={mobileOpen || undefined}
            title="Show navigation (Ctrl+B)"
          >
            <Menu className="h-5 w-5" />
          </button>
          <div className="hidden min-w-0 items-center gap-2 text-sm sm:flex">
            <span className="text-slate-400 dark:text-zinc-500">KnowledgeSphere</span>
            <ChevronRight className="h-3.5 w-3.5 text-slate-300 dark:text-zinc-600" />
            <span key={current?.href} className="animate-slide-in-left truncate font-medium">{current?.label ?? "Workspace"}</span>
          </div>
          <button
            onClick={() => setCommandOpen(true)}
            aria-haspopup="dialog"
            aria-keyshortcuts="Control+K Meta+K"
            className="group ml-auto hidden h-9 w-full max-w-xs items-center gap-2 rounded-xl border border-slate-200/80 bg-white/70 px-3 text-sm text-slate-500 transition hover:border-brand-200 hover:text-slate-700 md:flex dark:border-white/10 dark:bg-white/[0.03] dark:hover:border-brand-400/40 dark:hover:text-zinc-200"
          >
            <Search className="h-4 w-4 transition group-hover:text-brand-500" aria-hidden="true" />
            <span>Jump to…</span>
            <span className="ml-auto flex items-center gap-0.5 rounded-md border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] font-medium dark:border-white/10 dark:bg-white/5" aria-hidden="true">
              <Command className="h-3 w-3" />K
            </span>
          </button>
          <div className="ml-auto flex items-center gap-2 md:ml-0">
            <button
              type="button"
              onClick={() => setCommandOpen(true)}
              className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200/80 bg-white/70 text-slate-600 transition hover:border-brand-200 md:hidden dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-300"
              aria-label="Open command palette"
              aria-haspopup="dialog"
            >
              <Search className="h-4 w-4" aria-hidden="true" />
            </button>
            <NotificationBell />
            <TermsAndConditions />
            <button
              onClick={toggleTheme}
              className="relative flex h-9 w-9 items-center justify-center overflow-hidden rounded-xl border border-slate-200/80 bg-white/70 transition hover:border-brand-200 dark:border-white/10 dark:bg-white/[0.03]"
              aria-label="Toggle theme"
            >
              <Sun className={cn("absolute h-4 w-4 transition-all duration-500", dark ? "rotate-0 scale-100 opacity-100" : "-rotate-90 scale-0 opacity-0")} />
              <Moon className={cn("absolute h-4 w-4 transition-all duration-500", dark ? "rotate-90 scale-0 opacity-0" : "rotate-0 scale-100 opacity-100")} />
            </button>
            <Link
              href={profileHref}
              onClick={onAvatarClick}
              aria-label={onProfile ? "Back to the previous page" : "View profile and account settings"}
              title={onProfile ? "Back to the previous page" : "Profile"}
              className="rounded-full ring-2 ring-transparent transition hover:ring-brand-300/60 focus:outline-none focus-visible:ring-brand-500"
            >
              <UserAvatar avatarUrl={user?.avatar_url} name={user?.full_name || user?.email || "User"} className="h-9 w-9 text-xs" />
            </Link>
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="outline-none">{children}</main>
      </div>

      {commandOpen && (
        <CommandPalette
          items={allItems}
          dark={dark}
          canInstall={canInstall}
          onClose={() => setCommandOpen(false)}
          onNavigate={(href) => {
            setCommandOpen(false);
            setMobileOpen(false);
            router.push(href);
          }}
          onToggleTheme={() => {
            toggleTheme();
            setCommandOpen(false);
          }}
          onSignOut={() => {
            setCommandOpen(false);
            setSignOutOpen(true);
          }}
          onShowShortcuts={() => {
            setCommandOpen(false);
            setShortcutsOpen(true);
          }}
          onInstall={() => {
            setCommandOpen(false);
            void install();
          }}
        />
      )}

      <ShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />

      <Dialog
        open={signOutOpen}
        onClose={() => setSignOutOpen(false)}
        size="sm"
        title="Sign out of KnowledgeSphere AI?"
        description="You will need to sign in again to access your documents and chats."
        footer={
          <>
            <button type="button" onClick={() => setSignOutOpen(false)} className="secondary-button" data-autofocus>Cancel</button>
            <button
              type="button"
              onClick={async () => {
                await logout();
                setSignOutOpen(false);
                router.replace("/login");
              }}
              className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-red-600 to-rose-600 px-4 text-sm font-medium text-white shadow-[0_6px_20px_-6px_rgba(225,29,72,.6)] transition hover:brightness-110 active:scale-[0.98]"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />Sign out
            </button>
          </>
        }
      >
        <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-red-500/10 text-red-600 ring-1 ring-inset ring-red-500/20 dark:text-red-400">
          <LogOut className="h-5 w-5" aria-hidden="true" />
        </div>
      </Dialog>
    </div>
  );
}
