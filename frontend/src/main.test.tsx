/** The app as the browser starts it. The other tests use their own router, which hides timing. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { CLERK, logIn, MANAGER, reply } from "./testing";

// React runs its deferred updates through setImmediate here. Delaying it gives the order seen in
// Chrome, where they come after the update that says nobody is logged in.
vi.hoisted(() =>
  vi.stubGlobal("setImmediate", (run: () => void) => setTimeout(run, 30)),
);

test("after a logout, the next login starts on Home", async () => {
  document.body.innerHTML = '<div id="root"></div>';
  window.history.replaceState(null, "", "/some-page?status=open");
  reply("GET me", 200, CLERK);
  reply("GET me", 200, CLERK); // in development, strict mode starts every page twice
  await import("./main");
  await screen.findByRole("heading", { name: "Page not found" });

  reply("POST logout", 204);
  await userEvent.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByLabelText("Password");
  reply("POST login", 200, MANAGER);
  await logIn();
  await screen.findByText("Ravi Manager");
  await waitFor(() => expect(window.location.pathname).not.toBe("/login"));
  expect(window.location.pathname + window.location.search).toBe("/");
});
