import type { components } from "./api/schema";
import { fieldWords } from "./words";

/** The API sends amounts as text, and they stay text here. A JavaScript number would lose digits of
 * a large amount, so nothing in this file, or anywhere else, turns one into a number. */

function group(text: string, decimals: number) {
  const parts = /^(-?)0*(\d+?)(?:\.(\d*?)0*)?$/.exec(text);
  if (!parts) return null;
  const [, sign = "", whole = "", part = ""] = parts;
  const pairs = whole.slice(0, -3).replace(/\B(?=(\d\d)+$)/g, ",");
  const fraction = part.padEnd(decimals, "0");
  return {
    sign,
    digits: (pairs && `${pairs},`) + whole.slice(-3) + (fraction && `.${fraction}`),
  };
}

/** With Indian grouping, at least two decimals, and none dropped: ₹12,34,567.50 */
export function money(text: string, currency: string | null) {
  const amount = group(text, 2);
  if (!amount) return text;
  const mark = currency === "INR" ? "₹" : currency ? `${currency} ` : "";
  return amount.sign + mark + amount.digits;
}

const TYPED = [
  /^\d+(\.\d\d?)?$/,
  /^[1-9]\d?(,\d\d)*,\d{3}(\.\d\d?)?$/, // Indian: 1,23,456.50
  /^[1-9]\d{0,2}(,\d{3})+(\.\d\d?)?$/, // international: 123,456.50
];

/** An amount that a person typed, as the API takes it: without commas. Null if a comma or point
 * stands where it shouldn't, because then it isn't certain which amount is meant. */
export function typedAmount(text: string) {
  const typed = text.trim();
  const amount = typed.replaceAll(",", "");
  return TYPED.some((form) => form.test(typed)) && /^\d{1,15}(\.|$)/.test(amount) ? amount : null;
}

export function quantity(text: string) {
  const amount = group(text, 0);
  return amount ? amount.sign + amount.digits : text;
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

/** A date printed on a document: 2026-09-05. It has no time zone, so it never becomes a Date. */
export function day(text: string) {
  const parts = /^(\d{4})-(\d\d)-0?(\d+)$/.exec(text);
  const month = MONTHS.find((_, n) => String(n + 1).padStart(2, "0") === parts?.[2]);
  return parts && month ? `${parts[3]} ${month} ${parts[1]}` : text;
}

const INDIA = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "Asia/Kolkata",
});

/** When something happened in Mizan. */
export const moment = (text: string) => INDIA.format(new Date(text));

const DAY_IN_INDIA = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }); // 2026-12-30
const TODAY = new Intl.DateTimeFormat("en-GB", {
  weekday: "long",
  day: "numeric",
  month: "long",
  timeZone: "Asia/Kolkata",
});

/** Wednesday, 30 December */
export const today = () =>
  TODAY.formatToParts(new Date())
    .map(({ type, value }) => (type === "literal" ? " " : value))
    .join("")
    .replace(" ", ", ");

/** The day in India: 24 Dec, and with its year if that isn't this one. */
export function shortDay(text: string) {
  const [year] = DAY_IN_INDIA.format(new Date()).split("-");
  const shown = day(DAY_IN_INDIA.format(new Date(text)));
  return shown.endsWith(` ${year}`) ? shown.slice(0, -5) : shown;
}

/** How many midnights in India ago. */
export function age(text: string) {
  const midnight = (date: Date) => Date.parse(DAY_IN_INDIA.format(date));
  const days = Math.round((midnight(new Date()) - midnight(new Date(text))) / 86_400_000);
  return days < 1 ? "Today" : days === 1 ? "1 day" : `${days} days`;
}

const CLOCK = new Intl.DateTimeFormat("en-IN", { timeStyle: "short", timeZone: "Asia/Kolkata" });
/** 7:40 pm */
export const clock = (text: string) => CLOCK.format(new Date(text));

/** Today, 4:12 pm, or 24 Dec, 4:12 pm. */
export const recently = (text: string) => {
  const day = age(text) === "Today" ? "Today" : shortDay(text);
  return `${day}, ${clock(text)}`;
};

/** In the largest whole unit: 4 seconds, 2 minutes, 3 hours, 5 days. */
export function seconds(all: number) {
  const units = [
    [86_400, "day"],
    [3600, "hour"],
    [60, "minute"],
  ] as const;
  const [size, unit] = units.find(([size]) => all >= size) ?? [1, "second"];
  const n = Math.max(0, Math.floor(all / size));
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}
export const duration = (from: string, to: string) =>
  seconds((Date.parse(to) - Date.parse(from)) / 1000);

/** To the cent, and never "$0.00" for something that did cost: $0.17, Under $0.01. */
export function dollars(text: string) {
  const parts = /^(\d+)(?:\.(\d*))?$/.exec(text);
  if (!parts) return `$${text}`;
  const part = (parts[2] ?? "").padEnd(3, "0");
  const isAnything = /[1-9]/.test(text);
  if (isAnything && BigInt(parts[1]! + part.slice(0, 2)) === 0n) return "Under $0.01";
  const cents = BigInt(parts[1]! + part.slice(0, 2)) + (part[2]! >= "5" ? 1n : 0n);
  const shown = String(cents).padStart(3, "0");
  return `$${shown.slice(0, -2)}.${shown.slice(-2)}`;
}

type Shown = Pick<components["schemas"]["ValueOut"], "value" | "raw_text"> &
  Partial<Pick<components["schemas"]["ValueOut"], "correction">>;

/** Our reading of it, or else exactly what is printed. */
export function shownAs(
  name: string,
  { value, raw_text, correction }: Shown,
  currency: string | null,
) {
  // Once a person has settled it, what was read is only history.
  if (value === null) return (correction ? null : raw_text) ?? "—";
  switch (fieldWords(name).kind) {
    case "money":
      return money(value, currency);
    case "quantity":
      return quantity(value);
    case "rate":
      return `${value}%`;
    case "date":
      return day(value);
    case "printed":
      return (correction?.action === "correct" ? null : raw_text) ?? value;
    default:
      return value;
  }
}
