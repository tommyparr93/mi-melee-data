// Timeline layout: stat cards on top, full-width map with a floating info panel,
// the Elo chart strip (the scrubber) under the map, then the controls.
// The info panel covers the right side of the map on wide screens, so the camera
// is padded to keep the player in the visible part.
export function init({ signal }) {
    const wide = () => window.matchMedia('(min-width: 992px)').matches;
    return {
        mapPadding() {
            const panel = document.querySelector('.jv-layout-timeline .jv-float');
            return wide() && panel ? { top: 0, bottom: 0, left: 0, right: panel.offsetWidth + 24 } : { top: 0, bottom: 0, left: 0, right: 0 };
        },
        signal,
    };
}
