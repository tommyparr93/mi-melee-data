/* @refresh reload */
import { createDropzone } from "@solid-primitives/upload";
import "@thisbeyond/solid-select/style.css";
import { Show } from "solid-js";
import { filterFiles } from "~/common/util";
import { ToastGroup } from "~/components/common/toaster";
import { Navigation } from "~/components/panels/Navigation";
import { Sidebar } from "~/components/panels/Sidebar";
import { TopBar } from "~/components/panels/TopBar";
import { EmbedViewer, Viewer } from "~/components/viewer/Viewer";
import { startBridge } from "~/embed/bridge";
import { isEmbed } from "~/embed/config";
import { fileStore, load } from "~/state/fileStore";
import { localLibrary } from "~/state/selectionStore";
import { replayStore } from "~/state/replayStore";
import { fetchAnimations } from "~/viewer/animationCache";
import "~/state/fileStore";
import "~/state/replayStore";
import "~/state/selectionStore";
import { setSidebar } from "~/state/navigationStore";

async function loadFromUrl(url: string, startFrame: number): Promise<void> {
  const target = new URL(url, location.href);
  if (target.origin !== location.origin) {
    throw new Error("replayUrl must be on this site");
  }
  setSidebar("local replays");
  const response = await fetch(target);
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  const name = target.pathname.split("/").at(-1) ?? "url.slp";
  await load([new File([await response.blob()], name)], startFrame);
  if (fileStore.stubs.length > 0) {
    await localLibrary.select(fileStore.stubs[0]);
  }
}

export function App() {
  if (isEmbed) {
    // Viewer only: no library, panels, uploads, toasts or drop zone. The host
    // page drives it through postMessage (src/embed/bridge.ts).
    document.body.classList.add("overflow-hidden");
    startBridge();
    return <EmbedViewer />;
  }

  // Get started fetching the most popular characters
  void fetchAnimations(20); // Falco
  void fetchAnimations(2); // Fox
  void fetchAnimations(0); // Falcon
  void fetchAnimations(9); // Marth

  // Make the whole screen a dropzone
  const { setRef: dropzoneRef } = createDropzone({
    onDrop: async (uploads) => {
      setSidebar("local replays");
      const files = uploads.map((upload) => upload.file);
      const filteredFiles = await filterFiles(files);
      await load(filteredFiles);
    },
  });

  // Load a replay from ?replayUrl=/path/to/game.slp (this site only).
  const url = new URLSearchParams(location.search).get("replayUrl");
  const frameParse = Number(location.hash.split("#").at(-1));
  const startFrame = Number.isNaN(frameParse) ? 0 : frameParse;
  if (url !== null) {
    void loadFromUrl(url, startFrame).catch((e) =>
      console.error("Error: could not load replay", url, e)
    );
  }

  return (
    <>
      <Show
        when={!replayStore.isFullscreen}
        fallback={
          <div class="flex h-screen flex-col justify-between overflow-y-auto">
            <Viewer />
          </div>
        }
      >
        <div
          class="flex h-full flex-col-reverse gap-4 lg:h-screen lg:flex-row"
          ref={dropzoneRef}
        >
          <Navigation />
          <Sidebar />
          <div class="flex max-h-screen flex-grow flex-col gap-2 pt-2 pr-4 pl-4 lg:pl-0">
            <TopBar />
            <Viewer />
          </div>
        </div>
      </Show>
      <ToastGroup />
    </>
  );
}
