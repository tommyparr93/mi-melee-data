# Release prep: step 1 of the site build

Working note, kept up to date with every commit. If the work stops, start at **Next step**.

**Goal:** get the Elo, journey and replay work ready to go live, using local copies only. Nothing here is pushed or deployed. Going live needs Tom's yes.

- Branch `feature/release-prep`, cut from `f87b6f4`.
- Old code means `origin/main` at `911e9b5`.

## Checklist
- [x] 1. This note
- [x] 2. The 5 known test errors
- [x] 3. Close sign-up in code
- [x] 4. Migration rehearsal
- [x] 5. Backup and restore test
- [x] 6. "How to undo a deploy" in the deploy guide, with the code-only path rehearsed
- [x] 7. Read the uncommitted workstation diff (read-only)
- [x] 8. Drop the rehearsal databases

## Next step
Local work is finished. What is left needs Tom; see **For Tom** at the end.

## Decisions
- The database named in this worktree's `.env.sandbox` is already fully migrated, so it is no use for a rehearsal. Every rehearsal command sets `DB_NAME` in the environment and checks the connected name first.
- Sign-up is closed by an allauth adapter (`main/adapters.py`), not only by hiding links. `account/signup.html` is deleted; `account/signup_closed.html` replaces it.

## Results

### Test errors (done)
Confirmed as expected: 549 tests, 5 errors before any change.
- **4 file errors.** The tests asked for a replay file and never closed the response, and Windows won't delete an open file. The tests now close it. No check was loosened.
- **1 symlink error.** The test is skipped only when Windows answers with error 1314 (no right to create symlinks). Any other error still fails. It should still run on Linux.
- **The site itself doesn't leak.** The three file views use Django's `FileResponse`, which closes the file when the server finishes the response. The zip downloads close each file as they go.

### Sign-up (done)
- `/accounts/signup/` says new accounts are closed. A test posts valid data to it and checks that no user is made. A second test proves the same data would make a user if sign-up were open.
- Every sign-up button, link and "free account" line is gone. Login by username or email still works, and so does logging in to an account staff made in Django admin.
- Suite: 550 tests, all pass, 1 skipped on this PC (4 removed, 5 added).

### Migration rehearsal (done)
**This was not a fresh production copy.** That needs Tom. Two local sources were used:

| | Main rehearsal | Older backup |
| --- | --- | --- |
| Source | Read-only `pg_dump` of the local `melee_dev`, which is a copy of production taken 2026-12-26 | `backups/melee_sandbox-2026-12-26-before-0054.dump` |
| Newest tournament | 2026-12-21 | 2026-05-11 |
| Started from | 0054 (same as `origin/main`) | 0046 |
| Migrations applied | 17 in 1.5 seconds (9 allauth, 0055 to 0062) | 27 in 1.5 seconds |
| Slowest | 0055, 0.21 s | 0057, 0.21 s |

The first source is not a ready-made dump file. The saved files are all older: the best one stops at 0046 with data to May 2026.

Rows in the main rehearsal, before and after: player 13,349, set 115,564, tournament 1,602, tournament results 28,756. All unchanged, and so is every other table that existed before, apart from Django's own lists (permissions, content types, migrations) and one new group, Tournament Organizers. Tables went from 26 to 40; the only new one with rows is `stage` (30). The older backup also gained one region and 8 Elo tiers, from migrations before 0055.

Pages, using the Django test client as a logged-out visitor:
- 23 public pages load on both databases with every switch on.
- With switches as deployed, `/elo/`, `/replays/` and the Stages and Elo analytics tabs give 404, as intended.
- `/pr-table/` sends visitors to the login page.
- Not checked: how pages look, or anything that needs JavaScript, map files, replay files or start.gg.

### Backup and restore (done)
`pg_dump -Fc` of the migrated database took 1.2 s (6.4 MB), and the restore into a new database took 2.5 s. All 40 tables (274,677 rows) and 31 sequences match. The new code runs on the restored copy.

### Undo (done)
Old code (`911e9b5`) was run from a temporary worktree against the migrated database.
- **Works:** `check`, 12 public pages, admin login, `recompute_elo`, and adding or saving players, sets, results, seasons and users.
- **Broken: adding a tournament.** `series_source` and `image_url` on `tournament` are NOT NULL with no database default, so every import would fail. The deploy guide said old code would keep working, which was wrong and is now corrected.
- **Fixed by one SQL line** that sets the two defaults. After it, old code saved a tournament and a set, and the new code read them correctly after going forward again.
- **Still fails after the fix:** deleting or merging records that new features have saved something about. The error rolls back cleanly. Tried: a set with a game row, a merge of a player with a replay tag, and a user with a profile. The tournament case in the guide is read from the foreign keys, not tried.
- **PR notable is not undone by going back to old code.** Restoring the 200 old picks from the backup was tried and works.
- **Full restore:** old code runs on a database restored from the pre-migration backup.

### Uncommitted work in the workstation worktree (read only, not run)
1. It makes weekly, bi-weekly and monthly series share one logo, instead of fetching a picture for each event; majors keep their own.
2. It looks finished: import, the picture command, the journey map and a test are all covered, with no leftovers.
3. Its test should pass from reading it: it uses a temp media folder and never contacts start.gg.
4. Risk is low to medium: no migration, but it changes the import order, and a logo is never replaced once set, so a one-off picture could stick if it is the only one a series has.
5. A series marked with the wrong kind would show the shared logo for a big event. Keeping this work is Tom's call.

### Databases
`melee_rehearsal_1`, `_2`, `_3`, `_4` and `_old` were created for this and dropped at the end. No existing database was changed.

## For Tom
- Take a fresh production backup and allow a rehearsal on it.
- Decide whether to keep the workstation work above.
- Decide whether to add a small migration that sets the two defaults for good. Undo would then need no SQL, and imports couldn't fail between migrate and restart.
- Say yes to going live.
