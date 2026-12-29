/** Google's own file picker. It is loaded from Google only when an admin presses the button. */

type Chosen = { action: string; docs?: { id: string }[] };
type View = { setMimeTypes(types: string): View };
type Builder = {
  setAppId(id: string): Builder;
  setOAuthToken(token: string): Builder;
  setDeveloperKey(key: string): Builder;
  addView(view: View): Builder;
  setSelectableMimeTypes(types: string): Builder;
  setCallback(callback: (chosen: Chosen) => void): Builder;
  build(): { setVisible(visible: boolean): void };
};
type Loaded = {
  gapi?: { load(name: string, options: { callback: () => void; onerror: () => void }): void };
  google?: {
    picker: {
      PickerBuilder: new () => Builder;
      DocsView: new (id: string) => View;
      ViewId: { SPREADSHEETS: string };
    };
  };
};
const page = window as unknown as Loaded;

const SCRIPT = "https://apis.google.com/js/api.js";
const SPREADSHEET = "application/vnd.google-apps.spreadsheet";

export class PickerFailed extends Error {}

function loadScript() {
  if (page.gapi) return Promise.resolve();
  return new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SCRIPT;
    script.onload = () => resolve();
    script.onerror = () => {
      script.remove(); // so that the next click tries again
      reject(new PickerFailed());
    };
    document.head.append(script);
  });
}

type Token = { access_token: string; api_key: string; app_id: string };

/** Gives the id of the chosen spreadsheet, or null if the person closed the window. The app ID is
 * what lets Mizan open that one file afterwards. `getToken` is called last, and nothing here keeps
 * the token. */
export async function pickSpreadsheet(getToken: () => Promise<Token>): Promise<string | null> {
  await loadScript();
  await new Promise<void>((resolve, reject) => {
    const failed = () => reject(new PickerFailed());
    if (page.gapi) page.gapi.load("picker", { callback: resolve, onerror: failed });
    else failed();
  });
  const picker = page.google?.picker;
  if (!picker) throw new PickerFailed();
  const token = await getToken();
  return new Promise((resolve) => {
    new picker.PickerBuilder()
      .setAppId(token.app_id)
      .setOAuthToken(token.access_token)
      .setDeveloperKey(token.api_key)
      .addView(new picker.DocsView(picker.ViewId.SPREADSHEETS).setMimeTypes(SPREADSHEET))
      .setSelectableMimeTypes(SPREADSHEET)
      .setCallback(({ action, docs }) => {
        if (action === "picked") resolve(docs?.[0]?.id ?? null);
        else if (action === "cancel") resolve(null);
      })
      .build()
      .setVisible(true);
  });
}
