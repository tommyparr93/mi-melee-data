# Elo: possible improvements

Ideas raised while building and reviewing the Elo system, roughly in priority
order. Each entry says why it matters and what the evidence was. How the current
system works is in [ELO.md](ELO.md). Figures come from the local preview data,
2026-12.

## 1. Season performance rating (top priority)

**Why:** this is the biggest source of disagreement with the PR. The PR judges
one season, while Elo carries everything over. Players who were strong last
season but quiet this one (Kuyashi and Vorporal, 2023 Summer) stay high, and
players who had a strong season after a weak one (Negat!ve, 2024 Summer and 2026
Dawn) lag behind.

**Why not restart Elo each season:** PR players have only 20–80 sets per season,
and Elo started from 1500 can't converge in that few. A full reset is noise; a
full carry-over is what we have now.

**Proposal:** one number per player per season, **the rating at which their
season results would have been the expected outcome**, given who they played.
This is the chess "performance rating".
- Use only that season's sets, with the same tier and margin weights as Elo.
- Judge opponents by what we know now: an opponent who had fewer than 10 sets at
  the time gets their current rating, so a loss to a then-unknown visitor who
  later turned out to be strong is judged fairly.
- Count sets against still-uncertain opponents for less.
- Light carry-over: treat the season-start rating as 3 imaginary 50% sets. It
  steadies players with few sets and barely matters at 80.
- Store it in one new table, `SeasonRating` (season, player, performance rating,
  sets, W-L, record against PR'd players, start and end Elo), rebuilt by
  `recompute_elo`. No separate database. Optionally freeze a season once its PR
  is published.

**Prototype result** (rank correlation with the PR; career Elo first, season
performance second):

| Season | Career Elo | Season performance |
| --- | --- | --- |
| 2023 Summer | 0.78 | 0.83 |
| 2026 Dawn | 0.69 | 0.74 |
| Most other seasons | | about level |
| **2025 Winter-Spring** | **0.84** | **0.62** (unexplained) |

It fixed several individual cases: Negat!ve moved from #6 to #3 in two seasons
where he was PR #2, and Joka from #9 to #6 (PR #5).

**Before building:**
- Find out why 2025 Winter-Spring got worse.
- Add a Michigan-only filter (see 3).
- Accept that a near-perfect record against weaker players still scores high
  (Anzeray, 2026 Dawn).

## 2. Clear the H2H cache when eligibility changes

**Why:** `_data_version()` in `views.py` doesn't include set eligibility, so after
making a tournament PR-ineligible, the H2H and PR pages can show old numbers for
up to 15 minutes. The new admin actions make these changes common.

**Fix:** add the count of PR-eligible sets to the cache key. It's about one line.

## 3. A "Michigan players only" filter for anything PR-facing

**Why:** seeded visitors (NetherCole, Jopps, Seal) and players with other or no
region now reach PR-range ratings. A list based on region 10 alone leaves them
in, because most players have no region set.

**Fix:** treat a player as Michigan if they're in region 7, or if most of their
sets were at Michigan events. This is needed before items 1 and 8 are useful.

## 4. Inactivity handling

**Why:** "bomb" keeps a 2024 rating after more than two years without a set, which
put him well above the online leaderboard's estimate.

**Options:**
- An "active in the last N months" filter on the ratings list, and a flag for
  inactive players on the PR shortlist (cheap).
- A slow pull toward the average after a long absence. Backtest it before turning
  it on.

## 5. Duplicate-account finder

**Why:** split accounts split a rating. Examples: "Bomb" and "BOMB", and several
"yeti" accounts. The merge tool already rebuilds Elo automatically.

**Proposal:** an admin report of rated players whose tags match once spacing,
case and annotations are ignored. Each row links to `/join_duplicate`.

## 6. Visitors who were ranked only after they visited

**Why:** The Weapon beat Negat!ve at GOML X with 0 prior sets here, and only later
became SSBMRank #21. A 365-day limit on using later lists stopped him being
seeded, so the loss cost Negat!ve as much as a loss to an unknown.

**Options:**
- Allow a longer lookahead for players with very few sets here.
- "Hindsight seeding": start thin visitors from the rating they eventually
  reached. This leaks future results into the past, but for an evidence tool
  that's arguably fine. Backtest it.

Manual seed overrides remain the simple fix for individual cases.

## 7. Rebuild after importing a ranking list

**Why:** new SSBMRank lists change seeds, but `import_pr_season` doesn't trigger
a rebuild.

**Fix:** call `elo.request_recompute()` at the end of a real (not dry-run)
import. It's one line.

## 8. Rating snapshot export

**Why:** the PR team may want ratings on a specific date (such as a season's end)
without needing a new page.

**Proposal:** `manage.py elo_snapshot --date YYYY-MM-DD` writes a CSV from the
stored `SetRating` history.

## 9. Periodic re-tune and re-calibration

**Why:** K, the new-player boost, the margin weights and the seed curves were
fitted to 2026 data. They'll drift as the data grows and the scene changes.

**Proposal:** a `--tune` option that reruns the backtest grid. Review it with
`--calibrate-seeds` about once a year, or after large imports.

## 10. Smaller refinements

- **Order sets within an event by bracket round** instead of set id. Expected
  gain is small.
- **Mark provisional ratings** (fewer than 20 sets) in admin, so a rating earned
  over 15 sets isn't read like one earned over 900.
- **Per-region seed curves:** a Chicagoland #6 and a Utah #6 currently get the
  same seed. Fit one curve per region once there are enough players per region.

## Decisions for the PR team, not code changes

- **Weight of out-of-state losses at majors.** Losses to strong visitors at
  majors (×1.5) count heavily, and the panel seems to discount them. That's the
  most common reason Elo rates a player below their PR rank (Negat!ve, Dirtboy,
  Baron). Whether to change it is a judgement about what the rating should
  reward.
- **Wins over weaker opponents.** A near-perfect record against weaker players
  lifts a rating (Anzeray, 2026 Dawn: PR #9, Elo #2). Elo can't fully separate
  that from real strength. Show the record against PR'd players alongside the
  rating instead.

## Tried and not adopted

- **Opponent-confidence damping** (moving less against thin opponents). It's built
  but off. It predicted established-player sets slightly better, but sets
  against thin opponents worse, and it barely moved PR agreement (0.792 → 0.795
  at best). It also lowered the players it was meant to help, because their
  wins over newcomers shrank along with the losses. Regional seeding addressed
  the underlying problem instead. Details are next to `CONFIDENCE_SETS` in
  `elo.py`.
- **Glicko-2 instead of Elo.** Rejected at the design stage. It's built around
  rating periods with many games each, and has no standard way to weight majors
  above weeklies.

## Open data questions

- **luckystats comparison:** not done. The site blocks automated access. It needs
  an export, data pasted from it, or API permission from the site owner.
- **Captain Crack, 2024 Winter:** he went 164-23 and rated about #6, but wasn't on
  that PR at all, though he was ranked the season before and after. Worth
  checking whether an eligibility rule excluded him.
