import { lazy, Suspense, useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import { setUnauthorizedHandler } from "./api";
import { ChatPage } from "./pages/ChatPage";
import { LoginPage } from "./pages/LoginPage";
import { TracesPage } from "./pages/TracesPage";
import { UsersPage } from "./pages/UsersPage";
import { AssistantPage } from "./pages/AssistantPage";
import { ChannelGuidePage } from "./pages/ChannelGuidePage";
import { AppLayout } from "./components/AppShell";
import { ConfirmDialog, Toast } from "./components/Feedback";
import { applyLang } from "./i18n";
import { applyTheme, getState } from "./store";

const ProjectsPage = lazy(() => import("./pages/ProjectsPage").then(module => ({ default: module.ProjectsPage })));
const SharedDocumentPage = lazy(() => import("./projects/SharedDocumentPage"));

/** Any 401 means the same thing — the session expired, or the gateway was
 *  restarted without one — and the same answer: the login page, remembering
 *  where the user was. Registered here because `api.ts` must not know about
 *  the router. */
function AuthGate() {
  const nav = useNavigate();
  const loc = useLocation();
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (loc.pathname === "/login") return;
      nav(`/login?next=${encodeURIComponent(loc.pathname + loc.search)}`, { replace: true });
    });
  }, [nav, loc.pathname, loc.search]);
  return null;
}

export function App() {
  // Both on <html>, so a deep link straight to /traces is themed and tagged too.
  useEffect(() => {
    applyTheme(getState().theme);
    applyLang(getState().lang);
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    const syncSystemTheme = () => {
      if (getState().theme === "auto") applyTheme("auto");
    };
    systemTheme.addEventListener("change", syncSystemTheme);
    return () => systemTheme.removeEventListener("change", syncSystemTheme);
  }, []);
  return (
    <BrowserRouter>
      <AuthGate />
      <Routes>
        <Route path="/" element={<Navigate to="/chat" replace />} />
        <Route element={<AppLayout />}>
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/traces" element={<TracesPage />} />
          <Route path="/users" element={<UsersPage />} />
          <Route path="/assistant" element={<AssistantPage />} />
          <Route path="/assistant/guide/:channelId" element={<ChannelGuidePage />} />
          <Route path="/projects" element={<Suspense fallback={null}><ProjectsPage /></Suspense>} />
          <Route path="/projects/:projectId" element={<Suspense fallback={null}><ProjectsPage /></Suspense>} />
        </Route>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/shared/:token" element={<Suspense fallback={null}><SharedDocumentPage /></Suspense>} />
        <Route path="*" element={<Navigate to="/chat" replace />} />
      </Routes>
      <Toast />
      <ConfirmDialog />
    </BrowserRouter>
  );
}
