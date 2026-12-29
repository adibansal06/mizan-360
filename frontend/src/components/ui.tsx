/** The shared parts of every screen (PRD §3c). */
import type { ComponentProps, ReactNode } from "react";
import { Link } from "react-router";

const BASE = "inline-block rounded-md px-4 py-2 text-center font-medium disabled:opacity-60";
const LOOKS = {
  main: `${BASE} bg-blue-700 text-white enabled:hover:bg-blue-800`, // at most one per screen
  plain: `${BASE} border border-slate-300 bg-white enabled:hover:bg-slate-100`,
  small: "rounded-md border border-slate-400 bg-white px-3 py-1.5 text-sm font-medium enabled:hover:bg-slate-100 disabled:opacity-60",
  danger: `${BASE} border border-red-300 bg-white text-red-800 enabled:hover:bg-red-50`,
};
type Look = { look?: keyof typeof LOOKS };

export function Button({ look = "plain", ...rest }: Look & ComponentProps<"button">) {
  return <button type="button" {...rest} className={LOOKS[look]} />;
}

export function ButtonLink({ look = "plain", ...rest }: Look & ComponentProps<typeof Link>) {
  return <Link {...rest} className={LOOKS[look]} />;
}

export const INPUT = "mt-1 block w-full rounded-md border border-slate-400 bg-white px-3 py-2";
export const LINK = "text-blue-700 underline underline-offset-2 hover:text-blue-900";

export function Page({
  title,
  actions,
  children,
}: {
  title: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h1 className="min-w-0 text-2xl font-semibold break-words">{title}</h1>
        <div className="flex flex-wrap gap-2">{actions}</div>
      </div>
      <div className="space-y-4">{children}</div>
    </>
  );
}

export function Card({ id, title, children }: { id?: string; title?: string; children: ReactNode }) {
  return (
    <section id={id} className="min-w-0 rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      {title && <h2 className="mb-3 text-lg font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

const TONES = {
  green: "bg-green-100 text-green-900",
  red: "bg-red-100 text-red-900",
  amber: "bg-amber-100 text-amber-950",
  grey: "bg-slate-200 text-slate-800",
  blue: "bg-blue-100 text-blue-900",
  done: "bg-green-800 text-white", // only for what a person has cleared or approved
};
export type Tone = keyof typeof TONES;

/** Always with words, so colour is never the only signal. */
export function Badge({ label, tone }: { label: string; tone: Tone }) {
  return (
    <span className={`inline-block rounded-full px-2.5 py-0.5 text-sm font-medium ${TONES[tone]}`}>
      {label}
    </span>
  );
}

export function Notice({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <div className={`space-y-2 rounded-lg px-4 py-3 ${TONES[tone]}`}>{children}</div>;
}

/** Scrolls sideways inside its card when the screen is narrow. */
export function Table({ label, head, children }: { label: string; head: ReactNode; children: ReactNode }) {
  return (
    <div className="-mx-4 overflow-x-auto" tabIndex={0} role="region" aria-label={label}>
      <table className="w-full text-left">
        <thead className="border-b border-slate-300 text-sm text-slate-600">
          <tr>{head}</tr>
        </thead>
        <tbody className="divide-y divide-slate-200">{children}</tbody>
      </table>
    </div>
  );
}

type CellProps = { number?: boolean; children?: ReactNode };
const align = (number?: boolean) => (number ? "text-right whitespace-nowrap tabular-nums" : "");

export function Th({ number, children }: CellProps) {
  return <th className={`px-4 py-2 font-medium ${align(number)}`}>{children}</th>;
}

export function Td({ number, children }: CellProps) {
  return <td className={`px-4 py-3 align-top ${align(number)}`}>{children}</td>;
}
