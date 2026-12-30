# Elo rating system

Every player gets an Elo rating built from PR-eligible sets. It is evidence for
the Michigan PR team, not a ranking: the PR is still decided by people.

Public pages: the `/elo/` leaderboard (Michigan by default), the player page's
Elo tile and tab, the analytics Elo tab and Elo odds in head-to-heads. Each one
follows its switch in Site settings (Off / Logged-in users / Everyone), and
all of them start Off. Read queries for these pages are in `main/elo_queries.py`.

Possible next steps are in [ELO_IMPROVEMENTS.md](ELO_IMPROVEMENTS.md).

## Where things live

| Path | What it holds |
| --- | --- |
| `main/elo.py` | The engine, seeding, rebuild, calibration and backtest. All tunable constants are at the top, with the reasoning for each value |
| `main/management/commands/recompute_elo.py` | Command to rebuild, report and calibrate |
| `main/admin.py` (Elo section) | Tier and tournament management, seed overrides, rating list, auto-rebuild hooks |
| `main/models.py` (Elo section) | `EloTier`, `EloSeedOverride`, `PlayerRating`, `SetRating`, and `Tournament.elo_tier` / `elo_k_multiplier` |
| `main/tests.py` (Elo classes) | Tests for the maths, seeding, rebuild, hooks and admin |

## How a rating is calculated

Ratings are never updated in place. Every rebuild replays all rated sets from
scratch in date order (tournament date, then set id within an event), so the
result never depends on import or edit order. A full rebuild takes a few seconds.

- **Which sets count:** `Set.pr_eligible = True`, two different players, and a
  dated tournament. Out-of-state sets count too. `Player.pr_eligible` (the PR
  shortlist) is not used.
- **Update per set:** standard Elo. The expected score comes from the rating gap
  (400 points = 10:1 odds), and the change is K × (result − expected).
- **K is the product of:**
  - a base K of 40
  - the tournament's tier multiplier (below)
  - margin of victory: 3-2 counts 0.83×, 2-1 1.0×, 3-1 1.17×, and any sweep 1.5×.
    Odd scores (best-of-1, missing or corrupt) count 1.0×
  - a new-player boost: 5× on a player's first set, fading to 1× by their 10th,
    so a 1500 starting guess moves quickly to their real level
- **Opponent-confidence damping** (moving less against thin opponents) is built
  but switched off (`CONFIDENCE_SETS = 0`). The backtest didn't support it; see
  the comment in `elo.py`.
- **No decay:** an inactive player keeps their last rating.

## Tournament tiers

| Tier | Assigned automatically at | K multiplier |
| --- | --- | --- |
| Supermajor | 900+ entrants | 1.75 (the ceiling) |
| National invitational | by hand only | 1.6 |
| Major | 400+ | 1.5 |
| Michigan invitational | by hand only | 1.4 |
| Regional | 65+ | 1.3 |
| Monthly | 33+ | 1.2 |
| Large weekly | 16+ | 1.1 |
| Small weekly | under 16 | 1.0 |

The multiplier used for a tournament is picked in this order:
1. The tournament's own `elo_k_multiplier`, if set. **0 excludes it from Elo.**
2. Its assigned `elo_tier`, if set.
3. The tier its entrant count falls into.

A tier with a blank minimum entrant count (the invitationals) is never picked
automatically. Tiers and multipliers are data, so they can be edited in admin
without a deploy.

Excluding a tournament from Elo (multiplier 0) is not the same as making it
PR-ineligible: PR-ineligible sets also drop out of head-to-heads and the PR table.

## Seeding (starting ratings)

Everyone starts at **1500** unless seeded. When more than one source applies,
the later one in this list wins:

1. **Regional tag:** an out-of-state rank typed into the player's tag, such as
   `(#6, Chicagoland 2025)` or `(Chicago #5)`. A regional #1 starts at about
   2218 and an HM at about 1968. A dated tag is ignored if the player first
   appeared here more than 3 years before that year.
2. **SSBMRank:** imported national lists (`RankingListEntry`, region National).
   It uses the newest list that ended before the player's first set here, or a
   list ending at most 365 days after it. #1 starts at about 3215, #10 at about
   2770 and #100 at about 2327.
3. **Manual:** an `EloSeedOverride` entered in admin, for strong players with
   few results here. Translate other sites' ratings (such as luckystats) through
   national rank; don't copy their numbers.

Seeded players skip half of the new-player boost. **Michigan PR history is
deliberately not used as a seed**, so that the rating stays independent evidence
for the PR team. It is used to check the rating instead.

The seed values were fitted to where ranked players actually land in an
unseeded run of our own data. The scale runs high (top national players reach
about 3,000–3,500) because full major brackets bring in thousands of newcomers
who start at 1500 and mostly lose. Re-fit with `recompute_elo --calibrate-seeds`.

## Data model

| Model | Kind | Notes |
| --- | --- | --- |
| `EloTier` | Input | Name, `min_entrants` (blank = manual only), `k_multiplier`. Created by migration 0054 |
| `Tournament.elo_tier`, `elo_k_multiplier` | Input | Per-tournament overrides |
| `EloSeedOverride` | Input | One manual starting rating per player, with a note on its source |
| `PlayerRating` | Derived | Current rating, peak, W-L, sets played, seed and its source, first and last set dates |
| `SetRating` | Derived | Both players' ratings before and after each set, plus the multipliers used. Lets you read a rating on any past date |

**Never edit the derived tables.** Every rebuild deletes and recreates them in
one transaction.

## When ratings update

Rebuilds run in the background, out of the web request, and start on their own:
- after the nightly sync imports anything (inside `sync_mi_tournaments`, so the
  crontab is unchanged; a failure goes to `SyncErrorLog`)
- after a manual tournament import at `/tournament_form`
- after a duplicate merge at `/join_duplicate` (a seed override on the duplicate
  moves to the main account)
- after admin edits that affect ratings: set eligibility, score or players;
  tournament tier, multiplier, date or entrant count; the tournament
  eligibility actions; any tier or seed edit; and deletes

Several triggers in one request start a single rebuild. Postgres advisory locks
allow at most one rebuild running and one waiting, and the waiting one includes
every change made before it starts. Rebuild output goes to `recompute_elo.log`
in the system temp folder.

`ELO_AUTO_RECOMPUTE = False` (set in the test settings) turns off the automatic
triggers.

## Admin tools (`/admin/`)

- **Tournaments:**
  - edit the tier and K multiplier in the list
  - columns for "tier by entrants", "effective K" and "PR sets" (eligible / total)
  - a filter by effective tier
  - actions to make whole tournaments PR-eligible or ineligible; eligible means
    every set with a valid score, so DQs stay out
- **Sets:** a PR-eligible tick box you can edit in the list, with a filter.
- **Elo tiers:** edit the thresholds and multipliers.
- **Elo seed overrides:** manual starting ratings. The form shows the seed scale.
- **Player ratings:** read-only, sorted by rating. Filters for established
  (20+ sets), seeded, PR-eligible and region.
- **"Recompute all Elo ratings now":** a manual fallback action on these lists.

## Commands

```bash
python manage.py recompute_elo                     # rebuild and save
python manage.py recompute_elo --dry-run --report  # accuracy and PR agreement, writes nothing
python manage.py recompute_elo --top 25            # also list the top 25 with 20+ sets
python manage.py recompute_elo --calibrate-seeds   # suggest national and regional seed constants
```

`--queued` is used by the automatic background runs.

## How well it works (as of 2026-12, local preview data)

- **Prediction:** each set is predicted from the ratings before it was played.
  The higher-rated player wins 76.7% of all sets, and 82.5% of sets between two
  players with 20+ sets each (log loss 0.441 and 0.382).
- **Agreement with the Michigan PR**, at each season's end:
  - mean rank correlation 0.79 (range 0.69–0.93)
  - #1 matched in 7 of 7 seasons
  - 75% of ranked players within two places of their PR rank
- **Where it disagrees with the PR:**
  - ratings carry over between seasons, while the PR judges one season
  - losses to strong visitors at majors count heavily
  - many wins over weaker players can lift a rating
- **The Michigan Slippi online leaderboard** (andross.dev, players with 40+
  games) agreed with a rank correlation of 0.89.

The constants were chosen by grid-search backtests that score how well each
set's pre-set ratings predicted it. When you change a constant, rerun
`--report` and compare.

## Things to know

- **Per-set order within an event follows start.gg set id**, because no per-set
  timestamps are stored.
- **Changing a constant in `elo.py` needs a deploy and then a rebuild.** Changing
  a tier, tournament or seed in admin doesn't need a deploy.
- **H2H and PR pages can show stale numbers after an eligibility change.**
  Their cache key (`_data_version`) doesn't include set eligibility, so they can
  lag for up to 15 minutes.
- **Comparing Elo with the PR needs a "Michigan players only" filter.** Seeded
  visitors now reach PR-range ratings, and many players have no region set.
- **Deploying:** follow the deploy order in CLAUDE.md. Migration 0054 creates the
  tables and tiers. Then run `manage.py recompute_elo` once so ratings exist
  before the next sync.
