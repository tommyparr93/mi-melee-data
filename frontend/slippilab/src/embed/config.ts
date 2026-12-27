// Settings for running Slippi Lab inside the MI Melee Stats site.
//
//   ?embed=1      viewer-only UI for an <iframe>, driven by postMessage
//   ?controls=0   (embed only) hide the built-in control bar; the host page
//                 draws its own controls
//   ?zips=/path/  where the character animation zips live (same origin only)
//
// A page can also set window.SLIPPILAB_ZIPS_URL before the bundle loads.

const params = new URLSearchParams(location.search);

export const isEmbed = params.get("embed") === "1";
export const showControls = !isEmbed || params.get("controls") !== "0";

const DEFAULT_ZIPS_URL = "/replay-assets/zips/";

function withSlash(path: string): string {
  return path.endsWith("/") ? path : path + "/";
}

function resolveZipsBase(): string {
  const fromQuery = params.get("zips");
  if (fromQuery !== null) {
    try {
      const url = new URL(fromQuery, location.href);
      if (url.origin === location.origin) {
        return withSlash(url.pathname);
      }
    } catch {
      // fall through to the default
    }
    return DEFAULT_ZIPS_URL;
  }
  const fromGlobal = (window as unknown as { SLIPPILAB_ZIPS_URL?: unknown })
    .SLIPPILAB_ZIPS_URL;
  if (typeof fromGlobal === "string" && fromGlobal !== "") {
    return withSlash(fromGlobal);
  }
  return DEFAULT_ZIPS_URL;
}

export const zipsBase = resolveZipsBase();

/** Frames array index = slippi-js frame number + 123. */
export const FRAME_OFFSET = 123;

/** Stages Slippi Lab can draw. Others still play, without the stage outline. */
export const DRAWN_STAGE_IDS = [2, 3, 8, 28, 31, 32];

export type OutMessage =
  | { type: "ready" }
  | { type: "loaded"; lastFrame: number; stageId: number; stageDrawn: boolean }
  | { type: "frame"; frame: number; playing: boolean }
  | { type: "ended" }
  | { type: "error"; message: string }
  | { type: "highlight"; delta: 1 | -1 };

/** Send a message to the parent page (same origin only). No-op when not embedded. */
export function postToParent(message: OutMessage): void {
  if (!isEmbed || window.parent === window) {
    return;
  }
  window.parent.postMessage(
    { source: "slippilab", ...message },
    location.origin
  );
}
