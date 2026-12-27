// Split layout: the map on the left fills the window height; the right column
// scrolls and holds the info panel, Elo chart, controls and event list.
// Nothing covers the map, so no camera padding is needed.
export function init() {
    return {
        mapPadding() { return { top: 0, bottom: 0, left: 0, right: 0 }; },
    };
}
