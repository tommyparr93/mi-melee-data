// Timeline layout (the lead): stat cards on top, full-width map with a chapter
// bar, a floating info panel and map tools, then the Elo chart strip (the
// scrubber) and controls. The info panel covers the right of the map on wide
// screens and the chapter bar the top, so the camera is padded to keep the
// player in the clear part of the map.
export function init({ signal }) {
    const wide = () => window.matchMedia('(min-width: 992px)').matches;
    return {
        mapPadding() {
            const panel = document.querySelector('.jv-layout-timeline .jv-float');
            const chapters = document.querySelector('.jv-layout-timeline .jv-chapters');
            const top = chapters && !chapters.hidden ? 44 : 0;
            return wide() && panel ? { top, bottom: 0, left: 40, right: panel.offsetWidth + 24 } : { top, bottom: 0, left: 0, right: 0 };
        },
        signal,
    };
}
