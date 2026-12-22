# NEXUS audit of `29316445` (branch `nexus-feature-completion`)

**Verdict: not yet a release candidate.** The reproduced bugs below are fixed, but live Discord, Firebase and hosting
tests have not been run, and several modules were only partly reviewed. Nothing was deployed or merged.

Line numbers refer to the original commit. Test names are in `tests/test_audit.py`.

## Before you deploy
- **Check your stored data.** Bug C1 deletes boss and technique libraries at startup. If this code, or another copy
  with the same list, has run against your Firebase, compare against a backup. This fix cannot restore lost entries.
- Export Firebase before the first start of the fixed build.
- `cryptography` and `Pillow` moved up a major version. Tests pass, but try avatar and cover uploads by hand.

## Critical (fixed)
| ID | Problem | Where | Reproduce | Fix |
|---|---|---|---|---|
| C1 | Boss and technique libraries are stripped on every load, and the next cloud save removes them from Firebase | `bot/server_management.py:286` | Add a boss, restart | Removed both keys from the legacy cleanup list |
| C2 | Player, technique and loot names are used as keys. Firebase does not allow `. $ # [ ] /`, so a name like `mr.smith` would make cloud saves fail for all servers | `raid_competitions.py:71`, `server_management.py:105-165` | Win a raid with a dotted name | Keys are escaped on upload and restored on load. Based on Firebase's key rules; not run against a real database |
| C3 | `/raid-finder` is never published to Discord. CI only checks an internal template list | `bot/nexus_hub.py:1071` | Enable Games, look for the command | Added to the Games templates |
| C4 | Anonymous report requests create a stored config record for any ID | `bot/main.py:1142` | `GET /api/public/raid-reports/999/x` | Read without creating |

## High (fixed)
| ID | Problem | Where | Reproduce | Fix |
|---|---|---|---|---|
| H1 | A listing can vanish if another finder command runs while it is posting | `raid_finder.py:19-35` | `/raid-finder list` during `post` | List is updated in place |
| H2 | Old raid buttons still start, attack and open crates with Games disabled | `games.py:298, 333, 691` | Disable Games, press Attack | Module check added |
| H3 | Two quick final attacks pay rewards twice | `games.py:333-361` | Press twice on the last hit | Turn is re-checked after Discord responds |
| H4 | Rankings can reorder after a cloud reload | `raid_competitions.py:56, 115` | Reload with keys sorted | Sorted by score when read |
| H5 | Public party board returns Discord user IDs | `main.py:1079-1120` | Open the public endpoint | Returns a player count only |
| H6 | Someone with Manage Server, without Manage Roles, can make a staff role an automatic or verification role | `server_management.py:6259, 6372` | Save an admin role as auto-role | Roles with staff permissions are refused. **Already-saved roles are not removed; check yours** |

## Medium and low
| ID | Status | Problem |
|---|---|---|
| M1 | Fixed | `/raid-finder join` ignored a disabled module (`raid_finder.py:155`) |
| M2 | Fixed | Backend had no route for the four new pages, so links to the backend returned 404 (the Worker served them) |
| M3 | Fixed | Dependency ranges blocked security updates. One Pillow advisory (CVE-2026-137940) still has no fix listed by `pip-audit` |
| M4 | Open | Gauntlet time starts at lobby creation, so waiting counts against the record (`games.py:419, 473`). Store `started_at` in `raid_start` |
| M5 | Open | `/raid attack` accepts any technique in the library, unlocked or not (`games.py:355`). Confirm whether that is intended |
| M6 | Open | Simulator requires Loot builder access, so ordinary players and shared links do not work (`build-simulator.html:52`) |
| M7 | Open | Simulator reads only `boss.hp` (game also accepts `health`, `max_health`) and defaults to 10,000 |
| M8 | Open | Seasons roll over only at the next victory; the "weekly" board shows the last week that had one |
| M9 | Open | Rankings merge players who share a display name and split one who renames |
| M10 | Open | One member can fill all 10 listing slots; a closed post's message is not marked closed (`raid_finder.py:62, 119`) |
| M11 | Open | No rate limiting seen on the public endpoints |
| L1 | Open | `Nexus/`, `Nexus-mylast-recall/`, `nexus-workshop-redesign/` are old copies. Remove only with approval |
| L2 | Open | `dashboard.css`, `module-consistency.css`, `nexus-theme.css`, `raids.css` are referenced by no page or script; `preview-blue.css` is empty |
| L3 | Open | README says Render; the Worker points to Wispbyte |
| L4 | Open | Three new pages do not load `motion.css`; new routes are missing from `run_worker_first` (they work by asset fallback) |

## Feature matrix (after fixes; nothing is verified in live Discord)
| # | Feature | Status | Missing or note |
|---|---|---|---|
| 1 | Raid Finder | Partially working (was broken: C3) | Party-full notifications, live test |
| 2 | Battle Reports | Partially working | Key moments; only the last 50 reports are kept |
| 3 | Build Simulator | Partially working | M6, M7; simple estimate |
| 4 | Seasons and Hall of Fame | Partially working | Tier rewards, boss modifiers |
| 5 | Weekly Gauntlet | Partially working | Entry flow, modifiers, rewards, badges, M4 |
| 6 | Encounter Marketplace | Not implemented | |
| 8 | World Events | Not implemented | |
| - | NEXUS LIVE | Not implemented | |
| 9 | Calendar and RSVP | Not implemented | Scheduled-event commands exist as a base |
| 11 | Roadmap Board | Not implemented | Suggestions and review exist |
| 12 | Intro Cards | Not implemented | |
| 13 | Server Wrapped | Not implemented | |
| 16 | Command Palette 2.0 | Not implemented | `/nexus` and a website jump menu exist |
| 17 | Custom Commands | Not implemented | |
| 18 | Onboarding Quest | Not implemented | Verification with nickname prompt exists |
| 19 | While You Were Gone | Not implemented | |
| 20 | Form Builder | Not implemented | |
| 21 | Mod Assist | Not implemented | |
| 22 | Coach Mode | Not implemented | AutoMod exists |
| 23 | One-Click Lockdown | Not implemented | Lock command exists |
| 24 | Release Feed | Not implemented | |
| 26 | Webhook Builder | Not implemented | Module identity webhooks exist |
| 27 | Public API | Not implemented | Three raid endpoints exist, without opt-in or limits |
| 28 | Echo on the site | Not implemented | |
| 29 | Status Widget | Not implemented | |
| 30 | Accessible Mode | Partially working | Reduced motion only; no contrast or color-vision palettes |

## What was tested
- All existing CI steps passed before and after the changes.
- 34 tests pass (6 existing, 28 new test cases). CI now runs all of `tests/`.
- All 10 pages loaded signed out at 1280 px and 375 px: no script errors, missing local files, broken internal links,
  unlabelled visible fields or measured overflow.
- Command publishing was checked with Discord's sync call replaced by a stub.

## Not tested
- Real Discord: commands, buttons, permissions, restart of persistent views.
- Real Firebase, Cloudflare Worker, Wispbyte, OAuth sign-in.
- Signed-in dashboard forms, saves and error states; keyboard navigation.

## Review coverage
Read closely: Raid Finder, competitions, Worker, the raid command and reward flow, persistence, public endpoints,
dashboard authorization. **Only partly reviewed or searched:** the rest of `server_management.py`, `nexus_hub.py`,
Echo, Archives, `dashboard.js`, `raids.js` and the CSS. Treat those as unaudited, including their slash commands.

## Next steps
1. Test the fixed build with a separate bot application and separate Firebase database.
2. Fix M4 and M6, then finish features 1-5 before starting new ones.
3. Audit the partly reviewed files.
