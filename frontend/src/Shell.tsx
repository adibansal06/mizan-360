import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import { useLogout, type Me } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ErrorText } from "./components/states";
import { Button } from "./components/ui";
import { canWork } from "./documents";
import { canConnect } from "./integrations";
import { ROLE } from "./words";

/** The frame around every page once logged in: the menu on the left, or on top on a phone.
 * A page is in the menu only when it exists. */
export function Shell({ me, children }: { me: Me; children: ReactNode }) {
  const logout = useLogout();
  const location = useLocation();
  return (
    <div className="md:flex md:min-h-screen">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-slate-200 bg-white px-4 py-3 md:w-56 md:shrink-0 md:flex-col md:flex-nowrap md:items-stretch md:border-r md:border-b-0 md:py-6">
        <span className="text-lg font-semibold md:mb-4">Mizan 360</span>
        <nav aria-label="Main" className="order-last flex w-full gap-1 md:order-none md:flex-col">
          <MenuLink to="/">Home</MenuLink>
          <MenuLink to="/documents">Documents</MenuLink>
          <MenuLink to="/policies">Policies</MenuLink>
          {canWork(me) && <MenuLink to="/upload">Upload</MenuLink>}
          {canConnect(me) && <MenuLink to="/integrations">Integrations</MenuLink>}
        </nav>
        <div className="ml-auto flex items-center gap-3 md:mt-6 md:ml-0 md:flex-col md:items-stretch md:border-t md:border-slate-200 md:pt-4">
          <p>
            <span className="block">{me.display_name}</span>
            <span className="hidden text-sm text-slate-600 md:block">{ROLE[me.role]}</span>
          </p>
          <Button onClick={() => logout.mutate()} disabled={logout.isPending}>
            Log out
          </Button>
        </div>
      </header>
      <div className="min-w-0 grow">
        {logout.error && (
          <p role="alert" className="bg-red-50 px-4 py-2 text-red-800">
            You are still logged in. <ErrorText error={logout.error} />
          </p>
        )}
        <main className="mx-auto max-w-6xl px-4 py-6">
          <ErrorBoundary resetKey={location.key}>{children}</ErrorBoundary>
        </main>
      </div>
    </div>
  );
}

function MenuLink({ to, children }: { to: string; children: string }) {
  return (
    <NavLink
      to={to}
      end={to === "/"}
      className="rounded-md px-3 py-2 hover:bg-slate-100 aria-[current=page]:bg-blue-100 aria-[current=page]:font-medium aria-[current=page]:text-blue-900"
    >
      {children}
    </NavLink>
  );
}
