# Glossary

What the site's terms mean, and where each rule lives in code. When a rule changes, update this file with it.

## PR (power rankings)

| Term | Meaning | Where |
| --- | --- | --- |
| **PR season** | A ranking period (`PRSeason`) with a start and end date and a region. Michigan is region 7; SSBMRank national lists are region 100. Tournaments get `pr_season` at import by date. | `main/models.py` |
| **Active season / current season** | The PR season with `is_active=True`: the one in progress, which has no published PR yet. Only one should be active. | `PRSeason.is_active` |
| **PR-eligible player** | A player nominated for a PR spot this season (`Player.pr_eligible`). Set by hand; it changes only when the PR team runs its nomination process. It drives the PR shortlist, the H2H matrix and the current-season Elo chart. | `Player.pr_eligible` |
| **PR-eligible set** | A set that counts for PR work (`Set.pr_eligible`). False for DQs (a score of -1) and for sets excluded by hand. PR queries need **both** the set flag and the player flags. | `Set.pr_eligible` |
| **PR notable** | **Computed, not hand-set.** A player is notable in the active season if they are PR-eligible, or they beat a PR-eligible player in a PR-eligible set that season (DQs don't count). It recalculates automatically when eligibility, seasons or sets change, after imports and merges, and from the admin button. With no active season, nothing changes. | `main/pr_notable.py` |
| **Ranked elsewhere** | A player on an SSBMRank list, or with a regional PR note in their tag (`Tag (#6, Chicagoland 2025)`), within the last **2 years**. Michigan notes don't count. It is not stored: it is worked out on the fly and cached for an hour. | `pr_notable.ranked_elsewhere_ids` |
| **Notable (H2H PR view)** | Opponents highlighted in the player H2H "PR view": PR notable **or** ranked elsewhere. | `PlayerDetailView` |
| **PR rank** | A string: `1`, `2`, … then `HM` (honorable mention) and `IM` (inactive). Always sort with `_rank_sort_key`. | `main/views.py` |

## Elo

| Term | Meaning | Where |
| --- | --- | --- |
| **Elo / rating** | Evidence for the PR team, not a ranking; the PR itself is decided by people. It is built from PR-eligible sets, and rebuilt in full by `recompute_elo`. | `main/elo.py`, `main/ELO.md` |
| **Provisional** | A player with fewer than `PROVISIONAL_SETS` (10) rated sets; early sets move their rating faster. | `elo.py` |
| **Expected / win chance** | A player's chance of winning a set, before it is played, from both ratings (`SetRating.player1_expected`). | `SetRating` |
| **Run odds** | For one player at one event: every set's pre-set chance of the result that actually happened, multiplied together. Lower means the run was harder. | `elo_queries.player_elo_by_tournament` |
| **Hardest wins / key wins** | A player's **10** event wins (placement 1) with the lowest run odds. They are the gold ◆ on Elo charts and the journey chart. | `elo_queries.key_win_ids` |
| **Beat the odds (journey)** | Sets won with a pre-set chance of **35% or less**, hardest first. The journey info panel lists them, and the biggest one is the "Biggest upset" chapter. | journey API |
| **Per event / Timeline** | The two x-axis modes on Elo line charts. Per event (mode A) gives each event equal room. Timeline (mode B) uses real dates, so time away shows as a gap. Player charts default to Per event; PR-analysis charts default to Timeline. | `static/js/elo/elo-timeline.js` |

## Series

| Term | Meaning | Where |
| --- | --- | --- |
| **Series** | A recurring tournament: a weekly, monthly, circuit or recurring major (`TournamentSeries`). Tournaments link to one with `Tournament.series`. | `main/series.py` |
| **Series status** | `suggested` means made by `group_tournament_series` and not yet reviewed. `confirmed` means accepted by staff; public pages only show confirmed series. `hidden` means rejected. | `TournamentSeries.status` |
| **Series source** | On each tournament: `auto` means placed by the grouping command (which may move it again); `manual` means placed by staff and never changed automatically. | `Tournament.series_source` |
| **Kind** | Weekly, Bi-weekly, Monthly, Circuit, Major or Other. At first it is a **guess** from the spacing of event dates, and guesses aren't reliable, so there is no public filter on it. It can be corrected on the manage page, and a player's "Home series" only uses series with confirmed details. | `TournamentSeries.kind` |
| **Confirmed details** | Schedule day and time, venue, address, notes and links that a person has saved on `/series/<slug>/manage/`. Public pages show only these. Guessed values (kind, usual weekday, venue, city) stay staff-only until saved. | `details_confirmed` |
| **Series manager** | A user, usually a TO, allowed to edit one series' details. Staff can edit every series. | `TournamentSeries.managers` |
| **Active series** | For a confirmed series: `is_active`, as set by staff or managers. For a series with no saved details: an event in the **last 60 days**. A stopgap, because annual events don't fit it; the goal is fully user-managed. | `views_series` |

## Replays and per-game data

| Term | Meaning | Where |
| --- | --- | --- |
| **Replay archive** | A TO's zip of per-set zips named `<Bracket> <Round> - <Tag> (<Chars>) vs <Tag> (<Chars>)`, each holding `.slp` games. Anything that isn't a `.slp` file, such as `enforcer.csv`, is ignored and never stored. | `main/replays/archive.py` |
| **Match status** | `auto` or `manual` means linked to a site `Set`. `side` means a side bracket (e.g. an amateur bracket) that isn't in the site's data. `unmatched` means it needs review. | `ReplaySet.match_status` |
| **Published** | Only published replay sets are visible, downloadable or counted anywhere. Unpublishing takes a set's games back out of the stats. | `ReplaySet.is_published` |
| **Tag alias** | Another tag a player appeared under, learned from replays (e.g. FalcoYaoi → Soph). | `PlayerTagAlias` |
| **Game** | One game of a set: stage, characters, winner and stocks. `source` is `replay` (exact, and always wins), `startgg` (as reported) or `manual`. | `Game` |
| **Coverage** | The share of sets in scope that have game data. It is shown with every stage and character stat. | `main/game_stats.py` |
| **Frame numbers** | slippi-js frames start at −123, and the timer starts at 0. Slippi Lab's frame index is the frame number + 123. `duration_frames` = last frame + 39. | `main/replays/constants.py` |

## Access and accounts

| Term | Meaning | Where |
| --- | --- | --- |
| **Access level** | Each feature switch is **Off**, **Logged-in users** or **Everyone**, set in Site Switches (`/admin/main/sitesettings/`). Off returns "not found"; Logged-in sends visitors to the login page. | `main/site_settings.py` |
| **Plain switches** | `journey_v2`, `replay_upload` and the default journey layout: plain on/off settings, not access levels. | `SiteSettings` |
| **Daily limits** | The replay games each account can watch per day (200) and downloads per day (20). Staff are exempt. | `site_settings.use_quota` |
| **Tournament Organizer (TO)** | A user in the "Tournament Organizers" group: can upload replays, and can manage any series they are a manager of. | migration 0056 |
| **"This is me"** | `UserProfile.player` links an account to a Player. It exists in the database only; there is no page for it yet. | `UserProfile` |
