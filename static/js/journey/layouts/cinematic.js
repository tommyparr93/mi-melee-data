// Cinematic layout: the map fills the viewport; stats, the Elo sparkline and the
// controls float over it. A "Details" drawer holds the sets and the event list,
// and "Hide overlays" leaves just the map and the controls.
export function init({ signal }) {
    const root = document.querySelector('.jv-layout-cinematic');
    const drawer = root.querySelector('[data-j="drawer"]');
    const toggles = root.querySelectorAll('[data-j="drawer-toggle"]');

    function setDrawer(open) {
        drawer.classList.toggle('open', open);
        drawer.setAttribute('aria-hidden', open ? 'false' : 'true');
        drawer.inert = !open;
        toggles.forEach((b) => b.setAttribute('aria-expanded', open ? 'true' : 'false'));
        if (open) drawer.querySelector('.jv-drawer-close').focus({ preventScroll: true });
    }
    setDrawer(false);
    toggles.forEach((b) => b.addEventListener('click', () => setDrawer(!drawer.classList.contains('open')), { signal }));
    root.querySelector('.jv-drawer-close').addEventListener('click', () => setDrawer(false), { signal });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && drawer.classList.contains('open')) setDrawer(false);
    }, { signal });

    const hide = root.querySelector('[data-j="overlays-toggle"]');
    hide.addEventListener('click', () => {
        const off = root.classList.toggle('overlays-off');
        hide.setAttribute('aria-pressed', off ? 'true' : 'false');
        hide.textContent = off ? 'Show overlays' : 'Hide overlays';
    }, { signal });

    const wide = () => window.matchMedia('(min-width: 768px)').matches;
    return {
        // Keep the player clear of the stat strip (top), the event card (left)
        // and the controls (bottom).
        mapPadding() {
            if (root.classList.contains('overlays-off')) return { top: 0, bottom: 90, left: 0, right: 0 };
            const card = root.querySelector('.jv-cine-card');
            const top = root.querySelector('.jv-cine-top');
            const bottom = root.querySelector('.jv-cine-bottom');
            return {
                top: top ? top.offsetHeight + 10 : 0,
                bottom: bottom ? bottom.offsetHeight + 10 : 0,
                left: wide() && card ? card.offsetWidth + 20 : 0,
                right: 0,
            };
        },
    };
}
