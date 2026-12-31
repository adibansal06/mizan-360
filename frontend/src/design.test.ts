/** The rules of the look: named colours only, readable in both themes, and no small text. */
import { expect, test } from "vitest";
import css from "./index.css?raw";

const files = import.meta.glob<string>(["./**/*.{ts,tsx}", "!./api/schema.d.ts", "!./**/*.test.*"], {
  query: "?raw",
  import: "default",
  eager: true,
});

const OLD_COLOUR =
  /\b(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b|\b(?:bg|text|border|fill|stroke)-(?:white|black)\b|#[0-9a-fA-F]{3,8}\b|\brgba?\(/g;
const OLD_SIZE = /\btext-(?:xs|sm|lg|xl|\dxl|\[)/g;

test("no component has a colour of its own, or text of its own size", () => {
  expect(Object.keys(files).length).toBeGreaterThan(20);
  const found = Object.entries(files).flatMap(([name, code]) =>
    [...(code.match(OLD_COLOUR) ?? []), ...(code.match(OLD_SIZE) ?? [])].map(
      (each) => `${name}: ${each}`,
    ),
  );
  expect(found).toEqual([]);
});

/** The tokens of one theme, as written in index.css. */
function tokens(theme: "light" | "dark") {
  const block = new RegExp(`\\[data-theme="${theme}"\\]\\s*{([^}]*)}`).exec(css)?.[1] ?? "";
  return Object.fromEntries(
    [...block.matchAll(/--([a-z0-9]+):\s*(#[0-9a-f]{6})/g)].map(([, name, value]) => [name, value]),
  ) as Record<string, string>;
}

function brightness(hex: string) {
  const [r, g, b] = [1, 3, 5].map((at) => {
    const part = +`0x${hex.slice(at, at + 2)}` / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(one: string, other: string) {
  const [dark, light] = [brightness(one), brightness(other)].sort((a, b) => a - b);
  return (light! + 0.05) / (dark! + 0.05);
}

const PLAIN = ["bg", "card", "hov"];
const TEXT_ON: Record<string, string[]> = {
  ink: [...PLAIN, "soft"],
  mut: PLAIN,
  nav: PLAIN,
  link: [...PLAIN, "redbg", "ambbg", "grnbg", "grybg", "navon"],
  redink: ["redbg", ...PLAIN],
  ambink: ["ambbg"],
  grnink: ["grnbg"],
  gryink: ["grybg", "soft"],
  navink: ["navon", "card"],
  on: ["pri"],
  selink: ["sel"],
  card: ["grnink"], // what a person has cleared or approved
};

test.each(["light", "dark"] as const)("every text in the %s theme has a contrast of 4.5:1", (theme) => {
  const colour = tokens(theme);
  for (const [text, grounds] of Object.entries(TEXT_ON)) {
    for (const ground of grounds) {
      const ratio = contrast(colour[text]!, colour[ground]!);
      expect(ratio, `${text} on ${ground}: ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(4.5);
    }
  }
});

test("both themes have the same tokens", () => {
  expect(Object.keys(tokens("dark"))).toEqual(Object.keys(tokens("light")));
  expect(Object.keys(tokens("light")).length).toBeGreaterThan(30);
});
