// postMessage API for the embedded viewer (?embed=1). Both directions are
// same-origin only: incoming messages must come from window.parent on this
// origin, and outgoing ones are posted with targetOrigin = location.origin.
//
// In:  {type:'load', url, frame?, autoplay?}   frame is a slippi-js frame (-123 = first)
//      {type:'seek', frame}                    slippi-js frame
//      {type:'play'} | {type:'pause'}
//      {type:'speed', value: 0.25|0.5|1|2}
//      {type:'step', delta}                    frames; pauses first
// Out: {source:'slippilab', type:'ready'}
//      {..., type:'loaded', lastFrame, stageId, stageDrawn}
//      {..., type:'frame', frame, playing}     throttled to about 10 per second
//      {..., type:'ended'} | {..., type:'error', message}
//      {..., type:'highlight', delta}          the ' and ; keys, for the host's list
import { createEffect, createRoot, createSignal, on } from "solid-js";
import {
  DRAWN_STAGE_IDS,
  FRAME_OFFSET,
  postToParent,
} from "~/embed/config";
import {
  adjust,
  jump,
  loadReplayBuffer,
  pause,
  play,
  replayStore,
  setSpeed,
  SPEEDS,
  Speed,
} from "~/state/replayStore";

const [status, setStatus] = createSignal<
  { state: "idle" | "loading" | "ready" } | { state: "error"; message: string }
>({ state: "idle" });
/** Loading / error state for the embed UI. */
export const embedStatus = status;

let loadToken = 0;

export async function loadUrl(
  url: string,
  slippiFrame: number | undefined,
  autoplay: boolean
): Promise<void> {
  const token = ++loadToken;
  setStatus({ state: "loading" });
  pause();
  try {
    const target = new URL(url, location.href);
    if (target.origin !== location.origin) {
      throw new Error("Replays can only be loaded from this site.");
    }
    const response = await fetch(target);
    if (!response.ok) {
      if (response.status === 429) {
        // The site explains its daily limit in a short plain-text body.
        const text = (await response.text()).trim().slice(0, 300);
        throw new Error(text || "Daily replay limit reached.");
      }
      throw new Error(
        response.status === 404
          ? "This replay file was not found."
          : `Could not load the replay (HTTP ${response.status}).`
      );
    }
    if (response.redirected && !new URL(response.url).pathname.endsWith(".slp")) {
      throw new Error("Please log in to watch this replay.");
    }
    const buffer = await response.arrayBuffer();
    if (token !== loadToken) return; // a newer load started meanwhile
    const start =
      typeof slippiFrame === "number" && Number.isFinite(slippiFrame)
        ? slippiFrame + FRAME_OFFSET
        : 0;
    let replay;
    try {
      replay = loadReplayBuffer(buffer, start, autoplay);
    } catch (e) {
      console.error(e);
      throw new Error("This replay file could not be read.");
    }
    setStatus({ state: "ready" });
    const stageId = replay.settings.stageId;
    postToParent({
      type: "loaded",
      lastFrame: replay.frames.length - 1 - FRAME_OFFSET,
      stageId,
      stageDrawn: DRAWN_STAGE_IDS.includes(stageId),
    });
    sendFrame();
  } catch (e) {
    if (token !== loadToken) return;
    const message = e instanceof Error ? e.message : String(e);
    setStatus({ state: "error", message });
    postToParent({ type: "error", message });
  }
}

// --- frame updates, throttled ---------------------------------------------
const FRAME_INTERVAL_MS = 100;
let lastSent = 0;
let pending: number | undefined;

function sendFrame(): void {
  if (replayStore.replayData === undefined) return;
  lastSent = performance.now();
  if (pending !== undefined) {
    clearTimeout(pending);
    pending = undefined;
  }
  postToParent({
    type: "frame",
    frame: replayStore.frame - FRAME_OFFSET,
    playing: replayStore.running,
  });
}

function scheduleFrame(): void {
  const wait = FRAME_INTERVAL_MS - (performance.now() - lastSent);
  if (wait <= 0) {
    sendFrame();
  } else if (pending === undefined) {
    pending = window.setTimeout(sendFrame, wait);
  }
}

function onMessage(event: MessageEvent): void {
  if (event.origin !== location.origin || event.source !== window.parent) {
    return;
  }
  const message = event.data;
  if (message === null || typeof message !== "object") return;
  switch (message.type) {
    case "load":
      if (typeof message.url === "string") {
        void loadUrl(
          message.url,
          typeof message.frame === "number" ? message.frame : undefined,
          message.autoplay !== false
        );
      }
      break;
    case "seek":
      if (typeof message.frame === "number" && Number.isFinite(message.frame)) {
        jump(Math.round(message.frame) + FRAME_OFFSET);
        sendFrame();
      }
      break;
    case "play":
      play();
      break;
    case "pause":
      pause();
      break;
    case "speed":
      if (SPEEDS.includes(message.value)) {
        setSpeed(message.value as Speed);
      }
      break;
    case "step":
      if (typeof message.delta === "number" && Number.isFinite(message.delta)) {
        pause();
        adjust(Math.round(message.delta));
        sendFrame();
      }
      break;
  }
}

let started = false;

/** Start listening to the host page, then announce readiness. */
export function startBridge(): void {
  if (started) return;
  started = true;
  window.addEventListener("message", onMessage);
  createRoot(() => {
    createEffect(on(() => replayStore.frame, scheduleFrame, { defer: true }));
    // Play/pause changes go out at once so the host's button stays in sync.
    createEffect(on(() => replayStore.running, sendFrame, { defer: true }));
  });
  // Standalone use: /viewer/?embed=1&replayUrl=/replays/file/1.slp#300
  const url = new URLSearchParams(location.search).get("replayUrl");
  if (url !== null) {
    const frame = Number(location.hash.replace(/^#(f=)?/, ""));
    void loadUrl(url, location.hash && !Number.isNaN(frame) ? frame : undefined, true);
  }
  postToParent({ type: "ready" });
}
