import type { ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useParams, type Location } from "react-router";
import { canSeeHealth, useSession, type Me } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ErrorState, Loading } from "./components/states";
import { Page } from "./components/ui";
import { Ask } from "./pages/Ask";
import { DocumentPage } from "./pages/Document";
import { Documents } from "./pages/Documents";
import { Health } from "./pages/Health";
import { Home } from "./pages/Home";
import { Integrations } from "./pages/Integrations";
import { Login } from "./pages/Login";
import { Policies, PolicyPage } from "./pages/Policies";
import { ResultPage } from "./pages/Result";
import { canEditLimits } from "./limits";
import { Settings, SettingsLimits } from "./pages/Settings";
import { Upload } from "./pages/Upload";
import { DemoNote, Shell } from "./Shell";

export function App() {
  const location = useLocation();
  return (
    <ErrorBoundary resetKey={location.key}>
      <Pages />
    </ErrorBoundary>
  );
}

function Pages() {
  const { data: session, error, isPending, refetch } = useSession();
  const location = useLocation();

  if (isPending) return <Loading />;
  if (session === undefined) {
    return (
      <main>
        <DemoNote />
        <ErrorState error={error} onRetry={() => void refetch()} />
      </main>
    );
  }
  if (session === null || session === "expired") {
    // Remember the page they asked for, and return there after login.
    if (location.pathname !== "/login") {
      const { search, hash } = location;
      const pathname = location.pathname.replace(/^\/+/, "/"); // "//x" would mean another website
      return <Navigate to="/login" replace state={{ from: { pathname, search, hash } }} />;
    }
    return <Login expired={session === "expired"} />;
  }
  if (location.pathname === "/login") {
    const from = (location.state as { from?: Partial<Location> } | null)?.from;
    return <Navigate to={from ?? "/"} replace />;
  }
  return (
    // The key makes a different user start with fresh pages, not the last one's half-filled forms.
    <Shell key={session.id} me={session}>
      <Routes>
        <Route path="/" element={<Home me={session} />} />
        <Route path="/ask" element={<Ask key="new" id={null} me={session} />} />
        <Route path="/ask/:id" element={<ForOne page={Ask} me={session} />} />
        <Route path="/documents" element={<Documents me={session} />} />
        <Route path="/documents/:id" element={<ForOne page={DocumentPage} me={session} />} />
        <Route path="/documents/:id/result" element={<ForOne page={ResultPage} me={session} />} />
        <Route path="/policies" element={<Policies />} />
        <Route path="/policies/:id" element={<ForOne page={PolicyPage} me={session} />} />
        <Route path="/upload" element={<Upload me={session} />} />
        <Route path="/integrations" element={<Integrations me={session} />} />
        {canSeeHealth(session) && <Route path="/health" element={<Health />} />}
        <Route path="/settings" element={<Settings me={session} />} />
        {canEditLimits(session) && (
          <Route path="/settings/limits" element={<SettingsLimits />} />
        )}
        <Route path="*" element={<Page title="Page not found" />} />
      </Routes>
    </Shell>
  );
}

/** The key starts a fresh page for each document, so nothing typed or shown for one can end up on
 * another. */
function ForOne({ page: One, me }: { page: (props: { id: string; me: Me }) => ReactNode; me: Me }) {
  const { id = "" } = useParams();
  return <One key={id} id={id} me={me} />;
}
