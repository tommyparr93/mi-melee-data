import { For, onCleanup, onMount, Show } from "solid-js";
import { MinusIcon, PlusIcon } from "~/components/common/icons";
import { registerShortcuts } from "~/components/viewer/shortcuts";
import { isEmbed } from "~/embed/config";
import {
  replayStore,
  adjust,
  jump,
  pause,
  setSpeed,
  SPEEDS,
  toggleFullscreen,
  togglePause,
} from "~/state/replayStore";

export function Controls() {
  // When embedded, the Viewer registers shortcuts itself (the control bar
  // may be hidden).
  if (!isEmbed) {
    let cleanup: (() => void) | undefined;
    onMount(() => (cleanup = registerShortcuts()));
    onCleanup(() => cleanup?.());
  }

  let seekbarInput!: HTMLInputElement;

  return (
    <div class="flex flex-wrap items-center justify-evenly gap-4 rounded-b border border-t-0 py-1 px-2 text-slate-800">
      <Show
        when={replayStore.running}
        fallback={
          <div
            class="material-icons cursor-pointer text-[32px] leading-none"
            onClick={() => togglePause()}
            aria-label="Resume playback"
          >
            play_arrow
          </div>
        }
      >
        <div
          class="material-icons cursor-pointer text-[32px]"
          onClick={() => togglePause()}
          aria-label="pause playback"
        >
          pause
        </div>
      </Show>
      <div class="flex items-center gap-1">
        <div
          class="material-icons cursor-pointer text-[32px]"
          onClick={() => adjust(-120)}
          aria-label="Rewind 2 seconds"
        >
          history
        </div>
        <MinusIcon
          class="h-6 w-6"
          role="button"
          title="previous frame"
          onClick={() => {
            pause();
            adjust(-1);
          }}
        >
          -
        </MinusIcon>
        <label for="seekbar" class="font-mono text-sm">
          {replayStore.isDebug ? replayStore.frame - 123 : replayStore.frame}
        </label>
        <PlusIcon
          class="h-6 w-6"
          role="button"
          title="next frame"
          onClick={() => {
            pause();
            adjust(1);
          }}
        >
          +
        </PlusIcon>
        <div
          class="material-icons cursor-pointer text-[32px]"
          onClick={() => adjust(120)}
          aria-label="Skip ahead 2 seconds"
        >
          update
        </div>
      </div>
      <input
        id="seekbar"
        class="flex-grow accent-slippi-500"
        type="range"
        ref={seekbarInput}
        value={replayStore.frame}
        max={replayStore.replayData!.frames.length - 1}
        onInput={() => jump(seekbarInput.valueAsNumber)}
      />
      <div class="flex items-center gap-1 text-sm" role="group" aria-label="Playback speed">
        <For each={SPEEDS}>
          {(speed) => (
            <button
              type="button"
              class="rounded border px-1"
              classList={{
                "bg-slippi-500 text-white border-slippi-500":
                  replayStore.speed === speed,
              }}
              aria-pressed={replayStore.speed === speed}
              onClick={() => setSpeed(speed)}
            >
              {speed}x
            </button>
          )}
        </For>
      </div>
      <Show when={!isEmbed}>
        <div
          class="material-icons cursor-pointer text-[32px]"
          onClick={() => toggleFullscreen()}
          aria-label="Toggle fullscreen mode"
        >
          {replayStore.isFullscreen ? "fullscreen_exit" : "fullscreen"}
        </div>
      </Show>
    </div>
  );
}
