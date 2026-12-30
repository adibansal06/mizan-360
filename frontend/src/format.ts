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
