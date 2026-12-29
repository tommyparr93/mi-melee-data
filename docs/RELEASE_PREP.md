# Release prep: step 1 of the site build

Working note, kept up to date with every commit. If the work stops, start at **Next step**.

**Goal:** get the Elo, journey and replay work ready to go live, using local copies only. Nothing here is pushed or deployed. Going live needs Tom's yes.

- Branch `feature/release-prep`, cut from `f87b6f4`.
- Old code means `origin/main` at `911e9b5`.

## Checklist
- [x] 1. This note
- [x] 2. The 5 known test errors
- [x] 3. Close sign-up in code
- [ ] 4. Migration rehearsal
- [ ] 5. Backup and restore test
- [ ] 6. "How to undo a deploy" in the deploy guide, with the code-only path rehearsed
- [ ] 7. Read the uncommitted workstation diff (read-only)
- [ ] 8. Drop the rehearsal databases

## Next step
Migration rehearsal: copy a database that stops at migration 0054 into a new `melee_rehearsal_*` database and migrate that.

## Decisions
- The database named in this worktree's `.env.sandbox` is already fully migrated, so it is no use for a rehearsal. Every rehearsal command sets `DB_NAME` in the environment and prints the connected name first.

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
