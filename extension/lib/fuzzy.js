// Fuzzy match and ranking. Pure functions, no browser APIs, so Node can test them.

const SEPARATORS = new Set([" ", "-", "_", ".", "/", ":", "?", "#", "&", "=", "|", "(", ")", "[", "]", ","]);

const BONUS_FIRST_CHAR = 12;
const BONUS_WORD_START = 8;
const BONUS_CONSECUTIVE = 6;
const MATCH_BASE = 2;
const GAP_PENALTY = 1;
const MAX_GAP_PENALTY = 6;
const URL_WEIGHT = 0.75;

function isWordStart(text, i) {
  if (i === 0) return true;
  const prev = text[i - 1];
  if (SEPARATORS.has(prev)) return true;
  // camelCase boundary: "gitHub" -> "H" starts a word.
  const ch = text[i];
  return prev === prev.toLowerCase() && ch !== ch.toLowerCase();
}

// Greedy subsequence match from one start index. Returns score and indices, or null.
function matchFrom(token, text, lower, start) {
  const indices = [];
  let score = 0;
  let ti = start;
  for (let qi = 0; qi < token.length; qi++) {
    const found = lower.indexOf(token[qi], ti);
    if (found === -1) return null;
    const gap = qi === 0 ? 0 : found - ti;
    score += MATCH_BASE;
    if (found === 0) score += BONUS_FIRST_CHAR;
    if (isWordStart(text, found)) score += BONUS_WORD_START;
    if (qi > 0 && gap === 0) score += BONUS_CONSECUTIVE;
    score -= Math.min(gap * GAP_PENALTY, MAX_GAP_PENALTY);
    indices.push(found);
    ti = found + 1;
  }
  return { score, indices };
}

/**
 * Match one lowercase token against text as a subsequence.
 * Tries every start position of the first char and keeps the best score.
 */
export function matchToken(token, text) {
  if (!token) return { score: 0, indices: [] };
  if (!text) return null;
  const lower = text.toLowerCase();
  let best = null;
  let start = lower.indexOf(token[0]);
  while (start !== -1) {
    const m = matchFrom(token, text, lower, start);
    if (!m) break;
    if (!best || m.score > best.score) best = m;
    start = lower.indexOf(token[0], start + 1);
  }
  return best;
}

export function tokenize(query) {
  return query.trim().toLowerCase().split(/\s+/).filter(Boolean);
}

// Show the URL without the scheme and "www." for matching and display.
export function displayUrl(url) {
  return (url || "").replace(/^https?:\/\//, "").replace(/^www\./, "");
}

/**
 * Score an item ({title, url}) against query tokens.
 * Every token must match the title or the URL. Returns null on no match.
 */
export function scoreItem(tokens, item) {
  const title = item.title || "";
  const url = displayUrl(item.url);
  let total = 0;
  const titleHits = new Set();
  const urlHits = new Set();
  for (const token of tokens) {
    const t = matchToken(token, title);
    const u = matchToken(token, url);
    const ts = t ? t.score : -Infinity;
    const us = u ? u.score * URL_WEIGHT : -Infinity;
    // Drop weak matches: scattered letters with gaps and no word starts.
    if (Math.max(ts, us) <= MATCH_BASE * token.length) return null;
    if (ts >= us) {
      total += ts;
      t.indices.forEach((i) => titleHits.add(i));
    } else {
      total += us;
      u.indices.forEach((i) => urlHits.add(i));
    }
  }
  return { score: total, titleHits, urlHits };
}

function rankList(tokens, items, recencyKey) {
  const out = [];
  for (const item of items) {
    const m = scoreItem(tokens, item);
    if (m) out.push({ ...item, ...m });
  }
  out.sort((a, b) => b.score - a.score || (b[recencyKey] || 0) - (a[recencyKey] || 0));
  return out;
}

/**
 * Rank open tabs first, then history. History entries with a URL that is
 * already open as a tab are dropped.
 */
export function rank(query, tabs, history, { maxTabs = 30, maxHistory = 30 } = {}) {
  const tokens = tokenize(query);
  const openUrls = new Set(tabs.map((t) => t.url));
  const freshHistory = history.filter((h) => !openUrls.has(h.url));
  const tabHits = rankList(tokens, tabs, "lastAccessed").slice(0, maxTabs);
  const historyHits = rankList(tokens, freshHistory, "lastVisitTime").slice(0, maxHistory);
  return [
    ...tabHits.map((t) => ({ ...t, kind: "tab" })),
    ...historyHits.map((h) => ({ ...h, kind: "history" })),
  ];
}

const SCHEME = /^[a-z][a-z0-9+.-]*:/i;
const HOST_LIKE = /^(localhost|(\d{1,3}\.){3}\d{1,3}|([a-z0-9-]+\.)+[a-z]{2,})(:\d+)?([/?#].*)?$/i;

/**
 * Turn typed text into a URL if it looks like one, else return null.
 * "example.com/x" -> "https://example.com/x". Text with spaces is never a URL.
 * Only http(s): extensions cannot open privileged URLs such as about:config.
 */
export function toUrl(text) {
  const s = text.trim();
  if (!s || /\s/.test(s)) return null;
  if (/^https?:\/\//i.test(s)) return s;
  if (SCHEME.test(s) && !HOST_LIKE.test(s)) return null;
  if (HOST_LIKE.test(s)) return (/^(localhost|\d)/i.test(s) ? "http://" : "https://") + s;
  return null;
}
