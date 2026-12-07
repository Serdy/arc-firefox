// arc-firefox: results of the floating urlbar. Used by floating-urlbar.uc.js.
//
// One module per process, so all browser windows share the providers and the muxer.
// A window marks a query as "floating" with `queryContext.muxer = MUXER_NAME`.
// Normal urlbar queries do not use this module.
//
// - ArcOpenTabsProvider: open tabs as "Switch to Tab" rows. Empty box: the visible tabs of the window
//   (the current space and its Essentials), most recent first, then frecent history pages. Only this
//   provider runs. Typed text: the tabs whose URL or title contains the text.
// - ArcCurrentPageProvider: the Cmd+L box before typing. Row 1 is the current page, selected.
//   Then at most MAX_TOP_SITES top sites of the new tab page, without the current site.
// - ArcTopHitProvider: the top hit for typed text. A site of an open tab of the current space, else the site from
//   history or bookmarks with the highest frecency. The host matches with or without "www.".
//   It autofills the full URL inline: the tab URL, or the page of that site with the highest
//   frecency ("ar" -> "ar|gocd.example.io/applications?x=1"). It does not use the Firefox
//   autofill thresholds or prefs.
// - ArcFloatingMuxer: the row order, like Arc. Top hit, one search row for the typed text,
//   open tabs and history, then at most 3 search suggestions. Only results from ALLOWED_PROVIDERS
//   show: no tab-to-search chips, no Firefox Suggest, no Firefox top sites rows. User prefs such as
//   browser.urlbar.showSearchSuggestionsFirst do not change this order.

import {
  UrlbarMuxer,
  UrlbarProvider,
  UrlbarUtils,
} from "moz-src:///browser/components/urlbar/UrlbarUtils.sys.mjs";
import { UrlbarSearchUtils } from "moz-src:///browser/components/urlbar/UrlbarSearchUtils.sys.mjs";
import { UrlbarResult } from "chrome://browser/content/urlbar/UrlbarResult.mjs";
import { UrlbarShared } from "chrome://browser/content/urlbar/UrlbarShared.mjs";

const { PrivateBrowsingUtils } = ChromeUtils.importESModule(
  "resource://gre/modules/PrivateBrowsingUtils.sys.mjs"
);
const { PlacesUtils } = ChromeUtils.importESModule("resource://gre/modules/PlacesUtils.sys.mjs");
const lazy = {};
ChromeUtils.defineESModuleGetters(lazy, {
  AboutNewTab: "resource:///modules/AboutNewTab.sys.mjs",
  TopSites: "resource:///modules/topsites/TopSites.sys.mjs",
});

export const MUXER_NAME = "ArcFloating";
// The window sets `queryContext.arcMode = CURRENT_TAB_MODE` for Cmd+L queries.
export const CURRENT_TAB_MODE = "current";
const TABS_PROVIDER = "ArcOpenTabs";
const CURRENT_PAGE_PROVIDER = "ArcCurrentPage";
const MAX_TOP_SITES = 4;
const TOP_HIT_PROVIDER = "ArcTopHit";
const STANDARD_MUXER = "UnifiedComplete";
const EMPTY_PAGES = new Set(["about:newtab", "about:home", "about:blank", "about:privatebrowsing"]);
const MAX_SUGGESTIONS = 3;

// The providers whose results the floating box shows for typed text.
const ALLOWED_PROVIDERS = new Set([
  TABS_PROVIDER,
  CURRENT_PAGE_PROVIDER,
  TOP_HIT_PROVIDER,
  "UrlbarProviderHeuristicFallback",
  "UrlbarProviderAutofill",
  "UrlbarProviderHistoryUrlHeuristic",
  "UrlbarProviderBookmarkKeywords",
  "UrlbarProviderAliasEngines",
  "UrlbarProviderTokenAliasEngines",
  "UrlbarProviderAboutPages",
  "UrlbarProviderPlaces",
  "UrlbarProviderOpenTabs",
  "UrlbarProviderInputHistory",
  "UrlbarProviderSearchSuggestions",
]);

// Floating queries run only these providers (`queryContext.providers`). Firefox waits for the
// isActive() of every provider of a query before it starts one. Other Firefox providers (semantic
// history, Firefox Suggest) can wait a long time there with a real profile, and the list then keeps
// the rows of the empty box. See docs/decisions/0016-urlbar-suggest.md, "Fix: only our providers".
export const FLOATING_PROVIDERS = Object.freeze([...ALLOWED_PROVIDERS]);

const { RESULT_TYPE, RESULT_SOURCE, RESULT_GROUP, PROVIDER_TYPE } = UrlbarShared;

// Query.add() gives ids to provider results. Results made in the muxer get ids from this
// range, so they do not clash.
let nextId = 1e9;

function tabUrl(tab) {
  return tab.linkedBrowser.currentURI?.spec ?? "";
}

// Do not read tab.isEmpty first. It throws for an unloaded (lazy) blank tab: that tab has no
// browsingContext. A throw here stopped every floating query (PR #23 feedback).
function isEmptyTab(tab) {
  if (EMPTY_PAGES.has(tabUrl(tab))) {
    return true;
  }
  try {
    return tab.isEmpty;
  } catch {
    return false;
  }
}

function own(result, providerName) {
  result.id = nextId++;
  result.providerName = providerName;
  result.providerType = PROVIDER_TYPE.PROFILE;
  return result;
}

function tabResult(tab, { heuristic = false, autofill } = {}) {
  return own(
    new UrlbarResult({
      type: RESULT_TYPE.TAB_SWITCH,
      source: RESULT_SOURCE.TABS,
      heuristic,
      autofill,
      // Without a group, the muxer logs an error for a heuristic from an unknown provider.
      group: heuristic ? RESULT_GROUP.HEURISTIC_FALLBACK : undefined,
      payload: {
        url: tabUrl(tab),
        title: tab.label,
        icon: tab.image || undefined,
        userContext: UrlbarUtils.getUserContextData(tab.userContextId),
      },
    }),
    TABS_PROVIDER
  );
}

function byLastAccessed(a, b) {
  return b.lastAccessed - a.lastAccessed;
}

function browserWindows(isPrivate) {
  const out = [];
  for (const win of Services.wm.getEnumerator("navigator:browser")) {
    if (win.gBrowser && !win.closed && PrivateBrowsingUtils.isWindowPrivate(win) === isPrivate) {
      out.push(win);
    }
  }
  return out;
}

// Open tabs of all windows with the same privacy, without the current tab and empty tabs.
function openTabs(context) {
  return browserWindows(!!context.isPrivate)
    .flatMap((win) => win.gBrowser.tabs)
    .filter((tab) => !tab.closing && !tab.selected && !isEmptyTab(tab));
}

// Open tabs that the top hit can switch to: the tabs of the current space, no Essentials (0017).
// The window gives the test (`queryContext.arcTopHitTab`).
function topHitTabs(context) {
  const test = context.arcTopHitTab;
  return openTabs(context).filter((tab) => {
    try {
      return !test || test(tab);
    } catch {
      return false;
    }
  });
}

function stripUrl(url) {
  return (url || "")
    .replace(/^[a-z]+:\/\//i, "")
    .replace(/^www\./i, "")
    .replace(/\/$/, "")
    .toLowerCase();
}

function hostOf(url) {
  try {
    return new URL(url).host.toLowerCase();
  } catch {
    return "";
  }
}

function stripWww(host) {
  return host.replace(/^www\./, "");
}

function typedText(context) {
  return (context.searchString || "").trim();
}

// The typed text can autofill a host: one word, no scheme, no path.
function hostPrefix(context) {
  const text = typedText(context).toLowerCase();
  if (!text || /[\s/:?#@]/.test(text)) {
    return "";
  }
  return text;
}

// The host to show for a typed prefix, or "". "pra" and www.pravda.com.ua give "pravda.com.ua".
// "www.pra" keeps the "www.".
function fixedHost(host, prefix) {
  if (host.startsWith(prefix)) {
    return prefix.startsWith("www.") || !host.startsWith("www.") ? host : stripWww(host);
  }
  if (!prefix.startsWith("www.") && stripWww(host).startsWith(prefix)) {
    return stripWww(host);
  }
  return "";
}

// The URL text after the host: path, query and hash. A root path ("/") gives "".
function urlRest(url) {
  try {
    const u = new URL(url);
    const rest = u.pathname + u.search + u.hash;
    return rest === "/" ? "" : rest;
  } catch {
    return "";
  }
}

// Inline autofill of the full URL: the fixed host, then the path of `url`.
function autofillData(context, host, url) {
  const full = host + urlRest(url);
  const value = context.searchString + full.substring(context.searchString.length);
  return {
    type: "url",
    value,
    selectionStart: context.searchString.length,
    selectionEnd: value.length,
  };
}

function isFloating(context) {
  return context.muxer === MUXER_NAME && !context.searchMode;
}

// The Cmd+L box before typing.
function isCurrentPageList(context) {
  return isFloating(context) && context.arcMode === CURRENT_TAB_MODE && !typedText(context);
}

class ArcOpenTabsProvider extends UrlbarProvider {
  get name() {
    return TABS_PROVIDER;
  }

  get type() {
    return PROVIDER_TYPE.PROFILE;
  }

  getPriority(context) {
    // Empty box: higher than every Firefox provider, so only this one runs.
    return typedText(context) ? 0 : 100;
  }

  async isActive(context) {
    return isFloating(context) && !isCurrentPageList(context);
  }

  async startQuery(context, addCallback, controller) {
    const text = typedText(context).toLowerCase();
    if (!text) {
      const win = controller?.browserWindow ?? Services.wm.getMostRecentBrowserWindow();
      if (!win?.gBrowser) {
        return;
      }
      // Hidden tabs belong to other spaces or grids, or are a Peek page.
      const tabs = win.gBrowser.tabs
        .filter((tab) => !tab.selected && !tab.closing && !tab.hidden && !isEmptyTab(tab))
        .sort(byLastAccessed)
        .slice(0, context.maxResults);
      // Row 1 is a heuristic, so the view selects it without a change to the input text.
      tabs.forEach((tab, i) => addCallback(this, tabResult(tab, { heuristic: i === 0 })));
      const free = context.maxResults - tabs.length;
      if (free <= 0) {
        return;
      }
      const instance = this.queryInstance;
      const skip = new Set(openTabs(context).map((tab) => stripUrl(tabUrl(tab))));
      skip.add(stripUrl(tabUrl(win.gBrowser.selectedTab)));
      const pages = await frecentPages(free, skip);
      if (instance !== this.queryInstance) {
        return;
      }
      pages.forEach((page, i) => addCallback(this, historyResult(page, { heuristic: !tabs.length && i === 0 })));
      return;
    }
    const prefix = hostPrefix(context);
    const seen = new Set();
    const tabs = openTabs(context)
      .filter((tab) => stripUrl(tabUrl(tab)).includes(text) || tab.label.toLowerCase().includes(text))
      .map((tab) => ({ tab, hostMatch: !!prefix && !!fixedHost(hostOf(tabUrl(tab)), prefix) }))
      .sort((a, b) => b.hostMatch - a.hostMatch || byLastAccessed(a.tab, b.tab));
    for (const { tab } of tabs) {
      const url = tabUrl(tab);
      if (!seen.has(url)) {
        seen.add(url);
        addCallback(this, tabResult(tab));
      }
    }
  }
}

const FRECENT_SQL = `
  SELECT url, title FROM moz_places
  WHERE frecency > 0 AND hidden = 0 AND last_visit_date NOT NULL
    AND (url BETWEEN 'http://' AND 'http:/~' OR url BETWEEN 'https://' AND 'https:/~')
  ORDER BY frecency DESC, last_visit_date DESC
  LIMIT :limit`;

// History pages with the highest frecency (recent and frequent visits), without the URLs in `skip`.
async function frecentPages(count, skip) {
  const db = await PlacesUtils.promiseLargeCacheDBConnection();
  const rows = await db.executeCached(FRECENT_SQL, { limit: count + skip.size + 20 });
  const out = [];
  for (const row of rows) {
    const url = row.getResultByName("url");
    const key = stripUrl(url);
    if (skip.has(key)) {
      continue;
    }
    skip.add(key);
    out.push({ url, title: row.getResultByName("title") });
    if (out.length >= count) {
      break;
    }
  }
  return out;
}

function historyResult({ url, title }, { heuristic = false, autofill } = {}) {
  return own(
    new UrlbarResult({
      type: RESULT_TYPE.URL,
      source: RESULT_SOURCE.HISTORY,
      heuristic,
      autofill,
      group: heuristic ? RESULT_GROUP.HEURISTIC_FALLBACK : undefined,
      payload: { url, title: title || stripUrl(url), icon: UrlbarShared.getIconForUrl(url) },
    }),
    autofill ? TOP_HIT_PROVIDER : TABS_PROVIDER
  );
}

// The sites of the new tab page: pinned sites, then frecent sites. Firefox's top sites
// provider reads the same list.
async function topSites() {
  const sites = Services.prefs.getBoolPref("browser.topsites.component.enabled", false)
    ? await lazy.TopSites.getSites()
    : lazy.AboutNewTab.getTopSites();
  return (sites ?? []).filter((site) => site?.url && !site.sponsored_position && !site.searchTopSite);
}

class ArcCurrentPageProvider extends UrlbarProvider {
  get name() {
    return CURRENT_PAGE_PROVIDER;
  }

  get type() {
    return PROVIDER_TYPE.PROFILE;
  }

  // Higher than every Firefox provider, so only this one runs.
  getPriority() {
    return 100;
  }

  async isActive(context) {
    return isCurrentPageList(context);
  }

  async startQuery(context, addCallback, controller) {
    const instance = this.queryInstance;
    const win = controller?.browserWindow ?? Services.wm.getMostRecentBrowserWindow();
    const tab = win?.gBrowser?.selectedTab;
    if (!tab) {
      return;
    }
    const url = tabUrl(tab);
    // Row 1 is a heuristic, so the view selects it. Enter loads the page again in this tab.
    addCallback(
      this,
      own(
        new UrlbarResult({
          type: RESULT_TYPE.URL,
          source: RESULT_SOURCE.TABS,
          heuristic: true,
          group: RESULT_GROUP.HEURISTIC_FALLBACK,
          payload: { url, title: tab.label || url, icon: tab.image || undefined },
        }),
        CURRENT_PAGE_PROVIDER
      )
    );
    const sites = await topSites();
    if (instance !== this.queryInstance) {
      return;
    }
    const seen = new Set([stripWww(hostOf(url))]);
    let count = 0;
    for (const site of sites) {
      const host = stripWww(hostOf(site.url));
      if (!host || seen.has(host) || count >= MAX_TOP_SITES) {
        continue;
      }
      seen.add(host);
      count++;
      addCallback(
        this,
        own(
          new UrlbarResult({
            type: RESULT_TYPE.URL,
            source: RESULT_SOURCE.HISTORY,
            payload: {
              url: site.url,
              title: site.label || site.title || site.hostname || host,
              icon: UrlbarShared.getIconForUrl(site.url),
            },
          }),
          CURRENT_PAGE_PROVIDER
        )
      );
    }
  }
}

// The origin with the highest frecency, and its page with the highest frecency.
const TOP_PAGE_SQL = `
  SELECT o.prefix, o.host,
    (SELECT p.url FROM moz_places p WHERE p.origin_id = o.id AND p.hidden = 0
     ORDER BY p.frecency DESC, p.last_visit_date DESC LIMIT 1) AS url,
    (SELECT p.title FROM moz_places p WHERE p.origin_id = o.id AND p.hidden = 0
     ORDER BY p.frecency DESC, p.last_visit_date DESC LIMIT 1) AS title
  FROM moz_origins o
  WHERE o.host LIKE :prefix ESCAPE '/' OR o.host LIKE :wwwPrefix ESCAPE '/'
  ORDER BY o.frecency DESC
  LIMIT 1`;

function likePattern(text) {
  return text.replace(/[/%_]/g, "/$&") + "%";
}

class ArcTopHitProvider extends UrlbarProvider {
  get name() {
    return TOP_HIT_PROVIDER;
  }

  // A heuristic provider: the first results wait for it, so the top hit is row 1 at once.
  get type() {
    return PROVIDER_TYPE.HEURISTIC;
  }

  async isActive(context) {
    return isFloating(context) && !!context.allowAutofill && !!hostPrefix(context);
  }

  async startQuery(context, addCallback) {
    const instance = this.queryInstance;
    const prefix = hostPrefix(context);
    const tab = topHitTabs(context)
      .filter((t) => fixedHost(hostOf(tabUrl(t)), prefix))
      .sort(byLastAccessed)[0];
    if (tab) {
      const host = fixedHost(hostOf(tabUrl(tab)), prefix);
      const autofill = autofillData(context, host, tabUrl(tab));
      addCallback(this, tabResult(tab, { heuristic: true, autofill }));
      return;
    }
    const db = await PlacesUtils.promiseLargeCacheDBConnection();
    const rows = await db.executeCached(TOP_PAGE_SQL, {
      prefix: likePattern(prefix),
      wwwPrefix: likePattern("www." + prefix),
    });
    if (instance !== this.queryInstance || !rows.length) {
      return;
    }
    const row = rows[0];
    const host = fixedHost(row.getResultByName("host"), prefix);
    // The origin has no visible page (only redirects): use its root.
    const url = row.getResultByName("url") || row.getResultByName("prefix") + row.getResultByName("host") + "/";
    const title = row.getResultByName("title") || host;
    addCallback(this, historyResult({ url, title }, { heuristic: true, autofill: autofillData(context, host, url) }));
  }
}

// The open tab for a Firefox autofill result, or null. An origin autofill matches any tab
// on that site. A URL autofill ("iana.org/help") matches tabs under that URL.
function tabForAutofill(result, context) {
  const url = result.payload.url;
  const host = stripWww(hostOf(url));
  if (!host) {
    return null;
  }
  const prefix = stripUrl(url);
  const isOrigin = result.autofill?.type === "origin" || prefix === host;
  const matches = (tab) =>
    isOrigin ? stripWww(hostOf(tabUrl(tab))) === host : stripUrl(tabUrl(tab)).startsWith(prefix);
  return topHitTabs(context).filter(matches).sort(byLastAccessed)[0] ?? null;
}

function searchRow(context) {
  const engine = UrlbarSearchUtils.getDefaultEngine(context.isPrivate);
  if (!engine) {
    return null;
  }
  const query = typedText(context);
  return own(
    new UrlbarResult({
      type: RESULT_TYPE.SEARCH,
      source: RESULT_SOURCE.SEARCH,
      payload: { engine: engine.name, icon: UrlbarShared.ICON.SEARCH_GLASS, query, title: query },
    }),
    TOP_HIT_PROVIDER
  );
}

function resultKey(result) {
  return result.type === RESULT_TYPE.SEARCH
    ? "search:" + (result.payload.suggestion || result.payload.query || "").toLowerCase()
    : "url:" + stripUrl(result.payload.url);
}

class ArcFloatingMuxer extends UrlbarMuxer {
  #standard;
  // The muxer sorts each query many times (once per chunk of results). Rows made here are
  // reused, so the view does not redraw them.
  #made = new WeakMap();

  constructor(standard) {
    super();
    this.#standard = standard;
  }

  get name() {
    return MUXER_NAME;
  }

  #make(context, key, fn) {
    let made = this.#made.get(context);
    if (!made) {
      made = new Map();
      this.#made.set(context, made);
    }
    if (!made.has(key)) {
      made.set(key, fn());
    }
    return made.get(key);
  }

  // An error in our sort must not stop the query: the view then keeps the old rows.
  // Use the standard order in that case.
  sort(context, unsortedResults) {
    try {
      this.#sort(context, unsortedResults);
    } catch (e) {
      console.error("arc urlbar: floating muxer", e);
      this.#standard.sort(context, unsortedResults.filter((r) => ALLOWED_PROVIDERS.has(r.providerName)));
    }
  }

  #sort(context, unsortedResults) {
    if (isCurrentPageList(context)) {
      // Keep the provider order: the current page, then the top sites.
      const rows = unsortedResults.filter((r) => r.providerName === CURRENT_PAGE_PROVIDER);
      rows.sort((a, b) => b.heuristic - a.heuristic);
      context.results = rows.slice(0, context.maxResults);
      context.heuristicResult = context.results[0]?.heuristic ? context.results[0] : undefined;
      // Firefox 161: the view shows at most maxResultsActual rows at once. The standard muxer sets it.
      // When it is undefined, new rows start hidden and the view does not select row 1.
      context.maxResultsActual = context.maxResults;
      return;
    }
    if (!typedText(context) || context.searchMode) {
      this.#standard.sort(context, unsortedResults);
      return;
    }
    const allowed = unsortedResults.filter((r) => ALLOWED_PROVIDERS.has(r.providerName));
    // The standard muxer picks the Firefox heuristic (search, URL or Firefox autofill).
    this.#standard.sort(context, allowed);
    const firefoxTop = context.results[0]?.heuristic ? context.results[0] : null;

    let top = allowed.find((r) => r.providerName === TOP_HIT_PROVIDER && r.heuristic) ?? firefoxTop;
    if (top && top === firefoxTop && top.autofill && top.type === RESULT_TYPE.URL) {
      const tab = tabForAutofill(top, context);
      if (tab) {
        const autofill = top.autofill;
        top = this.#make(context, `tab ${tabUrl(tab)} ${autofill.value}`, () =>
          tabResult(tab, { heuristic: true, autofill })
        );
      }
    }

    const rows = [];
    const seen = new Set();
    if (top) {
      rows.push(top);
      seen.add(resultKey(top));
    }
    if (top?.type !== RESULT_TYPE.SEARCH) {
      const search = this.#make(context, "search", () => searchRow(context));
      if (search) {
        rows.push(search);
      }
    }
    seen.add("search:" + typedText(context).toLowerCase());

    const rest = allowed.filter((r) => !r.heuristic);
    const tabs = rest.filter((r) => r.type === RESULT_TYPE.TAB_SWITCH);
    tabs.sort((a, b) => (b.providerName === TABS_PROVIDER) - (a.providerName === TABS_PROVIDER));
    // Open tabs come first, so a history row for an open tab is a duplicate and drops out.
    const pages = [...tabs, ...rest.filter((r) => r.type === RESULT_TYPE.URL)].filter((r) => {
      const key = resultKey(r);
      if (seen.has(key)) {
        return false;
      }
      seen.add(key);
      return true;
    });
    const suggestions = rest.filter((r) => {
      if (r.type !== RESULT_TYPE.SEARCH || !r.payload.suggestion || seen.has(resultKey(r))) {
        return false;
      }
      seen.add(resultKey(r));
      return true;
    });

    const free = context.maxResults - rows.length;
    const suggestionCount = Math.min(suggestions.length, pages.length ? MAX_SUGGESTIONS : free);
    rows.push(...pages.slice(0, Math.max(0, free - suggestionCount)));
    rows.push(...suggestions.slice(0, suggestionCount));
    context.results = rows.slice(0, context.maxResults);
    context.heuristicResult = context.results[0]?.heuristic ? context.results[0] : undefined;
  }
}

const registered = new WeakSet();

// Adds the providers and the muxer to a ProvidersManager once.
export function register(manager) {
  if (registered.has(manager)) {
    return;
  }
  const standard = manager.muxers.get(STANDARD_MUXER);
  if (!standard) {
    throw new Error(`arc: no ${STANDARD_MUXER} muxer`);
  }
  manager.registerMuxer(new ArcFloatingMuxer(standard));
  manager.registerProvider(new ArcOpenTabsProvider());
  manager.registerProvider(new ArcTopHitProvider());
  manager.registerProvider(new ArcCurrentPageProvider());
  registered.add(manager);
}
