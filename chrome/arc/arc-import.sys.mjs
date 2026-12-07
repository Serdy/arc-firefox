// arc-firefox: read Arc data and write it into Firefox. UI: arc-import.uc.js. Decision: docs/decisions/0005-arc-import.md.
// Shared module (resource://arc-firefox/arc-import.sys.mjs). Firefox loads it once per process.
//
// - parseSidebar(): StorableSidebar.json -> spaces (name, icon, colour, pinned tree) and Favourites.
// - readHistory(): Chromium "History" SQLite -> pages with visits. It reads a temporary copy, never the original.
// - importHistory(): PlacesUtils.history.insertMany in batches. It skips visits that Places already has.
// - saveBookmarks(): a bookmark copy of the tree; a second run adds only what is missing.
// The module reads local files only. It makes no network calls.

const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
const { Sqlite } = ChromeUtils.importESModule("resource://gre/modules/Sqlite.sys.mjs");

export const MAX_DEPTH = 32;
export const HISTORY_BATCH = 500;
export const BOOKMARK_ROOT_TITLE = "Imported from Arc";
export const FAVOURITES_TITLE = "Favourites";
const TAB_PROTOCOLS = new Set(["http:", "https:", "file:"]);
const HISTORY_PROTOCOLS = new Set(["http:", "https:"]);
const MAX_URL_LENGTH = 65536;
// Milliseconds between 1601-01-01 and 1970-01-01 (UTC).
const CHROMIUM_EPOCH_OFFSET_MS = 11644473600000;

// The space colours of arc-spaces.uc.js. "grey" has no tint.
export const PALETTE = [
  { id: "blue", value: "#4a7fe0" },
  { id: "purple", value: "#8a63d2" },
  { id: "pink", value: "#d9579a" },
  { id: "red", value: "#de5149" },
  { id: "orange", value: "#e8873a" },
  { id: "yellow", value: "#d4ad2c" },
  { id: "green", value: "#45a866" },
  { id: "teal", value: "#36a3a3" },
];

export function arcDir() {
  const home = Services.dirsvc.get("Home", Ci.nsIFile).path;
  return PathUtils.join(home, "Library", "Application Support", "Arc");
}

export function defaultPaths() {
  const dir = arcDir();
  return { sidebar: PathUtils.join(dir, "StorableSidebar.json"), history: PathUtils.join(dir, "User Data") };
}

// Arc writes Swift dictionaries as flat lists: [key, value, key, value, ...].
function pairs(list) {
  const out = [];
  if (Array.isArray(list)) {
    for (let i = 0; i + 1 < list.length; i += 2) {
      out.push([list[i], list[i + 1]]);
    }
  }
  return out;
}

const text = (value) => (typeof value === "string" ? value.trim() : "");

export function tabUrl(url) {
  if (typeof url !== "string" || url.length > MAX_URL_LENGTH) {
    return null;
  }
  try {
    const parsed = new URL(url.trim());
    return TAB_PROTOCOLS.has(parsed.protocol) ? parsed.href : null;
  } catch {
    return null;
  }
}

// The Arc profile of a space: null for the default profile, else the profile folder name ("Profile 1").
// Arc stores {"default": ...} or {"custom": {"_0": {"directoryBasename": "Profile 1"}}}.
export function spaceProfile(space) {
  const profile = space?.profile;
  if (!profile || typeof profile !== "object" || "default" in profile) {
    return null;
  }
  const dir = profile.custom?._0?.directoryBasename;
  return typeof dir === "string" && dir.trim() ? dir.trim() : null;
}

function spaceIcon(space) {
  const icon = space.customInfo?.iconType;
  if (typeof icon?.emoji_v2 === "string" && icon.emoji_v2) {
    return icon.emoji_v2;
  }
  if (Number.isInteger(icon?.emoji)) {
    try {
      return String.fromCodePoint(icon.emoji);
    } catch {}
  }
  return "";
}

// The first colour of the space theme as [r, g, b] (0..255), or null. Arc stores channels as 0..1 floats.
function rgbOf(node) {
  if (!node || typeof node !== "object") {
    return null;
  }
  const channels = [node.red, node.green, node.blue];
  if (!channels.every((v) => typeof v === "number") || (typeof node.alpha === "number" && node.alpha <= 0)) {
    return null;
  }
  return channels.map((v) => Math.round(Math.min(1, Math.max(0, v)) * 255));
}

export function spaceRgb(space) {
  const theme = space.customInfo?.windowTheme;
  const style = theme?.background?.single?._0?.style?.color?._0;
  const first = style?.blendedSingleColor?._0?.color ?? style?.blendedGradient?._0?.baseColors?.[0];
  if (rgbOf(first)) {
    return rgbOf(first);
  }
  // Other theme shapes: take the first colour found, depth first.
  let found = null;
  const visit = (node, depth) => {
    if (found || !node || typeof node !== "object" || depth > MAX_DEPTH) {
      return;
    }
    found = rgbOf(node);
    if (!found) {
      for (const value of Array.isArray(node) ? node : Object.values(node)) {
        visit(value, depth + 1);
      }
    }
  };
  visit(style ?? theme, 0);
  return found;
}

function hsl([r, g, b]) {
  const [rn, gn, bn] = [r / 255, g / 255, b / 255];
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  const d = max - min;
  if (!d) {
    return { h: 0, s: 0, l };
  }
  const s = d / (1 - Math.abs(2 * l - 1));
  let h;
  if (max === rn) {
    h = ((gn - bn) / d) % 6;
  } else if (max === gn) {
    h = (bn - rn) / d + 2;
  } else {
    h = (rn - gn) / d + 4;
  }
  return { h: (h * 60 + 360) % 360, s, l };
}

const hexRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));

// Arc colour -> our palette id: the nearest hue. Grey for no colour, low saturation, near white or near black.
export function mapColor(rgb) {
  if (!rgb) {
    return "grey";
  }
  const { h, s, l } = hsl(rgb);
  if (s < 0.18 || l > 0.93 || l < 0.07) {
    return "grey";
  }
  let best = "grey";
  let bestDistance = Infinity;
  for (const color of PALETTE) {
    const diff = Math.abs(hsl(hexRgb(color.value)).h - h);
    const distance = Math.min(diff, 360 - diff);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = color.id;
    }
  }
  return best;
}

// StorableSidebar.json -> { spaces: [{arcId, name, icon, color, profile, items}],
// favourites: [{arcId, url, title, profile}] }.
// profile: null (Arc default profile) or the Arc profile folder name.
// Arc keeps one Favourites list per profile: topAppsContainerIDs = [profile key, container id, ...].
// items: [{type: "tab", arcId, url, title} | {type: "folder", arcId, title, items}]. Folders can be empty.
// Only the "global" container (the main window) counts. Little Arc containers have no pinned data.
export function parseSidebar(json) {
  const plan = { spaces: [], favourites: [] };
  for (const [kind, container] of pairs(json?.sidebar?.containers)) {
    if (!kind?.global || !container || !Array.isArray(container.items)) {
      continue;
    }
    const items = new Map();
    for (const [, item] of pairs(container.items)) {
      if (item && typeof item === "object" && typeof item.id === "string") {
        items.set(item.id, item);
      }
    }
    const childrenOf = (parentId) => {
      const parent = items.get(parentId);
      const listed = Array.isArray(parent?.childrenIds)
        ? parent.childrenIds.map((id) => items.get(id)).filter(Boolean)
        : [];
      return listed.length ? listed : [...items.values()].filter((item) => item.parentID === parentId);
    };
    const tree = (parentId, depth, seen) => {
      const out = [];
      if (depth > MAX_DEPTH) {
        return out;
      }
      for (const item of childrenOf(parentId)) {
        if (seen.has(item.id)) {
          continue;
        }
        seen.add(item.id);
        const data = item.data ?? {};
        if (data.tab) {
          const url = tabUrl(data.tab.savedURL);
          if (url) {
            out.push({ type: "tab", arcId: item.id, url, title: text(item.title) || text(data.tab.savedTitle) });
          }
        } else if (data.list) {
          // An empty folder is kept: Arc shows it, and a live folder can be empty.
          const children = tree(item.id, depth + 1, seen);
          out.push({ type: "folder", arcId: item.id, title: text(item.title) || "Folder", items: children });
        } else if (data.splitView) {
          out.push(...tree(item.id, depth + 1, seen));
        }
      }
      return out;
    };
    const seenFavourites = new Set();
    for (const [key, containerId] of pairs(container.topAppsContainerIDs)) {
      if (typeof containerId !== "string") {
        continue;
      }
      const profile = spaceProfile({ profile: key });
      for (const tab of flattenTabs(tree(containerId, 0, new Set([containerId])))) {
        const seen = `${profile ?? ""}\n${tab.url}`;
        if (!seenFavourites.has(seen)) {
          seenFavourites.add(seen);
          plan.favourites.push({ arcId: tab.arcId, url: tab.url, title: tab.title, profile });
        }
      }
    }
    for (const [, space] of pairs(container.spaces)) {
      if (!space || typeof space !== "object" || typeof space.id !== "string") {
        continue;
      }
      const pinnedId = pairs(space.containerIDs).find(([key]) => key === "pinned")?.[1];
      plan.spaces.push({
        arcId: space.id,
        name: text(space.title) || `Space ${plan.spaces.length + 1}`,
        icon: spaceIcon(space),
        color: mapColor(spaceRgb(space)),
        profile: spaceProfile(space),
        items: typeof pinnedId === "string" ? tree(pinnedId, 0, new Set([pinnedId])) : [],
      });
    }
  }
  return plan;
}

export function flattenTabs(items) {
  return items.flatMap((item) => (item.type === "folder" ? flattenTabs(item.items) : [item]));
}

// The pinned tree of a space -> what opens in the space, in sidebar order:
// [{type: "tab", ...} | {type: "folder", arcId, title, path, parentArcId, tabs: [...]}].
// Firefox tab groups do not nest. Each folder is an entry of its own after its parent (parent first).
// parentArcId links a subfolder to its parent. path is the name of the flat folder of an earlier import
// ("Parent / Child"); the import uses it to find that folder and make it a subfolder.
export function spaceLayout(items) {
  const out = [];
  const addFolder = (folder, parent) => {
    const path = parent ? `${parent.path} / ${folder.title}` : folder.title;
    const entry = { type: "folder", arcId: folder.arcId, title: folder.title, path, parentArcId: parent?.arcId ?? null, tabs: [] };
    out.push(entry);
    const nested = [];
    for (const item of folder.items) {
      if (item.type === "folder") {
        nested.push(item);
      } else {
        entry.tabs.push(item);
      }
    }
    for (const child of nested) {
      addFolder(child, entry);
    }
  };
  for (const item of items) {
    if (item.type === "folder") {
      addFolder(item, null);
    } else {
      out.push(item);
    }
  }
  return out;
}

export async function readSidebar(path) {
  return parseSidebar(await IOUtils.readJSON(path));
}

// A "History" file, or a folder: then every <folder>/<profile>/History (Arc "User Data": Default, Profile 1, ...).
export async function findHistoryFiles(path) {
  const info = await IOUtils.stat(path);
  if (info.type === "regular") {
    return [path];
  }
  const out = [];
  for (const child of await IOUtils.getChildren(path)) {
    const file = PathUtils.join(child, "History");
    if ((await IOUtils.exists(file)) && (await IOUtils.stat(file)).type === "regular") {
      out.push(file);
    }
  }
  return out.sort();
}

// Chromium core transition (transition & 0xff) -> Places transition.
function placesTransition(chromium) {
  const T = PlacesUtils.history.TRANSITIONS;
  switch (chromium & 0xff) {
    case 1: // TYPED
    case 5: // GENERATED (an address bar suggestion)
    case 9: // KEYWORD
    case 10: // KEYWORD_GENERATED
      return T.TYPED;
    case 2: // AUTO_BOOKMARK
      return T.BOOKMARK;
    case 8: // RELOAD
      return T.RELOAD;
    default:
      return T.LINK;
  }
}

// Read pages and visits from Chromium History files. Arc can lock the file while it runs,
// so each file (and its journal) is copied to a temporary folder, read there, and deleted.
// Returns [{url, title, visits: [{date: Date, transition}]}], one entry per URL.
export async function readHistory(files) {
  const pages = new Map();
  const now = Date.now();
  for (const file of files) {
    const tmp = await IOUtils.createUniqueDirectory(PathUtils.tempDir, "arc-import");
    try {
      const copy = PathUtils.join(tmp, "History");
      await IOUtils.copy(file, copy);
      for (const suffix of ["-journal", "-wal", "-shm"]) {
        if (await IOUtils.exists(file + suffix)) {
          await IOUtils.copy(file + suffix, copy + suffix);
        }
      }
      const db = await Sqlite.openConnection({ path: copy });
      try {
        // visit_time is microseconds since 1601 (above 2^53). Convert to ms since 1970 in SQL, not in JS.
        // Subframe visits (core types 3 and 4) are not pages the user opened.
        const rows = await db.execute(
          `SELECT urls.url AS url, urls.title AS title,
                  visits.visit_time / 1000 - ${CHROMIUM_EPOCH_OFFSET_MS} AS ms, visits.transition AS tr
           FROM visits JOIN urls ON urls.id = visits.url
           WHERE (visits.transition & 255) NOT IN (3, 4)
           ORDER BY visits.visit_time`
        );
        for (const row of rows) {
          const url = row.getResultByName("url");
          const ms = row.getResultByName("ms");
          if (typeof url !== "string" || url.length > MAX_URL_LENGTH || !(ms > 0) || ms > now) {
            continue;
          }
          let href;
          try {
            const parsed = new URL(url);
            if (!HISTORY_PROTOCOLS.has(parsed.protocol)) {
              continue;
            }
            href = parsed.href;
          } catch {
            continue;
          }
          let page = pages.get(href);
          if (!page) {
            page = { url: href, title: "", visits: [], dates: new Set() };
            pages.set(href, page);
          }
          page.title ||= row.getResultByName("title") || "";
          if (!page.dates.has(ms)) {
            page.dates.add(ms);
            page.visits.push({ date: new Date(ms), transition: placesTransition(row.getResultByName("tr")) });
          }
        }
      } finally {
        await db.close();
      }
    } finally {
      await IOUtils.remove(tmp, { recursive: true, ignoreAbsent: true });
    }
  }
  return [...pages.values()].map(({ url, title, visits }) => ({ url, title, visits }));
}

// Visit dates (ms) that Places already has, per URL.
async function knownVisits(urls) {
  const db = await PlacesUtils.promiseDBConnection();
  const params = {};
  const hashes = urls.map((url, i) => {
    params[`u${i}`] = url;
    return `hash(:u${i})`;
  });
  const rows = await db.execute(
    `SELECT h.url AS url, v.visit_date AS d FROM moz_places h
     JOIN moz_historyvisits v ON v.place_id = h.id
     WHERE h.url_hash IN (${hashes.join(",")})`,
    params
  );
  const known = new Map();
  for (const row of rows) {
    const url = row.getResultByName("url");
    if (!known.has(url)) {
      known.set(url, new Set());
    }
    known.get(url).add(Math.floor(row.getResultByName("d") / 1000));
  }
  return known;
}

// Insert pages into Firefox history in batches. Visits that Places already has (same URL, same ms) are skipped,
// so a second import adds nothing. onProgress({done, total, added}) runs after each batch.
export async function importHistory(pages, { onProgress, batchSize = HISTORY_BATCH } = {}) {
  const result = { pages: 0, visits: 0, skipped: 0, failed: 0 };
  for (let start = 0; start < pages.length; start += batchSize) {
    const batch = pages.slice(start, start + batchSize);
    const known = await knownVisits(batch.map((p) => p.url));
    const infos = [];
    for (const page of batch) {
      const have = known.get(page.url);
      const visits = have ? page.visits.filter((v) => !have.has(v.date.getTime())) : page.visits;
      result.skipped += page.visits.length - visits.length;
      if (visits.length) {
        infos.push({ url: page.url, title: page.title || undefined, visits });
      }
    }
    for (const info of await insertPages(infos, result)) {
      result.pages++;
      result.visits += info.visits.length;
    }
    onProgress?.({ done: Math.min(start + batchSize, pages.length), total: pages.length, added: result.visits });
  }
  return result;
}

// insertMany throws for the whole batch when one entry is bad. Then insert one by one and count the failures.
async function insertPages(infos, result) {
  if (!infos.length) {
    return [];
  }
  try {
    await PlacesUtils.history.insertMany(infos);
    return infos;
  } catch (e) {
    const ok = [];
    for (const info of infos) {
      try {
        await PlacesUtils.history.insertMany([info]);
        ok.push(info);
      } catch {
        result.failed++;
      }
    }
    return ok;
  }
}

// A bookmark copy in "Other Bookmarks / Imported from Arc": "Favourites", then one folder per space with its folders.
// A folder with the same title and a bookmark with the same URL are kept, so a second run adds only what is missing.
export async function saveBookmarks(plan) {
  const B = PlacesUtils.bookmarks;
  let added = 0;
  const childrenOf = async (guid) => (await PlacesUtils.promiseBookmarksTree(guid))?.children ?? [];
  const folderIn = async (parentGuid, title) => {
    const existing = (await childrenOf(parentGuid)).find(
      (c) => c.type === PlacesUtils.TYPE_X_MOZ_PLACE_CONTAINER && c.title === title
    );
    return existing?.guid ?? (await B.insert({ parentGuid, type: B.TYPE_FOLDER, title })).guid;
  };
  const merge = async (parentGuid, items) => {
    const urls = new Set((await childrenOf(parentGuid)).map((c) => c.uri).filter(Boolean));
    for (const item of items) {
      if (item.type === "folder") {
        if (flattenTabs(item.items).length) {
          await merge(await folderIn(parentGuid, item.title), item.items);
        }
      } else if (!urls.has(item.url)) {
        await B.insert({ parentGuid, url: item.url, title: item.title || item.url });
        urls.add(item.url);
        added++;
      }
    }
  };
  const tabs = plan.favourites.length + plan.spaces.reduce((n, s) => n + flattenTabs(s.items).length, 0);
  if (!tabs) {
    return 0;
  }
  const root = await folderIn(B.unfiledGuid, BOOKMARK_ROOT_TITLE);
  if (plan.favourites.length) {
    await merge(await folderIn(root, FAVOURITES_TITLE), plan.favourites);
  }
  for (const space of plan.spaces) {
    if (flattenTabs(space.items).length) {
      const title = space.icon ? `${space.icon} ${space.name}` : space.name;
      await merge(await folderIn(root, title), space.items);
    }
  }
  return added;
}
