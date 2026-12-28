// Test only: a loader script for the throwaway profile. pin_restore_test.py copies it to <profile>/chrome/arc/.
// Firefox restores the tabs of a window before the delayed startup of that window. The loader runs our scripts
// at the end of the delayed startup, so the first window can run them before the other windows do.
// This script always makes that order: the other windows start after the first window saved its pins.
// The pref arc.test.heldWindows counts the held windows.
"use strict";
(function slowWindow(win) {
  const PREF = "arc.test.heldWindows";
  const MAX_HOLD_MS = 5000;
  const started = [...Services.wm.getEnumerator("navigator:browser")].filter(
    (w) => w.gBrowserInit?.delayedStartupFinished
  );
  if (started.length > 1) {
    return;
  }
  Services.prefs.setIntPref(PREF, 0);

  function hold(other) {
    const init = other.gBrowserInit;
    if (!init?._boundDelayedStartup) {
      return;
    }
    init._cancelDelayedStartup();
    const end = Date.now() + MAX_HOLD_MS;
    const timer = win.setInterval(() => {
      const pins = win.arcPinRestore;
      if (pins?.store.get(pins.key) || Date.now() > end) {
        win.clearInterval(timer);
        Services.prefs.setIntPref(PREF, Services.prefs.getIntPref(PREF, 0) + 1);
        init._delayedStartup();
      }
    }, 50);
  }
  const observer = {
    observe(other) {
      // The system group runs after gBrowserInit handled "load" and before the first paint.
      other.addEventListener("load", () => hold(other), { once: true, mozSystemGroup: true });
    },
  };
  Services.obs.addObserver(observer, "domwindowopened");
  win.addEventListener("unload", () => Services.obs.removeObserver(observer, "domwindowopened"), { once: true });
})(this);
