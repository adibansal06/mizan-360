import type { FormEvent } from "react";
import { useLogin } from "../auth";
import { ErrorText } from "../components/states";

const INPUT = "mt-1 block w-full rounded border border-slate-400 bg-white px-3 py-2";

export function Login({ expired }: { expired: boolean }) {
  const login = useLogin();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate({
      username: form.get("username") as string,
      password: form.get("password") as string,
    });
  }

  return (
    <main className="mx-auto mt-24 max-w-sm px-4">
      <h1 className="text-2xl font-semibold">Mizan 360</h1>
      <p className="mt-1 text-slate-600">
        {expired ? "Please log in again" : "Log in to continue"}
      </p>
      <form onSubmit={submit} className="mt-6 space-y-4">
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
          <p role="alert" className="rounded bg-red-50 px-3 py-2 text-red-800">
            <ErrorText error={login.error} />
          </p>
        )}
        <button
          disabled={login.isPending}
          className="w-full rounded bg-slate-900 px-3 py-2 text-white hover:bg-slate-700 disabled:opacity-60"
        >
          {login.isPending ? "Logging in…" : "Log in"}
        </button>
      </form>
    </main>
  );
}
