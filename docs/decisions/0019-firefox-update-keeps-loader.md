# 0019 — A Firefox update keeps the loader

Status: accepted
Date: 2026-12-15

## Context

The README said: "A Firefox update replaces the app bundle and removes these files. Run install.sh again after each
update." A user updated Firefox, did not run `install.sh`, and all features kept working. Earlier, after 160 → 161,
the same user saw the loader gone. We do not know if that was an in-app update or a new `.dmg` install.

The loader is two files in the app bundle:

- `Contents/Resources/config.js`
- `Contents/Resources/defaults/pref/config-prefs.js`

## Test

All steps ran on copies of Firefox in `.ff-app/`, with throwaway profiles. No step touched `/Applications/Firefox.app`
or a real profile.

1. Download from archive.mozilla.org: `Firefox 161.0.dmg`, `firefox-161.0-162.0.partial.mar`,
   `firefox-162.0.complete.mar`. The SHA-256 sums match the Mozilla `SHA256SUMS` files.
2. Copy `Firefox.app` from the `.dmg`. Run `scripts/install.sh --app <copy> --profile <throwaway>`.
3. Apply the update with the `updater` of the bundle, with the arguments that `nsUpdateDriver.cpp` uses:
   - in place: `updater 3 <patch-dir> <app> <app> first`
   - staged: `updater 3 <patch-dir> <app> <patch-dir>/Updated.app first -1`, then the replace request at the next
     start: `updater 3 <patch-dir> <app> <patch-dir>/Updated.app first <pid>/replace`
   - Firefox itself: `update.mar`, `update.status` = `pending` and `update.version` in the update folder of the copy,
     then a start of the copy. Firefox runs the updater and starts again.
4. After each update: look for the two files. Start the copy with the harness and read `window.arcLoaderFiles`.

## Result

| Update path (161.0 → 162.0) | `config.js` | `config-prefs.js` | Scripts load on 162.0 |
|---|---|---|---|
| Partial MAR, in place | kept | kept | yes (28 files) |
| Complete MAR, in place | kept | kept | yes (28 files) |
| Partial MAR, staged, then replace | kept | kept | yes (28 files) |
| Complete MAR, staged, then replace | kept | kept | yes (28 files) |
| Partial MAR, applied by Firefox at start | kept | kept | yes (28 files) |
| New `.dmg` install (drag to Applications, replace) | removed | removed | no |

Why the in-app update keeps the files:

- The updater changes only the files in the MAR manifest (`updatev3.manifest`) and in `removed-files`.
  Our files are in neither list.
- The 162.0 manifest has `remove "Contents/Resources/defaults/pref/channel-prefs.js"` and
  `rmdir "Contents/Resources/defaults/pref/"`. `rmdir` removes only an empty folder. With `config-prefs.js` in it,
  the log shows `non-fatal error removing directory: Contents/Resources/defaults/pref/, rv: 0, err: 66` (ENOTEMPTY).
- A staged update first copies the full bundle into `Updated.app`, then applies the MAR to the copy. The replace
  request moves `Contents` aside and moves the staged `Contents` in. The copy has our files, so they stay.

A new `.dmg` install replaces the full `Firefox.app` folder, so it removes our files. A reinstall with another tool
(for example a package manager that copies a new `Firefox.app`) also replaces the folder. We did not test other tools.

## Decision

- The README says: an in-app update keeps the loader. A new `.dmg` install or a reinstall removes it.
- `scripts/install.sh --check` shows the state. It reads only: the two loader files in the app and the scripts in the
  profile. It compares each file with this repo. Exit 0 when all files are installed and up to date, else 1.
- After an update, a run of `install.sh` is still useful when the repo has new scripts. It is not necessary to bring
  the loader back after an in-app update.

## Costs and risks

- A future MAR can add a `remove` line for a file with our name, or an `rmrfdir` for `defaults/pref/`. Then an update
  removes the loader. `install.sh --check` shows it. Run the test again when an update looks wrong.
- When `config.js` is removed but `config-prefs.js` stays, Firefox does not start ("Failed to read the configuration
  file"). No update path that we tested does this. `--check` reports it as "broken".
- The headless start of step 3 (Firefox itself) does not keep `--headless` when the updater starts Firefox again.
  Run that step only with a throwaway profile.
- macOS App Management protects a bundle after its first launch. A copy can then refuse new files
  ("Operation not permitted"). Use a new copy for each test.
