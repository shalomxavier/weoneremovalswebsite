(() => {
    'use strict';

    document.addEventListener('submit', (event) => {
        event.preventDefault();
        event.stopImmediatePropagation();
    }, true);

    document.addEventListener('DOMContentLoaded', () => {
        const banner = document.querySelector('.staging-review-banner');
        if (!banner) return;
        const updateOffset = () => {
            document.documentElement.style.setProperty('--staging-banner-height', `${banner.getBoundingClientRect().height}px`);
        };
        updateOffset();
        new ResizeObserver(updateOffset).observe(banner);
    });
})();
