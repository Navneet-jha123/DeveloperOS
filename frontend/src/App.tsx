/** Application root: session bootstrap, theme, routing, shell. */

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, getToken, setToken, type Me } from "./api";
import { DataProvider, useAppData } from "./data/store";
import { usePersistentState } from "./lib/hooks";
import { useShellHotkeys, useSidebarState } from "./lib/shellHooks";
import { readViewFromHash, writeViewToHash, type ViewId } from "./lib/nav";
import { CommandPalette, Sidebar, TabBar, TopBar } from "./components/shell";
import { Banner, ToastStack } from "./components/ui";
import { AmbientField, BootSplash } from "./components/Cinematic";
import { GhostCursor } from "./components/GhostCursor";
import { useToasts } from "./lib/hooks";
import { Icon } from "./components/Icons";
import { LoginScreen } from "./pages/LoginScreen";
import { OverviewPage } from "./pages/OverviewPage";
import { ControllerPage } from "./pages/ControllerPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { TasksPage } from "./pages/TasksPage";
import { ActivityPage } from "./pages/ActivityPage";
import { BackupsPage } from "./pages/BackupsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { AgentsPage } from "./pages/AgentsPage";
import { ModelsPage } from "./pages/ModelsPage";
import { LearningPage } from "./pages/LearningPage";
import { PlanningPage } from "./pages/PlanningPage";
import { CalendarPage } from "./pages/CalendarPage";
import { QualityPage } from "./pages/QualityPage";
import { ReleasesPage } from "./pages/ReleasesPage";
import { OpportunitiesPage } from "./pages/OpportunitiesPage";
import { CreatorPage } from "./pages/CreatorPage";

/* ---------------------------------------------------------------- theme */

function useAppearance() {
  const [theme, setTheme] = usePersistentState<"dark" | "light">("developer-os.theme", "dark");
  const [motion, setMotion] = usePersistentState<boolean>("developer-os.motion", true);
  const [density, setDensity] = usePersistentState<"comfortable" | "compact">(
    "developer-os.density",
    "comfortable",
  );

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = theme;
    root.dataset.motion = motion ? "on" : "off";
    root.dataset.density = density;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "dark" ? "#0a0b0f" : "#f5f5f8");
  }, [theme, motion, density]);

  return { theme, setTheme, motion, setMotion, density, setDensity };
}

/* ------------------------------------------------------------- boot state */

function BootScreen() {
  return (
    <div style={{ display: "grid", placeItems: "center", minHeight: "100dvh" }}>
      <div className="stack" style={{ alignItems: "center", gap: 14 }}>
        <div className="brand-mark" style={{ width: 38, height: 38, fontSize: 17 }} aria-hidden="true">
          D
        </div>
        <div className="text-xs text-muted">Restoring your session…</div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- shell body */

function Shell({
  me,
  notify,
}: {
  me: Me;
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
}) {
  const [view, setView] = useState<ViewId>(() => readViewFromHash());
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [collapsed, setCollapsed] = useSidebarState();
  const [mobileNav, setMobileNav] = useState(false);
  const appearance = useAppearance();
  const { approvals, executions, error, connection, loaded, refresh, busy } = useAppData();

  const navigate = useCallback((next: ViewId) => {
    setView(next);
    writeViewToHash(next);
    setMobileNav(false);
    // Land at the top of the new screen; the content area scrolls, not the page.
    window.scrollTo({ top: 0, behavior: "instant" as ScrollBehavior });
  }, []);

  // Keep the view in sync with back/forward and manual hash edits.
  useEffect(() => {
    const onHashChange = () => setView(readViewFromHash());
    window.addEventListener("hashchange", onHashChange);
    if (!window.location.hash) writeViewToHash("overview");
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useShellHotkeys({
    onOpenPalette: () => setPaletteOpen(true),
    onClosePalette: () => setPaletteOpen(false),
    paletteOpen,
  });

  const counts = useMemo(
    () => ({
      approvals: approvals.length,
      running: executions.filter((execution) => execution.status === "RUNNING").length,
    }),
    [approvals, executions],
  );

  return (
    <>
      <AmbientField />
      <GhostCursor />
      <BootSplash />
    <div className="shell" data-collapsed={collapsed ? "true" : "false"}>
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <Sidebar
        current={view}
        onNavigate={navigate}
        collapsed={collapsed}
        onToggle={() => setCollapsed(!collapsed)}
        counts={counts}
      />

      <div className="main">
        <TopBar
          current={view}
          onOpenPalette={() => setPaletteOpen(true)}
          onToggleSidebar={() => setMobileNav((previous) => !previous)}
          mobileSidebarOpen={mobileNav}
        />

        <main className="content" id="main-content" tabIndex={-1}>
          {error && loaded ? (
            <div style={{ marginBottom: "var(--sp-4)" }}>
              <Banner
                tone={connection === "down" ? "danger" : "warn"}
                title={connection === "down" ? "Backend unreachable" : "Some data may be stale"}
                action={
                  <button type="button" className="btn btn-sm btn-ghost" onClick={() => void refresh()} disabled={busy}>
                    <Icon.refresh size={13} /> Retry
                  </button>
                }
              >
                {error.message}
              </Banner>
            </div>
          ) : null}

          <div key={view} className="enter">
            {view === "overview" ? (
              <OverviewPage onNavigate={navigate} onOpenPalette={() => setPaletteOpen(true)} />
            ) : null}
            {view === "controller" ? <ControllerPage notify={notify} /> : null}
            {view === "planning" ? <PlanningPage /> : null}
            {view === "calendar" ? <CalendarPage /> : null}
            {view === "projects" ? (
              <ProjectsPage notify={notify} onOpenController={() => navigate("controller")} />
            ) : null}
            {view === "tasks" ? <TasksPage notify={notify} /> : null}
            {view === "agents" ? <AgentsPage onOpenController={() => navigate("controller")} onOpenApprovals={() => navigate("approvals")} /> : null}
            {view === "models" ? <ModelsPage /> : null}
            {view === "quality" ? <QualityPage /> : null}
            {view === "releases" ? <ReleasesPage /> : null}
            {view === "opportunities" ? <OpportunitiesPage /> : null}
            {view === "creator" ? <CreatorPage /> : null}
            {view === "approvals" ? <ApprovalsPage notify={notify} /> : null}
            {view === "activity" ? <ActivityPage /> : null}
            {view === "backups" ? (
              <BackupsPage notify={notify} isDeviceSession={me.is_device} />
            ) : null}
            {view === "learning" ? <LearningPage /> : null}
            {view === "settings" ? (
              <SettingsPage
                notify={notify}
                theme={appearance.theme}
                onTheme={appearance.setTheme}
                motion={appearance.motion}
                onMotion={appearance.setMotion}
                density={appearance.density}
                onDensity={appearance.setDensity}
                isDeviceSession={me.is_device}
              />
            ) : null}
          </div>
        </main>
      </div>

      <TabBar current={view} onNavigate={navigate} />

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={navigate}
        onToggleTheme={() => appearance.setTheme(appearance.theme === "dark" ? "light" : "dark")}
        onToggleMotion={() => appearance.setMotion(!appearance.motion)}
      />
      </div>
    </>
  );
}

/* ------------------------------------------------------------------- root */

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [booting, setBooting] = useState(() => Boolean(getToken()));
  const { toasts, push, dismiss } = useToasts();

  useEffect(() => {
    const token = getToken();
    if (!token) return;
    api
      .me()
      .then((result) => setMe(result))
      .catch(() => setToken(null))
      .finally(() => setBooting(false));
  }, []);

  const onUnauthorized = useCallback(() => {
    setToken(null);
    setMe(null);
  }, []);

  if (booting) return <BootScreen />;

  if (!me) {
    return (
      <>
        <AmbientField />
        <GhostCursor />
        <BootSplash />
        <LoginScreen onSignedIn={() => window.location.reload()} />
        <ToastStack toasts={toasts} onDismiss={dismiss} />
      </>
    );
  }

  return (
    <>
      <DataProvider user={me} onUnauthorized={onUnauthorized}>
        <Shell me={me} notify={(toast) => push(toast)} />
      </DataProvider>
      <ToastStack toasts={toasts} onDismiss={dismiss} />
    </>
  );
}
