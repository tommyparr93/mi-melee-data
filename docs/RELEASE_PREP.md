# Release prep: step 1 of the site build

Working note, kept up to date with every commit. If the work stops, start at **Next step**.

**Goal:** get the Elo, journey and replay work ready to go live, using local copies only. Nothing here is pushed or deployed. Going live needs Tom's yes.

- Branch `feature/release-prep`, cut from `f87b6f4`.
- Old code means `origin/main` at `911e9b5`.

## Checklist
- [x] 1. This note
- [ ] 2. The 5 known test errors
- [ ] 3. Close sign-up in code
- [ ] 4. Migration rehearsal
- [ ] 5. Backup and restore test
- [ ] 6. "How to undo a deploy" in the deploy guide, with the code-only path rehearsed
- [ ] 7. Read the uncommitted workstation diff (read-only)
- [ ] 8. Drop the rehearsal databases

## Next step
Fix the test errors in `main/tests.py` (ReplayFileViewTests, ReplayDownloadTests, JourneyMapFilesTests).

## Decisions
- The database named in this worktree's `.env.sandbox` is already fully migrated, so it is no use for a rehearsal. Every rehearsal command sets `DB_NAME` in the environment and prints the connected name first.

## Results
None yet.
