/** What Google's file picker is asked for. The picker here is a pretend one. */
import { afterEach, expect, test } from "vitest";
import { pickSpreadsheet } from "./picker";

const page = window as unknown as Record<string, unknown>;
const TOKEN = { access_token: "token", api_key: "key", app_id: "123" };

function pretend(answer: object) {
  const calls: Record<string, unknown> = {};
  class PickerBuilder {
    constructor() {
      const builder: unknown = new Proxy(this, {
        get: (_, name: string) => (value: (chosen: object) => void) => {
          calls[name] = value;
          if (name !== "build") return builder;
          return { setVisible: () => (calls.setCallback as (chosen: object) => void)(answer) };
        },
      });
      return builder as PickerBuilder;
    }
  }
  class DocsView {
    constructor(readonly id: string) {}
    setMimeTypes = (types: string) => Object.assign(this, { types });
  }
  page.gapi = { load: (_: string, { callback }: { callback: () => void }) => callback() };
  page.google = { picker: { PickerBuilder, DocsView, ViewId: { SPREADSHEETS: "sheets" } } };
  return calls;
}

afterEach(() => {
  delete page.gapi;
  delete page.google;
});

test("only spreadsheets, with the project's number as the app ID", async () => {
  const calls = pretend({ action: "picked", docs: [{ id: "file-1" }] });
  expect(await pickSpreadsheet(() => Promise.resolve(TOKEN))).toBe("file-1");
  expect(calls).toMatchObject({
    setAppId: "123", setOAuthToken: "token", setDeveloperKey: "key",
    addView: { id: "sheets" }, setSelectableMimeTypes: "application/vnd.google-apps.spreadsheet",
  });
});

test("closing it gives nothing", async () => {
  pretend({ action: "cancel" });
  expect(await pickSpreadsheet(() => Promise.resolve(TOKEN))).toBeNull();
});
