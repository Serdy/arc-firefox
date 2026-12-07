# 0010 — Copy URL (Cmd+Shift+C)

Status: accepted
Date: 2026-11-27

## Context

In Arc, Cmd+Shift+C copies the URL of the current page and shows a small toast.
Firefox 160 on macOS binds Cmd+Shift+C to the DevTools element picker. DevTools adds the key
`key_inspectorMac` (`modifiers="accel,shift"`, `key="C"`) to `#devtoolsKeyset`, before `#mainKeyset`
(`moz-src:///devtools/startup/DevToolsStartup.sys.mjs`, `hookKeyShortcuts`). Cmd+Opt+C (`key_inspector`) is
the main Inspector key.

## Decision

`chrome/arc/arc-copy-url.uc.js` + `.uc.css`:

- A new keyset with one XUL key, `key_arcCopyUrl`: Cmd+Shift+C (`accel,shift` + `C`), `reserved="true"`.
- The script removes `key_inspectorMac` from `#devtoolsKeyset` (each DevTools key with the same combination). Then it detaches and attaches the keyset again,
  else Firefox keeps the old key (bug 832984). A `MutationObserver` does this again when DevTools adds its keyset again.
- Cmd+Opt+C stays the Inspector and its element picker. The picker button in the DevTools toolbar also stays.
- The copied text is `currentURI.spec` of the page, through `nsIClipboardHelper.copyString`. No change to the URL:
  the scheme, `www.`, the query and the fragment stay.
- A toast "Copied URL" with a link icon shows at the bottom centre of the content area for 1.5 s.
  It is a chrome element (`#arc-copy-toast`, `position: fixed`) over the page. It follows the browser theme
  (`prefers-color-scheme` of the chrome). With reduced motion, it has no animation.

## Where the key works

| Focus or state | Result |
|---|---|
| Web page, also a page that cancels `keydown` | Copies. `reserved="true"` keeps the key in the browser: the page does not get it. |
| `about:` pages (`about:preferences`, `about:robots`, ...) | Copies the `about:` URL. |
| PDF (pdf.js) | Copies the PDF URL (`file:` or `https:`), not the viewer URL. |
| Cmd+T or Cmd+L box open | Copies the URL of the current tab. The box stays open. |
| New tab (`about:newtab`) | Copies `about:newtab`. |
| Peek open (0009, `arc-peek.uc.js`) | Copies the Peek URL (`win.arcPeek.current.tab`). After the Peek closes, the key copies the tab URL again. |
| DevTools open, focus in the page or in the toolbox | Copies. The element picker does not start. |
| DevTools element picker active (started with Cmd+Opt+C) | DevTools stops the picker. Nothing is copied. Press the key again to copy. The DevTools page-side picker code gets the key first; we do not change DevTools. |

The Peek hook reads `win.arcPeek` when the key fires, so the load order of the scripts is not important.
Peek selects its tab, so the selected tab is the Peek tab too. The hook makes this explicit.

## Other platforms

The shortcut is `accel,shift` + `C`: Ctrl+Shift+C on Linux and Windows. There, Ctrl+Shift+C is `key_inspector`
(DevTools has no `key_inspectorMac`). The script removes each DevTools key with the same combination, so it removes
`key_inspector` there. Use Ctrl+Shift+I and the picker button in the toolbox instead. This project tests on macOS only.

## Tests

`uv run harness/copy_url_test.py` (local HTTP server and a PDF in a temp folder, no other network).
It sends real key presses: chrome-context keys (`ff key`) and, for a focused page, `nsITextInputProcessor`.
The chrome-context keys do not reach the page, so the "page cancels keydown" case needs the second kind.
Without `reserved="true"` that case fails (checked by hand).
The test reads the macOS clipboard and puts the old text back at the end.
On a branch without `arc-peek.uc.js`, the test uses a stand-in `win.arcPeek`. With 0009 merged, it opens a real Peek.
