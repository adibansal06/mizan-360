/** The shared parts of every screen (PRD §3c). */
import {
  Children,
  createContext,
  useContext,
  type ComponentProps,
  type ReactNode,
  type Ref,
} from "react";
import { Link } from "react-router";
import { useTitle } from "../look";

const BASE =
  "inline-flex min-h-11 items-center justify-center rounded-control border px-4.5 py-1.5 text-center text-note font-semibold no-underline disabled:opacity-60";
const LOOKS = {
  main: `${BASE} border-pri bg-pri text-on enabled:hover:brightness-110`, // at most one per screen
  plain: `${BASE} border-edge bg-card text-ink enabled:hover:bg-hov`,
  small: `${BASE} border-edge bg-card px-3.5 text-ink enabled:hover:bg-hov`,
  danger: `${BASE} border-redbd bg-card text-redink enabled:hover:bg-redbg`,
  chosen: `${BASE} border-sel bg-sel text-selink`,
};
type Look = { look?: keyof typeof LOOKS; wide?: boolean };
const lookOf = ({ look = "plain", wide }: Look) => LOOKS[look] + (wide ? " w-full" : "");

export function Button({ look, wide, ...rest }: Look & ComponentProps<"button">) {
  return <button type="button" {...rest} className={lookOf({ look, wide })} />;
}

export function ButtonLink({ look, wide, ...rest }: Look & ComponentProps<typeof Link>) {
  return <Link {...rest} className={lookOf({ look, wide })} />;
}

export const INPUT =
  "mt-1.5 block w-full min-h-11 rounded-control border border-field bg-card px-3 py-2 text-base font-normal text-ink disabled:opacity-60";
export const LINK = "text-link underline";
/** Smaller and quieter: a hint, a date, a source. */
export const NOTE = "text-note font-normal text-mut";
/** Under a field, inside its label. */
export const HINT = `mt-1 block ${NOTE}`;
/** A list whose rows are parted by lines. */
export const ROWS = "divide-y divide-line2";

/** `tab` names the page in the browser's tab, when the title isn't plain text. */
export function Page(props: {
  title: ReactNode;
  tab?: string;
  above?: ReactNode;
  below?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  const { title, above, below, actions } = props;
  useTitle(props.tab ?? (typeof title === "string" ? title : "Mizan"));
  return (
    <div className="space-y-5.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          {above && <p className={NOTE}>{above}</p>}
          <h1 className="break-words">{title}</h1>
          {below && <p className={`mt-1 ${NOTE}`}>{below}</p>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {props.children}
    </div>
  );
}

/** `aside` stands at the right of the heading. */
export function Card(props: {
  ref?: Ref<HTMLElement>;
  id?: string;
  title?: string;
  aside?: ReactNode;
  children: ReactNode;
}) {
  const { ref, id, title, aside, children } = props;
  return (
    <section ref={ref} id={id} tabIndex={id ? -1 : undefined} className="min-w-0 rounded-card border border-line bg-card p-5 shadow-xs">
      {title && (
        <div className="mb-3 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          <h2 className="min-w-0 break-words">{title}</h2>
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

const TONES = {
  green: "bg-grnbg text-grnink",
  red: "bg-redbg text-redink",
  amber: "bg-ambbg text-ambink",
  grey: "bg-grybg text-gryink",
  blue: "bg-navon text-navink",
  done: "bg-grnink text-card", // only for what a person has cleared or approved
};
export type Tone = keyof typeof TONES;

/** Always with words, so colour is never the only signal. */
export function Badge({ label, tone }: { label: string; tone: Tone }) {
  return (
    <span className={`inline-block rounded-full px-2.75 py-0.75 text-label font-semibold ${TONES[tone]}`}>
      {label}
    </span>
  );
}

export function Notice({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <div className={`space-y-2 rounded-box px-4 py-3 ${TONES[tone]}`}>{children}</div>;
}

/** One sentence stays a sentence. More than one is a real list. */
export function Points({ items }: { items: string[] }) {
  if (items.length < 2) return <p className="break-words">{items[0]}</p>;
  return (
    <ul className="list-disc space-y-1 pl-5">
      {items.map((item) => (
        <li key={item} className="break-words">
          {item}
        </li>
      ))}
    </ul>
  );
}

/** What went wrong with the person's last click. */
export function Problem({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="text-redink">
      {children}
    </p>
  );
}

// ---- Tables ----

export type Column = string | { label: string; number?: boolean; width?: string };
type Place = { label: string; number: boolean; isFirst: boolean; stacks: boolean };
const Columns = createContext<{ columns: Exclude<Column, string>[]; stacks: boolean }>({
  columns: [],
  stacks: false,
});
const PlaceInRow = createContext<Place>({ label: "", number: false, isFirst: false, stacks: false });

const PARTED = "border-t border-line2 first:border-t-0";

/** With more than three columns it becomes a list of rows on a phone, from the same markup. The
 * roles are written out, because a browser forgets them when a table isn't shown as one. */
export function Table(props: { label: string; columns: Column[]; children: ReactNode }) {
  const columns = props.columns.map((each) => (typeof each === "string" ? { label: each } : each));
  const stacks = columns.length > 3;
  return (
    <div className="-mx-5 overflow-x-auto" tabIndex={0} role="region" aria-label={props.label}>
      <table role="table" className={`w-full text-left ${stacks ? "max-md:block" : ""}`}>
        <thead
          role="rowgroup"
          className={`border-b border-line text-label text-mut ${stacks ? "max-md:sr-only" : ""}`}
        >
          <tr role="row">
            {columns.map(({ label, number, width }) => (
              <th
                key={label}
                role="columnheader"
                scope="col"
                style={{ width }}
                className={`px-3 py-2 font-medium whitespace-nowrap first:pl-5 last:pr-5 ${number ? "text-right" : ""}`}
              >
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody role="rowgroup" className={stacks ? "max-md:block" : ""}>
          <Columns value={{ columns, stacks }}>{props.children}</Columns>
        </tbody>
      </table>
    </div>
  );
}

/** One `Td` for each column. The first names the row. */
export function Row({ isLink, children }: { isLink?: boolean; children: ReactNode }) {
  const { columns, stacks } = useContext(Columns);
  const stacked = stacks
    ? "max-md:grid max-md:grid-cols-[minmax(0,1fr)_auto] max-md:gap-x-3 max-md:gap-y-1 max-md:px-5 max-md:py-3.5"
    : "";
  return (
    <tr role="row" className={`${PARTED} ${stacked} ${isLink ? "relative hover:bg-hov" : ""}`}>
      {Children.toArray(children).map((cell, n) => (
        <PlaceInRow
          key={n}
          value={{
            label: columns[n]?.label ?? "",
            number: columns[n]?.number ?? false,
            isFirst: n === 0,
            stacks,
          }}
        >
          {cell}
        </PlaceInRow>
      ))}
    </tr>
  );
}

/** Under a row, over its whole width. */
export function WideRow({ children }: { children: ReactNode }) {
  const { columns, stacks } = useContext(Columns);
  return (
    <tr role="row" className={stacks ? "max-md:block" : ""}>
      <td role="cell" colSpan={columns.length} className={`px-5 pb-3 ${stacks ? "max-md:block" : ""}`}>
        {children}
      </td>
    </tr>
  );
}

/** Where a cell stands in the row of a phone. Without one, it has a line of its own with the
 * column's name before it. */
const ON_PHONE = {
  start: "max-md:order-1", // the first line, at the left
  top: "max-md:order-1 max-md:col-span-2", // the whole first line
  end: "max-md:order-2 max-md:text-right max-md:font-semibold", // and at the right
  below: "max-md:order-3 max-md:col-span-2 max-md:text-left max-md:text-note max-md:text-mut",
  last: "max-md:order-5 max-md:text-note",
  lastEnd: "max-md:order-6 max-md:text-right max-md:text-note max-md:text-mut",
  whole: "max-md:order-5 max-md:col-span-2 max-md:text-note",
  hidden: "max-md:hidden",
  named:
    "max-md:order-4 max-md:col-span-2 max-md:flex max-md:justify-between max-md:gap-3 max-md:text-right max-md:before:text-left max-md:before:text-note max-md:before:text-mut max-md:before:content-[attr(data-label)]",
};

export function Td({ phone, children }: { phone?: keyof typeof ON_PHONE; children?: ReactNode }) {
  const { label, number, isFirst, stacks } = useContext(PlaceInRow);
  const place = phone ?? (isFirst ? "start" : "named");
  const stacked = stacks ? ON_PHONE[place] : "";
  const full = stacks && isFirst && !phone ? "max-md:col-span-2" : "";
  const edges = stacks
    ? "md:px-3 md:py-3.25 md:first:pl-5 md:last:pr-5"
    : "px-3 py-3.25 first:pl-5 last:pr-5";
  const look = `align-top ${edges} ${number ? "text-right whitespace-nowrap" : ""} ${stacked} ${full}`;
  if (isFirst) {
    return (
      <th role="rowheader" scope="row" className={`text-left font-medium ${look}`}>
        {children}
      </th>
    );
  }
  return (
    <td role="cell" data-label={label} className={look}>
      <div className="min-w-0">{children}</div>
    </td>
  );
}
