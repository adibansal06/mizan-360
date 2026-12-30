/** The matching limits: what the API says, and the same rules for what may be typed. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap } from "./api/client";
import type { components } from "./api/schema";
import type { Me } from "./auth";
import { money, quantity } from "./format";

type Schemas = components["schemas"];
export type Limits = Schemas["Limits"];
export type Name = keyof Limits;

/** What the server allows too. Here it only decides what to show. */
export const canEditLimits = (me: Me) => me.role !== "clerk";

const LIMITS = ["limits"];

export function useLimits() {
  return useQuery({
    queryKey: LIMITS,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/limits", { signal })),
  });
}

export function useSaveLimits() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Schemas["LimitsIn"]) => unwrap(api.POST("/api/v1/limits", { body })),
    onSettled: () => {
      // Every open invoice is being checked again, so nothing older counts.
      void client.invalidateQueries({ queryKey: LIMITS });
      void client.invalidateQueries({ queryKey: ["documents"] });
      void client.invalidateQueries({ queryKey: ["document"] });
    },
    gcTime: 0,
  });
}

type Rule = { label: string; decimals: number; highest?: bigint; show: (value: string) => string };
const percent = (value: string) => `${quantity(value)}%`;
const rupees = (value: string) => money(value, "INR");

export const RULES: Record<Name, Rule> = {
  price_pct: { label: "Price, difference in percent", decimals: 2, highest: 10n, show: percent },
  price_abs: { label: "Price, difference for each unit", decimals: 2, show: rupees },
  qty_tol: { label: "Units billed above accepted", decimals: 4, show: quantity },
  line_abs: { label: "Rounding on one line", decimals: 2, highest: 10n, show: rupees },
  total_abs: { label: "Rounding on the total", decimals: 2, highest: 10n, show: rupees },
  dup_amount_pct: { label: "Duplicates, amounts within", decimals: 2, highest: 10n, show: percent },
  dup_days: { label: "Duplicates, dates within", decimals: 0, highest: 365n, show: (n) => `${n} days` },
};
export const NAMES = Object.keys(RULES) as Name[];

/** What is wrong with a typed value, or null. Text all the way: never a JavaScript number. */
export function wrongWith(name: Name, typed: string): string | null {
  const { decimals, highest } = RULES[name];
  const parts = /^(\d{1,9})(?:\.(\d+))?$/.exec(typed.trim());
  if (!parts) return "Write a number in figures, 0 or more.";
  const part = (parts[2] ?? "").replace(/0+$/, "");
  if (part.length > decimals) {
    return decimals ? `Use at most ${decimals} decimals.` : "Write a whole number.";
  }
  const whole = BigInt(parts[1]!);
  if (highest !== undefined && (whole > highest || (whole === highest && part))) {
    return `Use at most ${highest}.`;
  }
  return null;
}

/** "1", "1.00" and "01" are the same limit. */
export const isSame = (a: string, b: string) => quantity(a.trim()) === quantity(b.trim());
