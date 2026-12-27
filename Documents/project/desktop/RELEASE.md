# Releasing a new version of Climby

> **The version number lives in one place.** Change it in `package.json`, then
> read `X.Y.Z` below as that number. If the two disagree, the update is simply
> never offered to anyone — the updater looks for exactly that number.

From **1.0.2** on, Climby updates itself: on launch it checks GitHub Releases,
downloads the new version quietly in the background, and asks the student to
restart.

**About users still on 1.0.1:** they will not update by themselves. 1.0.1 was
built before the app had an updater — it doesn't know where to look. Anyone on
it has to install X.Y.Z by hand **one last time**. After that everything is
automatic. A ready-to-paste message for them is at the bottom.

---

## 1. Before releasing

1. Check that everything works: `python -m pytest -q` in the project folder.
2. Raise the version in `desktop/package.json` → `"version"`.
   The rule is simple: a fix → `X.Y.Z+1`, a new feature → `1.Y+1.0`.
   **The number must be greater than the previous one, or the app won't see
   the update.**
3. Commit that change.
4. `npm audit` in `desktop/` should show no high or critical findings.
   `package.json` holds one override, `"tar": "^8.0.2"`: electron-builder 26
   still asks for tar 7, which has a run of path-escape advisories fixed only
   in 8. The Linux AppImage builds and `smoke.js` passes with it (Dec 2026);
   drop the override once electron-builder depends on tar 8 itself. The
   moderate findings left all sit in electron-builder's own packaging chain,
   and npm's only "fix" for them is a downgrade to electron-builder 24.

## 2. Building

```
cd desktop
npm run dist            # Windows: installer + portable
npm run smoke           # then: boot the built app and walk every screen (see below)
npm run dist:linux      # Linux: AppImage — Linux/macOS only; on Windows use the workflow (§6)
npm run dist:store      # Microsoft Store package (see §5)
```

`desktop/dist/` then contains:

| File | What it's for |
|---|---|
| `Climby-Setup-X.Y.Z.exe` | the installer — this is what a person downloads |
| `Climby-Setup-X.Y.Z.exe.blockmap` | lets the next update download only the difference (a few MB instead of 100) |
| `latest.yml` | where the Windows app looks for the newest version |
| `Climby-X.Y.Z-portable.exe` | no-install variant; **does not update itself** |
| `Climby-X.Y.Z.AppImage` | Linux; runs on any distribution, updates itself |
| `latest-linux.yml` | where the Linux app looks for the newest version |
| `Climby-X.Y.Z-store.appx` | for the Microsoft Store only; not for GitHub Releases |

### Before uploading: `npm run smoke`

The test suite never launches the built app and never sees a real camera —
which is how a focus session could throw on every frame for weeks with every
test green. `smoke.js` starts `dist/win-unpacked/Climby.exe`, opens every
screen in both themes, the chat, Settings, and (with a camera) runs a
twelve-second focus session, failing on the first page error. Set
`SMOKE_EMAIL` and `SMOKE_PASSWORD` to sign into a real account first;
without them it walks with whatever session the app already has. Do not
publish a build it doesn't pass.

## 3. Publishing

### Option A — GitHub builds and publishes it (use this one)

`.github/workflows/release.yml` builds the Windows app on GitHub's own Windows
machine, so you need no token and can skip §2. Section 1 still comes first: the
version in `package.json`, its notes in `release-notes/X.Y.Z.md`, and both on
`main`.

1. GitHub → Actions → *Release* → **Run workflow**, type the version, leave
   *Publish it for everyone* **off**. This runs the test suite, builds, checks
   that `latest.yml` matches the installer and walks every screen of the built
   app as a guest (not the chat, messages or a focus session: those need an
   account). The files are kept with the run for 7 days. To try them, use the
   portable one: an installed test build already carries the new number and is
   not offered the real release.
2. Run it again with *Publish it for everyone* **on**. It repeats all of that
   and then publishes: every file is uploaded first and the release appears
   last, with the notes filled in. The Linux build follows by itself. Don't
   push to `main` while it runs.

It refuses a version that differs from `package.json`, has no notes, is
already published, or isn't on `main`. It also refuses to publish when the tag
`vX.Y.Z` is left over from another commit, or while the live server is older
than the app (run *Deploy backend* first).

> **Don't use `npm run release`.** electron-builder creates the release twice at
> the same second, once for the installer and once for the portable version.
> GitHub refuses the second and the upload stops halfway (1.2.0, 13 Dec 2026).
>
> **Never paste a GitHub token into this file.** The repo is public. It has
> happened twice, and both times it was caught before a commit by luck.

### Option B — by hand

1. Open https://github.com/Marun1105/Climby/releases → **Draft a new release**.
2. **Tag:** `vX.Y.Z` (the letter `v` + the number from `package.json`).
   **Description:** paste `desktop/release-notes/X.Y.Z.md`, if there is one.
3. Drag in **all of** these: `Climby-Setup-X.Y.Z.exe`,
   `Climby-Setup-X.Y.Z.exe.blockmap`, `latest.yml`, and — if you built Linux —
   `Climby-X.Y.Z.AppImage` and `latest-linux.yml`.
4. Press **Publish release** — not "Save draft".
   A draft is invisible to installed copies: electron-updater asks
   `/releases/latest`, which never returns drafts. The files sit on GitHub,
   look uploaded, and every app keeps insisting it is up to date — and nobody
   finds out until they open the page and see the "Draft" label.
   (A release made by hand is a draft by default.)

### Before pressing Publish: check that `latest.yml` describes exactly this file

This has happened twice: `latest.yml` was left over from another build and
pointed at a different size and checksum. Such a release downloads and is then
rejected at verification — the update fails silently for everyone.

```bash
node check-release.js
```

Every line must say `ok`. If not, rebuild and upload the files together. Drafts and
"pre-release" versions are not seen by the app.

**Do not rename the files.** The names deliberately contain no spaces: GitHub
replaces spaces with dots, and `latest.yml` points at the exact name. If they
don't match, the app looks for a file that doesn't exist and the update fails
silently.

## 4. Checking that it worked

Open the installed Climby → menu **Help → Check for Updates**.

- "Climby is up to date." → you're already on the new one.
- "A new version is available: X.Y.Z." → it works; the download starts in the background.
- "We could not check for updates." → either no internet, or something in the
  release is wrong (a draft, a missing `latest.yml`, a renamed file).

To see exactly what's happening, start the app from a terminal and watch the
lines beginning with `[updater]`.

---

## 5. The Microsoft Store

The Store is the only way to remove the "Windows protected your PC" screen: Store
apps are re-signed by Microsoft and never show it. (A code-signing certificate
no longer does this — Microsoft's own guidance says so.)

**Once:** an individual developer account at
https://partner.microsoft.com/dashboard/registration ($19, one time). Then, in
Partner Center → your app → **Product management → Product identity**, copy the
three values into `package.json` → `build.appx`:

| Partner Center | `package.json` |
|---|---|
| Package/Identity/Name | `identityName` |
| Package/Identity/Publisher | `publisher` (starts with `CN=`) |
| Package/Properties/PublisherDisplayName | `publisherDisplayName` |

They must match character for character or the upload is rejected. The Store
also needs a privacy policy URL: https://marun1105.github.io/Climby/privacy.html.

**Each release:** `npm run dist:store`, then upload
`dist/Climby-X.Y.Z-store.appx` in Partner Center → Packages. The package is
deliberately unsigned; the Store signs it. Store copies update through the
Store, not through GitHub Releases, so the updater is not involved.

## 6. Linux

**Built for you, on Linux.** Both ways of publishing (§3) run
`.github/workflows/linux-release.yml`, which builds the AppImage on Ubuntu and
attaches `Climby-X.Y.Z.AppImage` and `latest-linux.yml` to that release. To
run it for an existing release: Actions → *Linux build* → Run workflow → tag.

The workflow has two jobs. *build* runs npm and electron-builder with no
token that can write (`npm ci --ignore-scripts`, checkout without saved
credentials) and records SHA-256 checksums. *attach* holds the write token,
runs no npm, checks the files against those checksums and uploads them. A bad
npm package can therefore spoil a build, but cannot replace a published file.

It cannot be built on Windows. electron-builder's AppImage tooling ships
`mksquashfs` for Linux and macOS only, so on Windows the build ends with
`darwin\mksquashfs … ENOENT` no matter what (and before that, a symlink error
unless Developer Mode is on). `npm run dist:linux` exists for a Linux or macOS
machine; on this one, use the workflow.

The AppImage needs no installation — mark it executable and run it. It
updates itself from GitHub Releases the same way Windows does.

## 7. Database backups and the restore drill

Not a release step, but it lives here so it is read as often. GAP-02: until
December 2026 there was no backup at all.

**What runs.** `.github/workflows/db-backup.yml` dumps the production
database every night at 02:17 UTC, checks the dump can be read back and holds
the `users` table, encrypts it (gpg, AES-256, your passphrase) and keeps it as
a workflow artifact for 14 days. Neon's own restore window is a second,
separate copy; check how long it is on your plan.

**One-time setup.**

1. In Neon's SQL editor, create a role that can read and not write:
   ```sql
   CREATE ROLE climby_backup LOGIN PASSWORD '…a long random one…';
   GRANT pg_read_all_data TO climby_backup;
   ```
2. In GitHub → Settings → Secrets and variables → Actions, add
   - `BACKUP_DATABASE_URL`: that role on the **direct** host (no `-pooler`),
     with `?sslmode=require`;
   - `BACKUP_PASSPHRASE`: at least 24 characters. Keep it in your password
     manager. The repository is public, so its artifacts can be downloaded by
     anyone signed in to GitHub: the passphrase is the only lock;
   - optional, `BACKUP_HEALTHCHECK_URL`: the ping URL of a free check at
     healthchecks.io, set to expect one ping a day with a few hours' grace.
     It emails you when a backup fails, and also when none ran at all: GitHub
     switches a public repository's schedules off after 60 days without a
     commit, and a red run can't show what never started.
3. Actions → *Database backup* → Run workflow, and check it goes green.

Until both secrets exist the nightly run fails on purpose, so a missing
backup shows up as a red run instead of silence.

**The restore drill (do it once now, then every few months).** Restore into
a new, empty database, never into production: a Neon branch with its tables
dropped, or a local Postgres of the same major version.

```bash
gh run download <run-id> -n climby-db-<run-id>
tools/restore_drill.sh climby-YYYY-MM-DD.dump.gpg "postgresql://…/climby_drill"
```

The script asks for the passphrase, refuses a database that already has
tables, restores, and prints the rows per table and the time taken. Compare
`users` and `tasks` with production, then write the date and the time here.

| Date | Source | Restored into | Time | Rows match |
|---|---|---|---|---|
| 6 Dec 2026 | local Postgres 16 with the demo accounts (rehearsal, not production) | empty local database | ~1 s | yes (users 3, tasks 9, focus_sessions 3) |
| | **production, first real drill** | | | |

---

## Message for friends (to copy)

> Hi! There's a new version of Climby. This once you have to install it by
> hand — only this once. Download `Climby-Setup-X.Y.Z.exe` from
> https://github.com/Marun1105/Climby/releases
> and run it. It installs over the old one; nothing is lost.
>
> Windows may show a blue "Windows protected your PC" screen — that's because
> the app isn't paid up for a signature, not because it's a virus. Click
> **More info → Run anyway**.
>
> From here on Climby updates itself — it'll just ask you to restart when
> there's something new.
