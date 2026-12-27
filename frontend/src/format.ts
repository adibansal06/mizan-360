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
