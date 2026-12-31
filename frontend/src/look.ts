/** The theme and the folded menu. Both are saved on this device, and stand on <html>, where
 * index.html has already put them before the first paint. */
import { useEffect, useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
export type ThemeChoice = Theme | "device";

const THEME = "mizan-theme";
const MENU = "mizan-menu";
const root = document.documentElement;
const listeners = new Set<() => void>();

/** Storage can be blocked. The choice then lasts until the page is closed. */
const unsaved = new Map<string, string>();
function read(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return unsaved.get(key) ?? null;
  }
}
function save(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    unsaved.set(key, value);
  }
}

const device = () => matchMedia("(prefers-color-scheme: dark)");

function choice(): ThemeChoice {
  const saved = read(THEME);
  return saved === "light" || saved === "dark" ? saved : "device";
}

function show() {
  const chosen = choice();
  root.dataset.theme = chosen === "device" ? (device().matches ? "dark" : "light") : chosen;
  root.dataset.menu = read(MENU) === "folded" ? "folded" : "open";
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  if (listeners.size === 0) {
    device().addEventListener("change", show);
    window.addEventListener("storage", show); // another tab of Mizan
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size > 0) return;
    device().removeEventListener("change", show);
    window.removeEventListener("storage", show);
  };
}

export function chooseTheme(theme: ThemeChoice) {
  save(THEME, theme);
  show();
}

export function foldMenu(folded: boolean) {
  save(MENU, folded ? "folded" : "open");
  show();
}

/** What is shown now, and what was chosen: the two differ while the device decides. */
export function useTheme() {
  const shown = useSyncExternalStore(subscribe, () => (root.dataset.theme === "dark" ? "dark" : "light"));
  return { shown, chosen: useSyncExternalStore(subscribe, choice) } as const;
}

export const useIsFolded = () =>
  useSyncExternalStore(subscribe, () => root.dataset.menu === "folded");

/** The title in the browser's tab. */
export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · Mizan 360`;
  }, [title]);
}
