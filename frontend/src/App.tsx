import { Navigate, Route, Routes, useLocation } from "react-router";
import { useMe } from "./auth";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { Shell } from "./Shell";

export function App() {
  return (
    <>
      <p className="bg-amber-100 px-4 py-1 text-center text-sm text-amber-950">
        Synthetic demo data
      </p>
      <Pages />
    </>
  );
}

function Pages() {
  const { data: me, error, isPending, isFetching, refetch } = useMe();
  const location = useLocation();

  if (isPending) return <p role="status" className="p-8 text-center">Loading…</p>;
  if (me === undefined) {
    return (
      <main className="p-8 text-center">
        <p role="alert">{error?.message}</p>
        <button
          onClick={() => void refetch()}
          disabled={isFetching}
          className="mt-4 rounded border border-slate-400 px-3 py-1 disabled:opacity-60"
        >
          Try again
        </button>
      </main>
    );
  }
  if (me === null) {
    // Remember the page they asked for, and return there after login.
    if (location.pathname !== "/login") {
      return <Navigate to="/login" replace state={{ from: location.pathname }} />;
    }
    return <Login />;
  }
  if (location.pathname === "/login") {
    const from = (location.state as { from?: string } | null)?.from;
    return <Navigate to={from ?? "/"} replace />;
  }
  return (
    <Shell me={me}>
      <Routes>
        <Route path="/" element={<Home me={me} />} />
        <Route path="*" element={<h1 className="text-2xl font-semibold">Page not found</h1>} />
      </Routes>
    </Shell>
  );
}
