import { Navigate, Route, Routes, useLocation, type Location } from "react-router";
import { useSession } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ErrorState, Loading } from "./components/states";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { Shell } from "./Shell";

export function App() {
  const location = useLocation();
  return (
    <>
      <p className="bg-amber-100 px-4 py-1 text-center text-sm text-amber-950">
        Synthetic demo data
      </p>
      <ErrorBoundary resetKey={location.key}>
        <Pages />
      </ErrorBoundary>
    </>
  );
}

function Pages() {
  const { data: session, error, isPending, refetch } = useSession();
  const location = useLocation();

  if (isPending) return <Loading />;
  if (session === undefined) {
    return (
      <main>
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
        <Route path="*" element={<h1 className="text-2xl font-semibold">Page not found</h1>} />
      </Routes>
    </Shell>
  );
}
