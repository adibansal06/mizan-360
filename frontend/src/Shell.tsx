import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import { useLogout, type Me } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ErrorText } from "./components/states";

/** The frame around every page once logged in. Pages join the menu when they exist. */
export function Shell({ me, children }: { me: Me; children: ReactNode }) {
  const logout = useLogout();
  const location = useLocation();
  return (
    <>
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b border-slate-300 bg-white px-4 py-3">
        <span className="font-semibold">Mizan 360</span>
        <nav aria-label="Main">
          <NavLink to="/" end className="underline-offset-4 aria-[current=page]:underline">
            Home
          </NavLink>
        </nav>
        <span className="ml-auto">{me.display_name}</span>
        <button
          onClick={() => logout.mutate()}
          disabled={logout.isPending}
          className="rounded border border-slate-400 px-3 py-1 hover:bg-slate-100 disabled:opacity-60"
        >
          Log out
        </button>
      </header>
      {logout.error && (
        <p role="alert" className="bg-red-50 px-4 py-2 text-red-800">
          You are still logged in. <ErrorText error={logout.error} />
        </p>
      )}
      <main className="mx-auto max-w-5xl px-4 py-8">
        <ErrorBoundary resetKey={location.key}>{children}</ErrorBoundary>
      </main>
    </>
  );
}
