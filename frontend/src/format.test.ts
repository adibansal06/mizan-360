import { expect, test } from "vitest";
import { day, dollars, money, quantity, seconds, typedAmount } from "./format";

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

test.each([
  ["1250.50", "1250.50"],
  [" 51,035.00 ", "51035.00"], // the same in both groupings
  ["1,23,456.50", "123456.50"], // Indian
  ["123,456.50", "123456.50"], // international
  ["1,00,00,000", "10000000"],
  ["10,000,000.5", "10000000.5"],
  ["9,00,71,99,25,47,40,993.01", null], // 16 digits: the API takes 15
  ["90,07,19,92,54,74,099.01", "900719925474099.01"],
  ["900,719,925,474,099.01", "900719925474099.01"], // a JavaScript number would lose digits
])("the typed amount %s is sent as %s", (typed, sent) => {
  expect(typedAmount(typed)).toBe(sent);
});

test.each([
  "", "1,2345", "51.035,00", "51.035", "51,03", "5,1035.00", "1,234,56", "12,34,56", "1,23,456,789",
  "123,45,678", "1,234,56,789", ",123", "1,,234", "1,234.", "1,234.5,0", "0,123", "1 234", "1'234",
  "-1,234", "₹1,234", "1e3", "1,234.567",
])("the unclear amount %j is refused", (typed) => {
  expect(typedAmount(typed)).toBeNull();
});
