import { isEmbed } from "~/embed/config";
import {
  adjust,
  jumpPercent,
  nextHighlight,
  pause,
  previousHighlight,
  speedFast,
  speedNormal,
  speedSlow,
  toggleDebug,
  toggleFullscreen,
  togglePause,
  zoomIn,
  zoomOut,
} from "~/state/replayStore";
import { currentSelectionStore } from "~/state/selectionStore";

// Keys the browser would otherwise use to scroll the page (or the host page
// when embedded in an iframe).
const SCROLL_KEYS = new Set([" ", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);

function toggleDocumentFullscreen(): void {
  if (document.fullscreenElement) {
    void document.exitFullscreen();
  } else {
    void document.documentElement.requestFullscreen?.().catch(() => {
      // The iframe may lack allow="fullscreen"; nothing else to do.
    });
  }
}

function onKeyDown(event: KeyboardEvent): void {
  if (event.ctrlKey || event.metaKey || event.altKey) {
    return;
  }
  const target = event.target as HTMLElement | null;
  if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) {
    if (!(target as HTMLInputElement).type?.match(/range/)) {
      return;
    }
  }
  if (isEmbed && SCROLL_KEYS.has(event.key)) {
    event.preventDefault();
  }
  switch (event.key) {
    case "k":
    case "K":
    case " ":
      togglePause();
      break;
    case "ArrowRight":
    case "l":
    case "L":
      adjust(120);
      break;
    case "ArrowLeft":
    case "j":
    case "J":
      adjust(-120);
      break;
    case ".":
    case ">":
      pause();
      adjust(1);
      break;
    case ",":
    case "<":
      pause();
      adjust(-1);
      break;
    case "0":
    case "1":
    case "2":
    case "3":
    case "4":
    case "5":
    case "6":
    case "7":
    case "8":
    case "9":
      jumpPercent(Number(event.key) * 0.1); // convert 3 => 30%
      break;
    case "ArrowUp":
      speedSlow();
      break;
    case "ArrowDown":
      speedFast();
      break;
    case "-":
    case "_":
      zoomOut();
      break;
    case "=":
    case "+":
      zoomIn();
      break;
    case "]":
    case "}":
      if (!isEmbed) void currentSelectionStore().nextFile();
      break;
    case "[":
    case "{":
      if (!isEmbed) void currentSelectionStore().previousFile();
      break;
    case "'":
    case '"':
      nextHighlight();
      break;
    case ";":
    case ":":
      previousHighlight();
      break;
    case "d":
    case "D":
      toggleDebug();
      break;
    case "f":
    case "F":
      if (isEmbed) {
        toggleDocumentFullscreen();
      } else {
        toggleFullscreen();
      }
      break;
  }
}

function onKeyUp({ key }: KeyboardEvent): void {
  switch (key) {
    case "ArrowUp":
    case "ArrowDown":
      speedNormal();
      break;
  }
}

/** Listen for the viewer's keyboard shortcuts. Returns a cleanup function. */
export function registerShortcuts(): () => void {
  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("keyup", onKeyUp);
  return () => {
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("keyup", onKeyUp);
  };
}
