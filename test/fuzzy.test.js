import { test } from "node:test";
import assert from "node:assert/strict";
import { matchToken, rank, toUrl, tokenize } from "../extension/lib/fuzzy.js";

test("matchToken matches a subsequence and returns indices", () => {
  const m = matchToken("gh", "GitHub");
  assert.deepEqual(m.indices, [0, 3]);
  assert.equal(matchToken("xyz", "GitHub"), null);
});

test("matchToken prefers word starts and runs", () => {
  const prefix = matchToken("exa", "Example Domain").score;
  const scattered = matchToken("exa", "next table").score;
  assert.ok(prefix > scattered);
});

test("tokenize splits on spaces and lowercases", () => {
  assert.deepEqual(tokenize("  Foo  BAR "), ["foo", "bar"]);
});

const tabs = [
  { id: 1, title: "Example Domain", url: "https://example.com/", lastAccessed: 2 },
  { id: 2, title: "MDN Web Docs", url: "https://developer.mozilla.org/", lastAccessed: 3 },
];
const history = [
  { title: "Example Domain", url: "https://example.com/" },
  { title: "Example Org", url: "https://example.org/" },
  { title: "Wikipedia", url: "https://en.wikipedia.org/" },
];

test("rank puts tabs before history and drops history that is open as a tab", () => {
  const r = rank("exam", tabs, history);
  assert.deepEqual(r.map((x) => [x.kind, x.url]), [
    ["tab", "https://example.com/"],
    ["history", "https://example.org/"],
  ]);
});

test("rank needs every token to match", () => {
  assert.equal(rank("mdn docs", tabs, history).length, 1);
  assert.equal(rank("mdn zzz", tabs, history).length, 0);
});

test("rank drops scattered weak matches", () => {
  const mdn = { title: "Browser extensions - Mozilla | MDN", url: "https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions" };
  const iana = { title: "Example Domains", url: "https://www.iana.org/help/example-domains" };
  const r = rank("iana", [mdn], [iana]);
  assert.deepEqual(r.map((x) => x.kind), ["history"]);
});

test("rank with an empty query lists tabs by recency", () => {
  const r = rank("", tabs, []);
  assert.deepEqual(r.map((x) => x.id), [2, 1]);
});

test("toUrl detects URLs and leaves search text alone", () => {
  assert.equal(toUrl("example.com"), "https://example.com");
  assert.equal(toUrl("example.com/a?b=1"), "https://example.com/a?b=1");
  assert.equal(toUrl("http://x.test"), "http://x.test");
  assert.equal(toUrl("localhost:3000"), "http://localhost:3000");
  assert.equal(toUrl("127.0.0.1:8080/x"), "http://127.0.0.1:8080/x");
  assert.equal(toUrl("firefox extensions"), null);
  assert.equal(toUrl("hello"), null);
  assert.equal(toUrl("about:config"), null);
  assert.equal(toUrl("javascript:alert(1)"), null);
});
