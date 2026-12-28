// arc-firefox: the saved pins of all windows. Window part: arc-pin-restore.uc.js. Decision: docs/decisions/0020-pin-store.md.
// Shared module (resource://arc-firefox/arc-pin-store.sys.mjs). Firefox loads it once per process.
//
// - File: <profile>/arc-pins.jsonlz4: { version, windows: { <key>: { tabs, groups } } }.
// - Each window has a new random key. An entry with no open window is an "orphan": its window closed, or
//   Firefox started again. The next window takes the orphans back.
// - No file (the first start with this module): the pins come from the last Firefox session.

const FILE = "arc-pins.jsonlz4";
const VERSION = 1;
const SAVE_DELAY_MS = 1000;

const { setTimeout, clearTimeout } = ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");

const { SessionStartup } = ChromeUtils.importESModule(
  "moz-src:///browser/components/sessionstore/SessionStartup.sys.mjs"
);

const MAX_ICON_CHARS = 65536;
export const ID_KEY = "arcPinId";
const PIN_KEY = "arcSpacePinned";

const path = PathUtils.join(PathUtils.profileDir, FILE);
const entries = new Map();
// The open windows: key -> { tabs(), merged(), claim(signature, id) }. The functions come from the window, so no window global is read here.
const live = new Map();

let timer = 0;
let dirty = false;
let saving = Promise.resolve();

async function read(file) {
  const data = await IOUtils.readJSON(file, { decompress: true });
  if (!data?.windows || typeof data.windows !== "object") {
    throw new Error(`no windows in ${file}`);
  }
  for (const [key, entry] of Object.entries(data.windows)) {
    if (Array.isArray(entry?.tabs) && !entries.has(key)) {
      entries.set(key, { tabs: entry.tabs, groups: Array.isArray(entry.groups) ? entry.groups : [] });
    }
  }
}

export const newId = () => Services.uuid.generateUUID().toString().slice(1, -1);

// The saved state of one tab: the current page only. No history, form data, cookies or session storage.
export function trim(state) {
  const all = state.entries ?? [];
  const entry = all[(state.index || all.length) - 1];
  const out = { entries: [], index: 1, userContextId: state.userContextId || 0, extData: { ...state.extData } };
  if (entry?.url) {
    const { url, title, triggeringPrincipal_base64 } = entry;
    out.entries.push({ url, title, triggeringPrincipal_base64 });
  }
  for (const name of ["lastAccessed", "pinned", "groupId"]) {
    if (state[name]) {
      out[name] = state[name];
    }
  }
  if (state.image && state.image.length <= MAX_ICON_CHARS) {
    out.image = state.image;
  }
  return out;
}

// The first start: the kept tabs of the last session. When its windows have no space pins, the last closed
// window with space pins gives them (macOS: the user closed the window and opened a new one).
// Firefox changes and then clears SessionStartup.state in the same start, so this copies it at once.
async function lastSession() {
  if (!SessionStartup.state) {
    await SessionStartup.onceInitialized;
  }
  const { windows = [], _closedWindows = [] } = SessionStartup.state ?? {};
  return structuredClone({ windows, _closedWindows });
}

function seed(session) {
  const hasPins = (w) => w.tabs?.some((t) => t.extData?.[PIN_KEY] === "1");
  const windows = session.windows.filter((w) => !w.isPopup && !w.isPrivate);
  if (!windows.some(hasPins)) {
    const closed = session._closedWindows.find((w) => !w.isPopup && hasPins(w));
    if (closed) {
      windows.push(closed);
    }
  }
  for (const w of windows) {
    const tabs = (w.tabs ?? []).filter((t) => t.pinned || t.groupId || t.extData?.[PIN_KEY] === "1").map(trim);
    for (const tab of tabs) {
      tab.extData[ID_KEY] ||= newId();
    }
    if (tabs.length) {
      const groups = (w.groups ?? []).map(({ id, name, color, collapsed }) => ({ id, name, color, collapsed }));
      entries.set(newId(), { tabs, groups });
      changed();
    }
  }
}

function exists(file) {
  const f = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
  f.initWithPath(file);
  return f.exists();
}

async function load() {
  const files = [path, `${path}.bak`];
  if (!files.some(exists)) {
    seed(await lastSession());
    return;
  }
  for (const file of files) {
    try {
      await read(file);
      return;
    } catch (e) {
      console.error("arc pin store: cannot read", file, e);
    }
  }
}

function save() {
  clearTimeout(timer);
  timer = 0;
  if (dirty) {
    dirty = false;
    const data = { version: VERSION, windows: Object.fromEntries(entries) };
    saving = saving
      .then(() => IOUtils.writeJSON(path, data, { compress: true, tmpPath: `${path}.tmp`, backupFile: `${path}.bak` }))
      .catch((e) => {
        dirty = true;
        console.error("arc pin store: cannot write", path, e);
      });
  }
  return saving;
}

function changed() {
  dirty = true;
  timer ||= setTimeout(save, SAVE_DELAY_MS);
}

export const ArcPinStore = {
  path,
  ready: load(),
  save,
  get: (key) => entries.get(key) ?? null,
  set(key, entry) {
    if (JSON.stringify(entries.get(key)) !== JSON.stringify(entry)) {
      entries.set(key, entry);
      changed();
    }
  },
  delete(key) {
    if (entries.delete(key)) {
      changed();
    }
  },
  open: (key, win) => live.set(key, win),
  close: (key) => live.delete(key),
  orphans: () => [...entries.keys()].filter((key) => !live.has(key)),
  // Another window has this pin, with no id yet: the tab gets the id.
  claim: (exceptKey, signature, id) =>
    [...live].some(([key, win]) => key !== exceptKey && win.claim(signature, id)),
  // Saved ids that an open window has as another tab (the same pin).
  merged: () => new Set([...live.values()].flatMap((win) => win.merged())),
  // The open tabs of all windows, or of all windows but one.
  tabs: (exceptKey = null) => [...live].flatMap(([key, win]) => (key === exceptKey ? [] : win.tabs())),
};

IOUtils.profileBeforeChange.addBlocker("arc pin store: save", save);
