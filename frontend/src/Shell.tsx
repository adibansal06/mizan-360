import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import { canSeeHealth, useLogout, type Me } from "./auth";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Icon, Logo, type IconName } from "./components/icons";
import { ErrorText } from "./components/states";
import { canWork } from "./documents";
import { canConnect } from "./integrations";
import { chooseTheme, foldMenu, useIsFolded, useTheme } from "./look";
import { ROLE } from "./words";

/** The frame around every page once logged in: the menu at the side, or on top on a phone.
 * A page is in the menu only when it exists. */
export function Shell({ me, children }: { me: Me; children: ReactNode }) {
  const logout = useLogout();
  const location = useLocation();
  const isFolded = useIsFolded();
  return (
    <div className="md:flex md:items-start">
      <header className="flex flex-wrap items-center gap-x-2.5 border-b border-line bg-card px-2.5 pt-3 pb-2 md:sticky md:top-0 md:h-screen md:w-60 md:shrink-0 md:flex-col md:flex-nowrap md:items-stretch md:gap-1 md:overflow-y-auto md:border-r md:border-b-0 md:px-3.5 md:py-4.5 folded:w-19 folded:px-3.75">
        <div className="flex items-center gap-2.5 pl-2 text-brand font-bold tracking-tight md:pb-4 folded:flex-col folded:pb-3 folded:pl-0">
          <Logo />
          <span className="folded:hidden">Mizan 360</span>
          <button
            type="button"
            aria-label="Menu"
            aria-expanded={!isFolded}
            title={isFolded ? "Open the menu" : "Fold the menu"}
            onClick={() => foldMenu(!isFolded)}
            className="ml-auto hidden size-11 shrink-0 items-center justify-center rounded-control text-mut hover:bg-bg hover:text-ink md:inline-flex folded:ml-0"
          >
            <Icon name="panel" />
          </button>
        </div>
        <nav
          aria-label="Main"
          className="order-last mt-3 flex w-full flex-wrap md:order-none md:mt-0 md:flex-col md:flex-nowrap md:gap-1"
        >
          <MenuLink to="/" icon="home" isFolded={isFolded}>
            Home
          </MenuLink>
          <MenuLink to="/ask" icon="ask" isFolded={isFolded} short="Ask">
            Ask Mizan
          </MenuLink>
          <MenuLink to="/documents" icon="documents" isFolded={isFolded}>
            Documents
          </MenuLink>
          <MenuLink to="/policies" icon="policies" isFolded={isFolded}>
            Policies
          </MenuLink>
          {canWork(me) && (
            <MenuLink to="/upload" icon="upload" isFolded={isFolded}>
              Upload
            </MenuLink>
          )}
          {canConnect(me) && (
            <MenuLink to="/integrations" icon="integrations" isFolded={isFolded}>
              Integrations
            </MenuLink>
          )}
          {canSeeHealth(me) && (
            <MenuLink to="/health" icon="health" isFolded={isFolded}>
              Health
            </MenuLink>
          )}
          <MenuLink to="/settings" icon="settings" isFolded={isFolded}>
            Settings
          </MenuLink>
        </nav>
        <div className="ml-auto flex items-center gap-2.5 md:mt-auto md:ml-0 md:flex-col md:items-stretch md:gap-1.5 md:pt-4">
          <div className="hidden items-center gap-2.75 border-t border-line px-1.5 pt-4 pb-2 md:flex folded:justify-center folded:px-0">
            <span
              aria-hidden="true"
              className="inline-flex size-9.5 shrink-0 items-center justify-center rounded-full bg-navon text-label font-bold text-navink"
            >
              {initials(me.display_name)}
            </span>
            <div className="min-w-0 folded:sr-only">
              <p className="leading-tight font-semibold break-words">{me.display_name}</p>
              <p className="text-note text-mut">{ROLE[me.role]}</p>
            </div>
          </div>
          <ThemeButton isFolded={isFolded} />
          <button
            type="button"
            title={isFolded ? "Log out" : undefined}
            onClick={() => logout.mutate()}
            disabled={logout.isPending}
            className="flex min-h-11 items-center gap-2.75 rounded-control border border-edge px-3.5 text-note font-semibold hover:bg-bg disabled:opacity-60 md:border-0 md:px-3 md:text-base md:font-medium md:text-nav folded:justify-center folded:px-0"
          >
            <span className="hidden md:inline">
              <Icon name="logout" />
            </span>
            <span className="folded:sr-only">Log out</span>
          </button>
        </div>
      </header>
      <div className="min-w-0 grow">
        <DemoNote />
        {logout.error && (
          <p role="alert" className="bg-redbg px-4 py-2 text-redink">
            You are still logged in. <ErrorText error={logout.error} />
          </p>
        )}
        <main className="mx-auto max-w-306 px-4 pt-5 pb-10 md:px-8 md:pt-7 md:pb-12">
          <ErrorBoundary resetKey={location.key}>{children}</ErrorBoundary>
        </main>
      </div>
    </div>
  );
}

/** Beside the menu and not above it, or the menu's last buttons would start below the window. */
export function DemoNote() {
  return (
    <p className="bg-ambbg px-4 py-1 text-center text-note text-ambink">Synthetic demo data</p>
  );
}

/** "Asha Clerk" becomes "AC". Only decoration beside the name. */
export const initials = (name: string) =>
  name
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word.charAt(0).toUpperCase())
    .join("");

/** `short`: on a phone, where a screen reader still says the whole name. */
function MenuLink(props: {
  to: string;
  icon: IconName;
  isFolded: boolean;
  short?: string;
  children: string;
}) {
  const { short, children } = props;
  return (
    <NavLink
      to={props.to}
      end={props.to === "/"}
      title={props.isFolded ? props.children : undefined}
      className="flex min-h-13.5 flex-[1_1_auto] flex-col items-center justify-center gap-0.75 rounded-control px-0.5 py-1.5 text-menu font-medium text-nav hover:bg-bg aria-[current=page]:bg-navon aria-[current=page]:font-semibold aria-[current=page]:text-navink md:min-h-11 md:flex-none md:flex-row md:justify-start md:gap-2.75 md:px-3 md:py-0 md:text-base folded:justify-center folded:px-0"
    >
      <Icon name={props.icon} />
      <span className={`folded:sr-only ${short ? "max-md:sr-only" : ""}`}>{children}</span>
      {short && (
        <span aria-hidden="true" className="md:hidden">
          {short}
        </span>
      )}
    </NavLink>
  );
}

/** Names the theme that a click gives. On a phone only its icon shows. */
export function ThemeButton({ isFolded = false }: { isFolded?: boolean }) {
  const other = useTheme().shown === "dark" ? "light" : "dark";
  const name = other === "dark" ? "Dark theme" : "Light theme";
  return (
    <button
      type="button"
      title={isFolded ? name : undefined}
      onClick={() => chooseTheme(other)}
      className="inline-flex min-h-11 min-w-11 items-center justify-center gap-2.75 rounded-control border border-edge bg-card px-3 text-note font-semibold hover:bg-bg md:justify-start folded:justify-center folded:px-0"
    >
      <Icon name={other} />
      <span className="max-md:sr-only folded:sr-only">{name}</span>
    </button>
  );
}
