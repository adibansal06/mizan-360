import type { FormEvent } from "react";
import { useLogin } from "../auth";
import { ErrorText } from "../components/states";
import { Button, Card, INPUT } from "../components/ui";
import { Logo } from "../components/icons";
import { useTitle } from "../look";
import { DemoNote, ThemeButton } from "../Shell";

export function Login({ expired }: { expired: boolean }) {
  const login = useLogin();
  useTitle("Log in");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate({
      username: form.get("username") as string,
      password: form.get("password") as string,
    });
  }

  return (
    <>
      <DemoNote />
      <main className="mx-auto max-w-md px-4 pt-6 pb-10 md:pt-20">
        <div className="mb-5 flex items-center justify-between">
          <h1 className="flex items-center gap-2.5">
            <Logo />
            Mizan 360
          </h1>
          <ThemeButton />
        </div>
        <Card title={expired ? "Please log in again" : "Log in to continue"}>
          <form onSubmit={submit} className="space-y-4">
            <label className="block">
              Username
              <input name="username" autoComplete="username" required autoFocus className={INPUT} />
            </label>
            <label className="block">
              Password
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                required
                className={INPUT}
              />
            </label>
            {login.error && (
              <p role="alert" className="rounded-control bg-redbg px-3 py-2 text-redink">
                <ErrorText error={login.error} />
              </p>
            )}
            <Button type="submit" look="main" wide disabled={login.isPending}>
              {login.isPending ? "Logging in…" : "Log in"}
            </Button>
          </form>
        </Card>
      </main>
    </>
  );
}
