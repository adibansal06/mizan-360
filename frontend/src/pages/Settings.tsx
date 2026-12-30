/** Settings: the person's own account, and a tab with the matching limits. */
import { useState, type FormEvent } from "react";
import { NavLink } from "react-router";
import { ApiError } from "../api/client";
import { useChangePassword, useLogout, type Me } from "../auth";
import { ErrorText } from "../components/states";
import { Badge, Button, Card, HINT, INPUT, Notice, NOTE, Page, Problem } from "../components/ui";
import { canEditLimits } from "../limits";
import { chooseTheme, useTheme, type Theme } from "../look";
import { ROLE } from "../words";
import { MatchingLimits } from "./Limits";

export function Settings({ me }: { me: Me }) {
  return (
    <Page title="Settings">
      {canEditLimits(me) && <Tabs />}
      <div className="grid items-start gap-5.5 md:grid-cols-2">
        <ChangePassword me={me} />
        <div className="space-y-5.5">
          <Appearance />
          <Account me={me} />
        </div>
      </div>
    </Page>
  );
}

export function SettingsLimits() {
  return (
    <Page title="Settings" tab="Matching limits">
      <Tabs />
      <MatchingLimits />
    </Page>
  );
}

const TAB =
  "inline-flex min-h-11 items-center rounded-control border border-line bg-card px-4 font-semibold text-mut hover:bg-hov aria-[current=page]:border-navon aria-[current=page]:bg-navon aria-[current=page]:text-navink";

function Tabs() {
  return (
    <nav aria-label="Settings" className="flex flex-wrap gap-2">
      <NavLink to="/settings" end className={TAB}>
        Your account
      </NavLink>
      <NavLink to="/settings/limits" className={TAB}>
        Matching limits
      </NavLink>
    </nav>
  );
}

const WHY_NOT: Record<string, string> = {
  same_as_now: "The new password is the same as the present one.",
  is_the_username: "The new password can't be your username.",
  string_too_short: "The new password needs at least 12 characters.",
};
const SHARED = "These demo accounts are shared, so their password can't be changed here.";

function ChangePassword({ me }: { me: Me }) {
  const change = useChangePassword();
  const [isShown, setShown] = useState(false);
  const [problem, setProblem] = useState("");
  if (!me.can_change_password) {
    return (
      <Card title="Change password">
        <p>{SHARED}</p>
      </Card>
    );
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const typed = (name: string) => new FormData(form).get(name) as string;
    const wrong =
      [...typed("new")].length < 12
        ? WHY_NOT.string_too_short!
        : typed("new") !== typed("again")
          ? "The two new passwords aren't the same."
          : "";
    setProblem(wrong);
    change.reset();
    if (wrong) return;
    change.mutate(
      { current_password: typed("now"), new_password: typed("new") },
      { onSuccess: () => form.reset() },
    );
  }
  const details = change.error instanceof ApiError ? change.error.details : null;
  const reason = details?.map(({ problem }) => WHY_NOT[problem]).find(Boolean);
  const field = (label: string, name: string, autoComplete: string, hint?: string) => (
    <div>
      <label className="block">
        {label}
        <input
          name={name}
          type={isShown ? "text" : "password"}
          autoComplete={autoComplete}
          autoCapitalize="none"
          spellCheck={false}
          required
          maxLength={200}
          aria-describedby={hint && `${name}-hint`}
          className={INPUT}
        />
      </label>
      {hint && (
        <p id={`${name}-hint`} className={HINT}>
          {hint}
        </p>
      )}
    </div>
  );
  return (
    <Card title="Change password">
      <form onSubmit={submit} className="space-y-4">
        {/* So that a password manager knows whose password this is. */}
        <input type="text" name="username" autoComplete="username" value={me.username} readOnly hidden />
        {field("Password now", "now", "current-password")}
        {field("New password", "new", "new-password", "At least 12 characters. A short sentence is easy to remember.")}
        {field("New password again", "again", "new-password")}
        <label>
          <input
            type="checkbox"
            checked={isShown}
            onChange={(event) => setShown(event.target.checked)}
          />
          Show the passwords
        </label>
        {(problem || change.error) && (
          <Problem>{problem || reason || <ErrorText error={change.error!} />}</Problem>
        )}
        <div role="status">
          {change.isSuccess && (
            <Notice tone="green">
              <p>Your password is changed. Every other device is logged out.</p>
            </Notice>
          )}
        </div>
        <Button type="submit" look="main" wide disabled={change.isPending}>
          Change password
        </Button>
        <p className={NOTE}>You stay logged in here. Every other device is logged out.</p>
      </form>
    </Card>
  );
}

const THEMES = { light: "Light", dark: "Dark" } as const;

function Appearance() {
  const { shown, chosen } = useTheme();
  return (
    <Card title="Appearance">
      <p className={`-mt-2 mb-3 ${NOTE}`}>Saved on this device.</p>
      <div className="grid grid-cols-2 gap-3">
        {(Object.keys(THEMES) as Theme[]).map((theme) => (
          <button
            key={theme}
            type="button"
            aria-pressed={shown === theme}
            aria-label={THEMES[theme]}
            onClick={() => chooseTheme(theme)}
            className="rounded-box border-2 border-line p-3 text-left hover:bg-hov aria-pressed:border-pri"
          >
            <Preview theme={theme} />
            <span className="mt-2.5 flex min-h-7 flex-wrap items-center justify-between gap-1 font-semibold">
              {THEMES[theme]}
              {shown === theme && <Badge label="In use" tone="blue" />}
            </span>
          </button>
        ))}
      </div>
      <label className="mt-3">
        <input
          type="checkbox"
          checked={chosen === "device"}
          onChange={(event) => chooseTheme(event.target.checked ? "device" : shown)}
        />
        Follow this device's own setting
      </label>
    </Card>
  );
}

/** A small Mizan in that theme's own colours. */
function Preview({ theme }: { theme: Theme }) {
  return (
    <span
      aria-hidden="true"
      data-theme={theme}
      className="flex h-18.5 gap-1.5 rounded-control border border-edge bg-bg p-2"
    >
      <span className="w-1/4 rounded-sm bg-card" />
      <span className="flex grow flex-col gap-1.5">
        <span className="h-2 w-3/5 rounded-xs bg-ink" />
        <span className="grow rounded-xs bg-card" />
        <span className="h-2 w-1/3 rounded-xs bg-pri" />
      </span>
    </span>
  );
}

function Account({ me }: { me: Me }) {
  const logout = useLogout();
  const rows = [
    ["Name", me.display_name],
    ["Username", me.username],
    ["Role", ROLE[me.role]],
  ];
  return (
    <Card title="Your account">
      <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-5 gap-y-2">
        {rows.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className={NOTE}>{name}</dt>
            <dd className="min-w-0 break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <Button disabled={logout.isPending} onClick={() => logout.mutate()}>
        Log out
      </Button>
      {logout.error && (
        <Problem>
          You are still logged in. <ErrorText error={logout.error} />
        </Problem>
      )}
    </Card>
  );
}
