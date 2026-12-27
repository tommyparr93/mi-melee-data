# Slippi Lab fork for MI Melee Stats

Upstream: https://github.com/frankborden/slippilab, commit
`ba4e09172344d1e7957de2d8a6eebab31632d92f` (MIT, see `LICENSE`). The license
covers the code only, not Melee's game content.

## Build

```bash
npm ci --ignore-scripts
npm run build        # writes ../../static/vendor/slippilab/ (committed, ~0.9 MB)
```

The character animation zips (`public/zips/`, about 88 MB) are **not** in this
repository. The site serves them from `SLIPPILAB_ZIPS_ROOT` at
`/replay-assets/zips/<name>.zip`.

## Changes from upstream

Carried over from the earlier offline copy (`offline/replays/slippilab-changes.patch`):
- `?replayUrl=` loads a replay from the same site (it was broken upstream).
- Material Icons are bundled (`material-icons` package) instead of Google Fonts.
- The cloud replay list isn't fetched (that service isn't ours).
- `vite-tsconfig-paths` replaced by a plain `~` alias.

Added here:
- `vite.config.ts`: `base` is `/static/vendor/slippilab/`; the build goes
  straight to the site's `static/vendor/slippilab/`.
- `src/embed/config.ts`: `?embed=1` (viewer only), `?controls=0` (hide the
  built-in control bar) and the animation zip location: `?zips=/path/` (same
  origin only), else `window.SLIPPILAB_ZIPS_URL`, else `/replay-assets/zips/`.
  It has to be outside `/static/` because Django's runserver owns that prefix.
- `src/embed/bridge.ts`: the postMessage API (below) and URL loading for embed
  mode. It bypasses the file library, so the legal-stage filter in `worker.ts`
  doesn't apply: non-tournament stages play without the stage outline and a
  note says so.
- `src/components/App.tsx`: in embed mode renders only `EmbedViewer` (no
  sidebar, top bar, upload/cloud/share, landing, toasts or drop zone).
- `src/components/viewer/Viewer.tsx`: `EmbedViewer` fills the iframe and shows
  loading and error states.
- `src/components/viewer/shortcuts.ts`: the keyboard shortcuts, moved out of
  `Controls.tsx` so they work when the control bar is hidden. In embed mode `[`
  and `]` (file navigation) are off, `'` and `;` ask the host page for the
  next/previous highlight, `f` uses the browser's fullscreen, and space/arrows
  don't scroll the host page.
- `src/state/replayStore.tsx`: playback speeds 0.25x, 0.5x, 1x, 2x (`setSpeed`,
  also buttons in `Controls.tsx`; holding up/down still slows/speeds up
  temporarily); `loadReplayBuffer` for embed mode; in embed mode playback stops
  at the last frame (posting `ended`) and seeking clamps instead of wrapping.
- `src/viewer/animationCache.ts`: zips come from the configurable location.
- Removed `screenshot.png` and `logo-square.png` to keep the repo small; `logo.png` loads from the build base so it works under any page URL.

## postMessage API (embed mode)

Only messages from `window.parent` on the same origin are accepted; replies go
to `location.origin`. Frame numbers are slippi-js frames (the first frame is
-123, the game timer starts at 0); internally the frames array index is frame + 123.

In (host to viewer):

| Message | Effect |
| --- | --- |
| `{type:'load', url, frame?, autoplay?}` | Load a same-origin `.slp` URL, optionally starting at `frame`; plays unless `autoplay:false` |
| `{type:'seek', frame}` | Jump to a frame |
| `{type:'play'}`, `{type:'pause'}` | Play (from the start if at the end) or pause |
| `{type:'speed', value}` | `0.25`, `0.5`, `1` or `2` |
| `{type:'step', delta}` | Pause and move `delta` frames |

Out (viewer to host), each with `source:'slippilab'`:

| Message | When |
| --- | --- |
| `{type:'ready'}` | Listener installed; send `load` now |
| `{type:'loaded', lastFrame, stageId, stageDrawn}` | A replay is ready |
| `{type:'frame', frame, playing}` | Current frame, about 10 times a second, and at once on play/pause |
| `{type:'ended'}` | Playback reached the last frame |
| `{type:'error', message}` | Load or parse failure (a 429 body is passed through as the message) |
| `{type:'highlight', delta}` | The `'`/`;` keys were pressed inside the iframe |
