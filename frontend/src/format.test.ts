import { expect, test } from "vitest";
import { day, dollars, money, quantity, seconds } from "./format";

test.each([
  ["56817.00", "₹56,817.00"],
  ["1234567.5", "₹12,34,567.50"],
  ["100", "₹100.00"],
  ["1000", "₹1,000.00"],
  ["0.0000", "₹0.00"],
  ["-1234.10", "-₹1,234.10"],
  ["8500.1250", "₹8,500.125"], // a price can have more decimals; none is dropped
  // Too large for a JavaScript number, which would give ...992.01 or 1e+21.
  ["9007199254740993.01", "₹9,00,71,99,25,47,40,993.01"],
  ["1000000000000000000000.07", "₹1,00,00,00,00,00,00,00,00,00,000.07"],
])("the amount %s is shown as %s", (text, shown) => {
  expect(money(text, "INR")).toBe(shown);
});

test("other currencies keep their code, and an unknown one gets no sign", () => {
  expect(money("1234.5", "USD")).toBe("USD 1,234.50");
  expect(money("1234.5", null)).toBe("1,234.50");
});

test("quantities have no needless zeros", () => {
  expect(quantity("120.0000")).toBe("120");
  expect(quantity("120000.5000")).toBe("1,20,000.5");
});

test("a text that isn't a plain number is shown as it is", () => {
  expect(money("1E+3", null)).toBe("1E+3");
});

test("a date is written out, whatever the computer's time zone", () => {
  expect(day("2026-09-05")).toBe("5 Sep 2026");
});

test.each([
  ["0", "$0.00"], ["0.0000", "$0.00"], ["0.0004", "Under $0.01"], ["0.0100", "$0.01"],
  ["0.1350", "$0.14"], ["0.1349", "$0.13"], ["1.999", "$2.00"], ["2.00", "$2.00"], ["12", "$12.00"],
])("%s is %s", (text, shown) => expect(dollars(text)).toBe(shown));

test.each([
  [0, "0 seconds"], [1, "1 second"], [59.9, "59 seconds"], [60, "1 minute"], [7300, "2 hours"], [172800, "2 days"],
])("%s seconds are %s", (all, shown) => expect(seconds(all)).toBe(shown));
