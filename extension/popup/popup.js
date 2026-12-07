import { rank, toUrl, displayUrl } from "../lib/fuzzy.js";

const HISTORY_PRELOAD = 1000;
const HISTORY_QUERY_MAX = 200;
const BLANK_URLS = new Set(["about:newtab", "about:home", "about:blank", "about:privatebrowsing"]);
const SAFE_ICON = /^(data:image\/|https?:|moz-extension:)/;

const input = document.getElementById("query");
const list = document.getElementById("results");

const state = {
  tabs: [],
  history: new Map(),
  currentTab: null,
  results: [],
  selected: 0,
  queryToken: 0,
};

async function loadTabs() {
  const [tabs, [current]] = await Promise.all([
    browser.tabs.query({}),
    browser.tabs.query({ active: true, currentWindow: true }),
  ]);
  state.currentTab = current;
  state.tabs = tabs.map((t) => ({
    id: t.id,
    windowId: t.windowId,
    title: t.title,
    url: t.url,
    favIconUrl: t.favIconUrl,
    // The current tab goes last: switching to it does nothing.
    lastAccessed: t.id === current?.id ? 0 : t.lastAccessed,
    active: t.id === current?.id,
  }));
}

function addHistory(items) {
  for (const h of items) {
    if (!h.url || state.history.has(h.url)) continue;
    state.history.set(h.url, { url: h.url, title: h.title || "", lastVisitTime: h.lastVisitTime });
  }
}

async function loadHistory(text, maxResults) {
  addHistory(await browser.history.search({ text, startTime: 0, maxResults }));
}

// ---------- rendering ----------

function highlighted(text, hits) {
  const frag = document.createDocumentFragment();
  let run = "";
  let runMarked = false;
  const flush = () => {
    if (!run) return;
    if (runMarked) {
      const m = document.createElement("mark");
      m.textContent = run;
      frag.append(m);
    } else {
      frag.append(run);
    }
    run = "";
  };
  for (let i = 0; i < text.length; i++) {
    const marked = hits?.has(i) ?? false;
    if (marked !== runMarked) {
      flush();
      runMarked = marked;
    }
    run += text[i];
  }
  flush();
  return frag;
}

function iconFor(item) {
  if (item.favIconUrl && SAFE_ICON.test(item.favIconUrl)) {
    const img = document.createElement("img");
    img.className = "icon";
    img.alt = "";
    img.src = item.favIconUrl;
    img.addEventListener("error", () => img.replaceWith(letterIcon(item)), { once: true });
    return img;
  }
  return letterIcon(item);
}

function letterIcon(item) {
  const span = document.createElement("span");
  span.className = "icon";
  if (item.kind === "action") {
    span.textContent = item.action === "search" ? "⌕" : "↗";
  } else {
    const host = displayUrl(item.url).replace(/^about:/, "");
    span.textContent = (host[0] || "?").toUpperCase();
  }
  return span;
}

const KIND_LABEL = { tab: "Switch to tab", history: "History", action: "" };

function renderRow(item, index) {
  const li = document.createElement("li");
  li.className = "row";
  li.id = `r${index}`;
  li.setAttribute("role", "option");
  li.dataset.kind = item.kind;
  li.dataset.index = String(index);

  const text = document.createElement("div");
  text.className = "text";
  const title = document.createElement("div");
  title.className = "title";
  const url = document.createElement("div");
  url.className = "url";

  if (item.kind === "action") {
    title.textContent = item.label;
    url.textContent = item.detail;
  } else {
    title.append(highlighted(item.title || displayUrl(item.url), item.title ? item.titleHits : item.urlHits));
    url.append(highlighted(displayUrl(item.url), item.urlHits));
  }
  text.append(title, url);
  li.append(iconFor(item), text);

  const label = item.kind === "tab" && item.active ? "Current tab" : KIND_LABEL[item.kind];
  if (label) {
    const kind = document.createElement("span");
    kind.className = "kind";
    kind.textContent = label;
    li.append(kind);
  }
  return li;
}

function render() {
  list.replaceChildren(...state.results.map(renderRow));
  select(state.selected);
}

function select(index) {
  const n = state.results.length;
  if (!n) return;
  state.selected = (index + n) % n;
  for (const row of list.children) {
    row.setAttribute("aria-selected", String(Number(row.dataset.index) === state.selected));
  }
  const row = list.children[state.selected];
  row.scrollIntoView({ block: "nearest" });
  input.setAttribute("aria-activedescendant", row.id);
}

// ---------- search ----------

function queryAction(query) {
  const q = query.trim();
  if (!q) return null;
  const url = toUrl(q);
  return url
    ? { kind: "action", action: "open", url, label: `Open ${displayUrl(url)}`, detail: url }
    : { kind: "action", action: "search", query: q, label: `Search for “${q}”`, detail: "Default search engine" };
}

function update() {
  const query = input.value;
  const hits = rank(query, state.tabs, [...state.history.values()]);
  const action = queryAction(query);
  state.results = action ? [...hits, action] : hits;
  state.selected = hits.length ? 0 : state.results.length - 1;
  render();
}

let historyTimer = 0;
function onInput() {
  update();
  clearTimeout(historyTimer);
  const text = input.value.trim();
  if (!text) return;
  const token = ++state.queryToken;
  // The preloaded history covers recent visits. Ask Firefox for older matches too.
  historyTimer = setTimeout(async () => {
    const before = state.history.size;
    await loadHistory(text, HISTORY_QUERY_MAX);
    if (token === state.queryToken && state.history.size !== before) {
      const keep = state.results[state.selected];
      update();
      const i = state.results.findIndex((r) => r.url === keep?.url && r.kind === keep?.kind);
      if (i >= 0) select(i);
    }
  }, 120);
}

// ---------- actions ----------

function currentIsBlank() {
  return BLANK_URLS.has(state.currentTab?.url);
}

async function openUrl(url) {
  if (currentIsBlank()) {
    await browser.tabs.update(state.currentTab.id, { url });
  } else {
    await browser.tabs.create({ url });
  }
}

async function switchToTab(tab) {
  await browser.tabs.update(tab.id, { active: true });
  if (tab.windowId !== state.currentTab?.windowId) {
    await browser.windows.update(tab.windowId, { focused: true });
  }
}

async function searchOrGo(query) {
  const action = queryAction(query);
  if (!action) return;
  if (action.action === "open") {
    await openUrl(action.url);
  } else {
    await browser.search.query({
      text: action.query,
      disposition: currentIsBlank() ? "CURRENT_TAB" : "NEW_TAB",
    });
  }
}

async function activate(item) {
  if (!item) return;
  if (item.kind === "tab") await switchToTab(item);
  else if (item.kind === "history") await openUrl(item.url);
  else await searchOrGo(input.value);
  window.close();
}

async function closeSelectedTab() {
  const item = state.results[state.selected];
  if (item?.kind !== "tab") return;
  await browser.tabs.remove(item.id);
  const keep = state.selected;
  await loadTabs();
  update();
  select(Math.min(keep, state.results.length - 1));
}

function onKeyDown(e) {
  const accel = e.metaKey || e.ctrlKey;
  if (e.key === "ArrowDown" || (e.ctrlKey && e.key === "n")) {
    e.preventDefault();
    select(state.selected + 1);
  } else if (e.key === "ArrowUp" || (e.ctrlKey && e.key === "p")) {
    e.preventDefault();
    select(state.selected - 1);
  } else if (e.key === "Enter" && accel) {
    e.preventDefault();
    searchOrGo(input.value).then(() => window.close());
  } else if (e.key === "Enter") {
    e.preventDefault();
    activate(state.results[state.selected]);
  } else if (accel && (e.key === "Backspace" || e.key === "Delete")) {
    if (state.results[state.selected]?.kind === "tab") {
      e.preventDefault();
      closeSelectedTab();
    }
  }
}

list.addEventListener("click", (e) => {
  const row = e.target.closest(".row");
  if (row) activate(state.results[Number(row.dataset.index)]);
});
list.addEventListener("mousemove", (e) => {
  const row = e.target.closest(".row");
  if (row && Number(row.dataset.index) !== state.selected) select(Number(row.dataset.index));
});
input.addEventListener("input", onInput);
input.addEventListener("keydown", onKeyDown);

async function init() {
  const { os } = await browser.runtime.getPlatformInfo();
  if (os !== "mac") {
    for (const k of document.querySelectorAll("kbd.accel")) k.textContent = "Ctrl";
  }
  await Promise.all([loadTabs(), loadHistory("", HISTORY_PRELOAD)]);
  update();
  input.focus();
}

init();
