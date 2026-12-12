---
name: import-solder-modpack
description: Copy modpack builds, as is, from the old Solder (0.12.x, no hostname since 2026-12-12) to the new one (solder.finalcraft.com.br) - modpack, build, mods, mod versions and their archives - one build at a time. Use for "importa a versão X do modpack Y", "traz o modpack do solder antigo", "migra a build", "importa a última de cada major", or any copy of modpacks/builds between two Solder instances.
---

# Import a modpack build from the old Solder

**Since 2026-12-12 `solder.finalcraft.com.br` serves the new Solder.** The old one no longer has a
hostname: set `SOLDER_SRC` to wherever it is still reachable, or the script stops. Every pack's
recommended/latest build was imported before the switch.

The old Solder (0.12.x) is read only through its **public API** (`/api/modpack`, `/api/mod`); the
new one is written only through its **write API** (docs in `docs/api/write/`). Nothing touches
either server's disk or database directly.

Builds are imported **one at a time, as is**: same modpack slug, same mod slugs, same version
strings, same archives (md5 verified). Cleanup of names/slugs is a separate, later pass by the
owner.

## Setup (once per machine)

The new Solder needs a Sanctum token: log in → profile → create an API token. Paste it, one line,
into `.token` in this folder. It is listed in `.git/info/exclude`; never commit it.

## Which builds

The owner's default is **the newest build of each major version** of a pack (4.x → 4.0.14,
5.x → 5.5.4). Find them with:

```bash
PYTHONIOENCODING=utf-8 python latest_per_major.py <modpack-slug> [...]
```

Old pack slugs don't match display names (`twing-sky` = Skylords, `finalcraft-pokeborn` = Pixelmon,
`finalcraft-mod-pack-30` = HardCore); `curl -s $SOLDER_SRC/api/modpack` lists
them all.

## Run

```bash
cd .claude/skills/import-solder-modpack
PYTHONIOENCODING=utf-8 python import_build.py <modpack-slug> <build-version> --dry-run
PYTHONIOENCODING=utf-8 python import_build.py <modpack-slug> <build-version> --limit 2   # trial
PYTHONIOENCODING=utf-8 python import_build.py <modpack-slug> <build-version>
```

- Import a pack's builds **oldest first**, so later builds reuse the mods and versions already there.
- `--dry-run` reads both sides and downloads every archive into `~/.solder-import-cache` (verified
  against the old md5), writing nothing. The real run reuses that cache.
- Each step skips what already exists, so a failed run is just rerun. The run ends with a
  verification: every source mod present in the new build with the same name, version and md5;
  exit code 1 on any mismatch.
- Redirect the output to a file and grep `^!|FAILED|verify|MISMATCH`; a full build prints
  hundreds of lines.
- Override hosts with `SOLDER_SRC` / `SOLDER_DST`.

## What the script decides

- **Modpack** is created **hidden** (off the public listing, still reachable by slug); unhide it
  in the UI after review. Icon/logo/background are not copied (the old ones are defaults).
- **Build** is created published, with `minecraft`, and `forge`/`min_java`/`min_memory` only when
  the old build has them. Recommended/latest are not set.
- **Mods that already exist** in the new Solder are left as they are (metadata not overwritten).
- **Mod version** with a different md5 in the new Solder is re-uploaded with `replace=true`.
- **Two versions of one mod in one build** (the old Solder allowed it, e.g. `customnpcs` plus its
  resourcepack; the new API answers 422): the oldest version keeps the slug, each other one becomes
  its own mod `<slug>-<version>` with pretty name `<Name> (<version>)`. Version string and archive
  are unchanged, so the launcher gets the same files.
- **Archive over 95 MB** (Cloudflare refuses bodies over 100 MB with `413`): sent in 90 MB slices
  through `POST /api/mod/{slug}/{version}/file/parts` (`docs/api/write/mods.md`), which joins them
  and stores the file like a single upload. A version that exists with the right md5 but whose
  file the mirror does not serve is uploaded again.
- **Archive gone from the old server** (`404` on the download): the mod is skipped, the rest of
  the build goes on, the run ends with `! MISSING ON OLD SERVER` and exit 1. Ask the owner: another
  version of the mod, a file from them, or leave it out.
- **Orphan archive on disk** (`409` for a version the database does not have, left by a deleted
  version): overwritten with the old server's copy.

## Gotchas

- Both Solders throttle the API at **60 requests a minute**; the script sleeps on `429` for the
  `Retry-After` seconds. Archive downloads (`/mods/...`) are not throttled.
- The new Solder caches a missing build for 1 minute and a modpack, with its build list, for 5;
  the build route reads that modpack cache, so a build created right after its modpack answers
  `GET` 404 for up to ~6 minutes (an empty build hits this, nothing runs in between). The script
  waits it out and takes a `422 ... already been taken` on create as done; manual checks may need to wait.
- **Cloudflare caches a 404 for `/mods/*.zip`** (seen with `cf-cache-status: HIT`, `max-age=14400`).
  Never request a mirror URL before its file is uploaded; to check one, add a unique query string
  (`?probe=<random>`). A poisoned URL heals by itself in about 5 minutes (or purge it in the Cloudflare panel).
- `DELETE /api/mod/...` removes database rows only; the archive stays on disk in the mods volume.
- Checking many archive URLs: use Python `HEAD` requests. `curl -r 0-0 -o NUL` in Git Bash answers
  `000` for every URL and looks like the whole server is gone.

## Names changed after import

Solder 1.5.4 refuses a mod name that is not a slug and a version name outside `[A-Za-z0-9._+-]`,
on create and on every edit of a published build holding one. These entries were renamed in the
new Solder on 2026-12-11 (same archives, same md5); a build of the old Solder that still carries
the old name answers `422` on import until the script maps it:

| Mod | Old | New |
|-----|-----|-----|
| `servers.dat` (the mod itself) | `servers.dat` | `servers-dat` |
| `customnpcs` | `1.7.10d(29oct17)` | `1.7.10d-29oct17` |
| `customnpcs-1-12-2-05jul20` | `1.12.2-(05Jul20)` | `1.12.2-05Jul20` |
| `gardenofglass` | `1.7.10-sqrt(-1)` | `1.7.10-sqrt-1` |
| `reauth` | `[1.7.10]-3.2` | `1.7.10-3.2` |

## Log of imports

| Date | Modpack | Build | Result |
|------|---------|-------|--------|
| 2026-10-04 | twing-sky | 4.0.14 | 93/93; customnpcs resourcepack split to `customnpcs-resourcepack-v20` |
| 2026-10-04 | twing-sky | 5.5.4 | 104/104 |
| 2026-10-04 | finalcraft-pokeborn | 1.2.4b | 7/7 |
| 2026-10-04 | finalcraft-pokeborn | 2.4.6 | 20/20; `pixelmon` (375 MB) and `resourcepacks finalcraft-pixelmon-ost` (118 MB) sent in parts; resourcepacks customnpcs split to `resourcepacks-customnpcs-1-12-2` |
| 2026-10-04 | finalcraft-pokeborn | 3.0.5 | 14/14; `pixelmon` (376 MB) sent in parts |
| 2026-10-04 | finalcraft-mod-pack-30 | 3.0.2b | 81/83; `actuallyadditions 1.12.2-r146` and `backpacksplus 1.12.2-3.5.5` missing on the old server |
| 2026-10-04 | finalcraft-lite | 1.1 | 40/40; customnpcs split to `customnpcs-finalcraft-hardcore-1-9` |
| 2026-10-04 | finalcraft-modpack-ideal | 2.1.7e | 82/82; customnpcs split to `customnpcs-resourcepack-v20` |
| 2026-10-04 | horizonmc-quantum2 | 3.0.5d | 46/47; `actuallyadditions 1.12.2-r140` missing on the old server |
| 2026-10-04 | horizonmc-classic3 | 2.3 | 67/68; `extratic 1.7.10-1.4.6` missing on the old server |
| 2026-10-04 | finalcraft-dragon-block-c | 1.2.6c | 27/27; customnpcs split to `customnpcs-resourcepack-v20` |
| 2026-10-04 | finalcraft-survivalz | 1.0.6b | 20/20; splits to `customnpcs-resourcepack-v22` and `finalcraft-decimation-configs-v4` |
| 2026-10-04 | finalcraft-skyhorizon | 1.2.2k | 95/95; customnpcs split to `customnpcs-1-12-2-05jul20` |
| 2026-10-04 | finalcraft-creativity | 1.0.1 | 0/0; empty on the old server too |
| 2026-12-12 | finalcraft-survivalz | 1.0.1c | 17/17; the old Solder's recommended build |
