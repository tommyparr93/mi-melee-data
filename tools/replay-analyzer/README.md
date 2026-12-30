# Replay analyser

Reads Slippi `.slp` replays with [slippi-js](https://github.com/project-slippi/slippi-js) and prints one JSON
object per game (JSON Lines). The Django side (`main/replays/analyze.py`) runs it and stores the result on
`ReplayGame` and `ReplayPlayerGame`.

The server does **not** run this folder. It runs the single bundled file `main/replays/node/analyze.cjs`, which is
committed, so production only needs a `node` binary (Node 18 or newer) and no `npm install`.

## Build

```bash
cd tools/replay-analyzer
npm install        # uses the pinned versions in package-lock.json
npm run build      # writes ../../main/replays/node/analyze.cjs
```

Commit the rebuilt `analyze.cjs` together with the source change. If the output changes in any way the site
should pick up, bump `STATS_VERSION` in `src/analyze.js` and run `manage.py reanalyze_replays` afterwards.

## Run

```bash
node src/analyze.js game1.slp game2.slp          # paths as arguments
printf '%s\n' a.slp b.slp | node src/analyze.js  # or one path per line on stdin
node src/analyze.js --version                    # {"stats_version": N}
```

One Node start handles many games; starting Node and loading slippi-js costs more than reading a short game.
A file that can't be read prints `{"path", "ok": false, "error"}` and the run carries on.

## Output (one line per game)

- Ports are 1 to 4 (slippi-js `playerIndex + 1`).
- Frames are slippi-js frame numbers: -123 is the first frame and -39 the first playable one.
- `duration_frames` counts frames from -39 to the last frame, so seconds are `duration_frames / 60`.

| Key | Contents |
| --- | --- |
| `settings` | `stage_id`, `slp_version`, `is_teams`, `is_pal`, `players[]` with `port`, `character_id` (external id), `costume`, `nametag`, `display_name`, `connect_code`, `type`, `start_stocks` |
| `metadata` | `start_at`, `last_frame`, `played_on`, `console_nick` |
| `game_end` | `method` (2 game, 1 time, 7 no contest/LRAS), `lras_port`, `placements[]`, `winner_port` |
| `players[]` | Per port: `won`, `stocks_remaining`, `end_percent`, `kills`, `damage_dealt`, `openings_per_kill`, `damage_per_opening`, `neutral_wins`, `neutral_win_ratio`, `counter_hits`, `trades`, `conversions`, `successful_conversions`, `l_cancel_success`, `l_cancel_fail`, `inputs_per_minute`, `digital_inputs_per_minute`, `digital_inputs`, `avg_kill_percent` |
| `stats` | Trimmed `getStats()`: `overall[]`, `action_counts[]`, `stocks[]`, `conversions[]` (no per-frame data) |
| `highlights[]` | Kills and big conversions (40%+ or killing), sorted by `start_frame` |

## Licence

slippi-js is LGPL-3.0-or-later (see `node_modules/@slippi/slippi-js/LICENSE`); the bundle names it in its header comment. This folder's own code is MIT
like the rest of the site.
