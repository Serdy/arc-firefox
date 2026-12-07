// arc-firefox: Live Folders, the network part. UI and tabs: arc-folders.uc.js. Decision: docs/decisions/0006-folders.md.
// Shared module (resource://arc-firefox/arc-live-folders.sys.mjs). Firefox loads it once per process.
//
// - fetchPulls(): reads the github.com pull request list with the user's Firefox session (cookies) and returns
//   the open pull requests. It uses no token and stores no credentials.
// - Requests go only to https://github.com. A redirect to another host is refused.
//   Tests set the pref arc.livefolders.github.testBase to a local mock server. The module accepts only
//   http(s)://127.0.0.1 or http(s)://localhost there.
// - parsePulls() reads the HTML page (links to /<owner>/<repo>/pull/<n>) or a JSON payload.

const { NetUtil } = ChromeUtils.importESModule("resource://gre/modules/NetUtil.sys.mjs");

export const GITHUB = "https://github.com";
export const TEST_BASE_PREF = "arc.livefolders.github.testBase";
export const MAX_BYTES = 5 * 1024 * 1024;
export const TIMEOUT_MS = 30000;
const MAX_DEPTH = 24;

// The filters of a GitHub pull request folder. Each one is a search on github.com/pulls.
export const PULL_FILTERS = [
  { key: "authored", label: "Created by Me", query: "author:@me" },
  { key: "reviewRequested", label: "Review Requested", query: "review-requested:@me" },
  { key: "assigned", label: "Assigned to Me", query: "assignee:@me" },
];
export const DEFAULT_PULL_OPTIONS = { authored: true, reviewRequested: true, assigned: true };

// https://github.com, or a local test server from the test pref.
export function githubBase() {
  const test = Services.prefs.getStringPref(TEST_BASE_PREF, "");
  if (test) {
    try {
      const url = new URL(test);
      if (/^https?:$/.test(url.protocol) && ["127.0.0.1", "localhost"].includes(url.hostname)) {
        return url.origin;
      }
    } catch {}
  }
  return GITHUB;
}

export function loginUrl() {
  return `${githubBase()}/login`;
}

export function pullQueries(options = DEFAULT_PULL_OPTIONS) {
  const base = "is:open is:pr archived:false sort:updated-desc";
  return PULL_FILTERS.filter((f) => options?.[f.key]).map((f) => `${base} ${f.query}`);
}

// One GET with the cookies of the user's github.com session (not private). userContextId: the container of the
// folder's space (0013), 0 = no container. Returns {status, url (after redirects), text}. Throws on a network error.
export function fetchText(url, { timeout = TIMEOUT_MS, userContextId = 0 } = {}) {
  const uri = Services.io.newURI(url);
  const origin = uri.prePath;
  const principal = Services.scriptSecurityManager.createContentPrincipal(uri, userContextId ? { userContextId } : {});
  const channel = NetUtil.newChannel({
    uri,
    loadingPrincipal: principal,
    triggeringPrincipal: principal,
    securityFlags: Ci.nsILoadInfo.SEC_ALLOW_CROSS_ORIGIN_SEC_CONTEXT_IS_NULL | Ci.nsILoadInfo.SEC_COOKIES_INCLUDE,
    // TYPE_DOCUMENT would take the principal of a loading node; there is none here.
    contentPolicyType: Ci.nsIContentPolicy.TYPE_SAVEAS_DOWNLOAD,
  }).QueryInterface(Ci.nsIHttpChannel);
  channel.setRequestHeader("Accept", "text/html", false);
  channel.loadFlags |= Ci.nsIRequest.LOAD_BYPASS_CACHE;
  // Follow redirects only on the same origin (for example /pulls -> /login).
  channel.notificationCallbacks = {
    QueryInterface: ChromeUtils.generateQI(["nsIInterfaceRequestor", "nsIChannelEventSink"]),
    getInterface(iid) {
      return this.QueryInterface(iid);
    },
    asyncOnChannelRedirect(oldChannel, newChannel, flags, callback) {
      if (newChannel.URI.prePath !== origin) {
        oldChannel.cancel(Cr.NS_ERROR_ABORT);
        throw Components.Exception("redirect to another host", Cr.NS_ERROR_ABORT);
      }
      callback.onRedirectVerifyCallback(Cr.NS_OK);
    },
  };

  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    let status = 0;
    const timer = Cc["@mozilla.org/timer;1"].createInstance(Ci.nsITimer);
    timer.initWithCallback(() => channel.cancel(Cr.NS_ERROR_NET_TIMEOUT), timeout, Ci.nsITimer.TYPE_ONE_SHOT);
    channel.asyncOpen({
      onStartRequest(request) {
        try {
          status = request.QueryInterface(Ci.nsIHttpChannel).responseStatus;
        } catch {
          status = 0;
        }
      },
      onDataAvailable(request, stream, offset, count) {
        size += count;
        if (size > MAX_BYTES) {
          request.cancel(Cr.NS_ERROR_FILE_TOO_BIG);
          return;
        }
        chunks.push(NetUtil.readInputStream(stream, count));
      },
      onStopRequest(request, result) {
        timer.cancel();
        if (!Components.isSuccessCode(result)) {
          reject(Components.Exception("GitHub request failed", result));
          return;
        }
        const bytes = new Uint8Array(size);
        let at = 0;
        for (const chunk of chunks) {
          bytes.set(new Uint8Array(chunk), at);
          at += chunk.byteLength;
        }
        resolve({ status, url: channel.URI.spec, text: new TextDecoder("utf-8").decode(bytes) });
      },
    });
  });
}

const PULL_PATH = /^\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/pull\/(\d+)\/?$/;

// A pull request URL on the GitHub host -> {id: "owner/repo#12", url}, else null.
export function pullFromUrl(href, base = githubBase()) {
  try {
    const url = new URL(href, base);
    const match = url.origin === new URL(base).origin && url.pathname.match(PULL_PATH);
    if (!match) {
      return null;
    }
    return { id: `${match[1]}#${match[2]}`, url: `${url.origin}/${match[1]}/pull/${match[2]}` };
  } catch {
    return null;
  }
}

// JSON: any object with a pull request URL (permalink or url) and a title, depth first.
function pullsFromJson(data, base) {
  const out = [];
  const visit = (node, depth) => {
    if (!node || typeof node !== "object" || depth > MAX_DEPTH) {
      return;
    }
    if (!Array.isArray(node)) {
      const link = typeof node.permalink === "string" ? node.permalink : node.url;
      const pull = typeof link === "string" && typeof node.title === "string" ? pullFromUrl(link, base) : null;
      if (pull) {
        out.push({ ...pull, title: node.title.trim() });
        return;
      }
    }
    for (const value of Array.isArray(node) ? node : Object.values(node)) {
      visit(value, depth + 1);
    }
  };
  visit(data, 0);
  return out;
}

// The page of a logged-out user: GitHub sends the login page, or a page with an empty "user-login" meta tag.
export function isLoggedOut({ status, url, text }, doc = null) {
  if ([401, 403, 404].includes(status)) {
    return true;
  }
  try {
    if (/^\/(login|session)\b/.test(new URL(url).pathname)) {
      return true;
    }
  } catch {}
  const meta = doc?.querySelector?.('meta[name="user-login"]');
  return !!meta && !meta.getAttribute("content");
}

// HTML or JSON text -> [{id, url, title}] in page order, one entry per pull request.
// parser: a DOMParser (the module has no window; the caller gives one).
export function parsePulls(text, parser, base = githubBase()) {
  let items = [];
  const trimmed = text.trimStart();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      items = pullsFromJson(JSON.parse(trimmed), base);
    } catch {}
  } else {
    const doc = parser.parseFromString(text, "text/html");
    const links = [...doc.querySelectorAll("a[href]")];
    // Prefer the title links of the list rows. Other links (files, commits, comments) do not match the path.
    const rowLinks = links.filter(
      (a) => a.getAttribute("data-hovercard-type") === "pull_request" || /^issue_\d+/.test(a.id)
    );
    for (const a of rowLinks.length ? rowLinks : links) {
      const pull = pullFromUrl(a.getAttribute("href"), base);
      const title = a.textContent.replace(/\s+/g, " ").trim();
      if (pull && title) {
        items.push({ ...pull, title });
      }
    }
  }
  const seen = new Set();
  return items.filter((item) => !seen.has(item.id) && seen.add(item.id));
}

// The open pull requests for the folder options.
// Returns {status: "ok", items} | {status: "logged-out"} | {status: "no-filter"} | {status: "error", message}.
export async function fetchPulls(options, parser, { userContextId = 0 } = {}) {
  const queries = pullQueries(options);
  if (!queries.length) {
    return { status: "no-filter" };
  }
  const base = githubBase();
  const merged = new Map();
  try {
    for (const query of queries) {
      const url = new URL("/pulls", base);
      url.searchParams.set("q", query);
      const response = await fetchText(url.href, { userContextId });
      const doc = response.text.trimStart().startsWith("<") ? parser.parseFromString(response.text, "text/html") : null;
      if (isLoggedOut(response, doc)) {
        return { status: "logged-out" };
      }
      if (response.status !== 200) {
        return { status: "error", message: `GitHub answered ${response.status}` };
      }
      for (const item of parsePulls(response.text, parser, base)) {
        if (!merged.has(item.id)) {
          merged.set(item.id, item);
        }
      }
    }
  } catch (e) {
    return { status: "error", message: e?.message || String(e) };
  }
  return { status: "ok", items: [...merged.values()] };
}
