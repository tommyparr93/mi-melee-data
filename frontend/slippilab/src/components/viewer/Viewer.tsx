import { createMemo, For, Match, onCleanup, onMount, Show, Switch } from "solid-js";
import { Camera } from "~/components/viewer/Camera";
import { HUD } from "~/components/viewer/HUD";
import { Players } from "~/components/viewer/Player";
import { Stage } from "~/components/viewer/Stage";
import { Item } from "~/components/viewer/Item";
import { replayStore } from "~/state/replayStore";
import { Controls } from "~/components/viewer/Controls";
import { registerShortcuts } from "~/components/viewer/shortcuts";
import { DRAWN_STAGE_IDS, showControls } from "~/embed/config";
import { embedStatus } from "~/embed/bridge";
import { stageNameByExternalId } from "~/common/ids";

function Scene(props: { class: string }) {
  const items = createMemo(
    () => replayStore.replayData?.frames[replayStore.frame].items ?? []
  );
  return (
    <svg class={props.class} viewBox="-365 -300 730 600">
      {/* up = positive y axis */}
      <g class="-scale-y-100">
        <Camera>
          <Stage />
          <Players />
          <For each={items()}>{(item) => <Item item={item} />}</For>
        </Camera>
        <HUD />
      </g>
    </svg>
  );
}

export function Viewer() {
  return (
    <div class="flex flex-col overflow-y-auto pb-4">
      <Show when={replayStore.replayData}>
        <Scene class="rounded-t border bg-slate-50" />
        <Controls />
      </Show>
    </div>
  );
}

/** Viewer-only layout for ?embed=1: fills the iframe, no library or panels. */
export function EmbedViewer() {
  let cleanup: (() => void) | undefined;
  onMount(() => (cleanup = registerShortcuts()));
  onCleanup(() => cleanup?.());

  const stageNotDrawn = createMemo(() => {
    const stageId = replayStore.replayData?.settings.stageId;
    return stageId !== undefined && !DRAWN_STAGE_IDS.includes(stageId)
      ? stageNameByExternalId[stageId] ?? `stage ${stageId}`
      : undefined;
  });

  return (
    <div class="flex h-screen flex-col bg-slate-50">
      <Switch>
        <Match when={embedStatus().state === "error"}>
          <div class="flex flex-1 items-center justify-center p-4 text-center text-slate-700">
            {(embedStatus() as { message: string }).message}
          </div>
        </Match>
        <Match when={replayStore.replayData && embedStatus().state !== "loading"}>
          <div class="relative min-h-0 flex-1">
            <Scene class="h-full w-full" />
            <Show when={stageNotDrawn()}>
              <div class="absolute top-1 left-1 rounded bg-white/80 px-2 py-0.5 text-xs text-slate-700">
                {stageNotDrawn()} isn't drawn; players and items still are.
              </div>
            </Show>
          </div>
          <Show when={showControls}>
            <Controls />
          </Show>
        </Match>
        <Match when={true}>
          <div class="flex flex-1 items-center justify-center text-slate-500">
            <Show when={embedStatus().state === "loading"} fallback="Waiting for a replay">
              Loading replay
            </Show>
          </div>
        </Match>
      </Switch>
    </div>
  );
}
