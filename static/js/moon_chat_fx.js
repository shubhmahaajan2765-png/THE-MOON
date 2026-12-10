(function (window, document) {
    'use strict';

    if (window.MoonChatFX) return;

    const STYLE_ID = 'moon-chat-fx-styles';
    const BAR_ID = 'moonChatNavBar';
    const CURTAIN_ID = 'moonChatPageCurtain';

    const CSS = `
        @keyframes moonPageEnter {
            0% { opacity: 0.82; }
            100% { opacity: 1; }
        }
        @keyframes moonFxBarGlow {
            0% { background-position: 0% 50%; }
            100% { background-position: 200% 50%; }
        }
        @keyframes moonFxRipple {
            0% { transform: translate(-50%, -50%) scale(0); opacity: 0.92; }
            100% { transform: translate(-50%, -50%) scale(1.15); opacity: 0; }
        }
        @keyframes moonFxRing {
            0% { transform: translate(-50%, -50%) scale(0.28); opacity: 0.95; }
            100% { transform: translate(-50%, -50%) scale(1.38); opacity: 0; }
        }
        @keyframes moonFxSpark {
            0% { transform: translate(-50%, -50%) scale(1); opacity: 1; }
            100% { transform: translate(calc(-50% + var(--dx, 0px)), calc(-50% + var(--dy, 0px))) scale(0.15); opacity: 0; }
        }
        @keyframes moonFxSweep {
            0% { transform: translateX(-115%) skewX(-20deg); opacity: 0.85; }
            100% { transform: translateX(220%) skewX(-20deg); opacity: 0; }
        }
        @keyframes moonBackKick {
            0% { transform: translateX(0) scale(1); }
            42% { transform: translateX(-5px) scale(0.9); color: #5FBDFF; }
            100% { transform: translateX(0) scale(1); }
        }
        @keyframes moonIconPop {
            0% { transform: scale(1) rotate(0deg); }
            40% { transform: scale(1.22) rotate(-8deg); color: #5FBDFF; }
            72% { transform: scale(0.95) rotate(5deg); color: #ff77c8; }
            100% { transform: scale(1) rotate(0deg); }
        }
        @keyframes moonModalRise {
            0% { opacity: 0; transform: translateY(18px) scale(0.96); }
            100% { opacity: 1; transform: none; }
        }
        @keyframes moonModalDrop {
            0% { opacity: 1; transform: none; }
            100% { opacity: 0; transform: translateY(14px) scale(0.96); }
        }
        @keyframes moonPanelPop {
            0% { opacity: 0; transform: translateY(12px) scale(0.97); }
            100% { opacity: 1; transform: none; }
        }
        body.moon-fx-enter {
            animation: moonPageEnter 220ms cubic-bezier(0.22, 1, 0.36, 1) both;
        }
        body.moon-fx-exit-back,
        body.moon-fx-exit-forward,
        body.moon-fx-exit-open {
            pointer-events: none;
            opacity: 0.88;
            transition: opacity 190ms ease !important;
        }
        #${CURTAIN_ID} {
            position: fixed;
            inset: 0;
            pointer-events: none;
            z-index: 99990;
            opacity: 0;
            transition: opacity 190ms cubic-bezier(0.22, 1, 0.36, 1), transform 190ms cubic-bezier(0.22, 1, 0.36, 1);
            background: radial-gradient(circle at center, rgba(95, 189, 255, 0.14), rgba(0, 0, 0, 0.42));
        }
        #${CURTAIN_ID}.active-back {
            opacity: 1;
            transform: translateX(0);
            background: linear-gradient(90deg, rgba(95, 189, 255, 0.16), rgba(0, 0, 0, 0.38));
        }
        #${CURTAIN_ID}.active-forward,
        #${CURTAIN_ID}.active-open {
            opacity: 1;
            background: radial-gradient(circle at 50% 40%, rgba(95, 189, 255, 0.18), rgba(255, 20, 147, 0.08) 45%, rgba(0, 0, 0, 0.4));
        }
        #${BAR_ID} {
            position: fixed;
            top: 0;
            left: 0;
            height: 3px;
            width: 0;
            z-index: 99999;
            pointer-events: none;
            background: linear-gradient(90deg, #5FBDFF, #ff1493, #8f7bff, #5FBDFF);
            background-size: 200% 100%;
            box-shadow: 0 0 14px rgba(95, 189, 255, 0.9);
            transition: width 200ms cubic-bezier(0.22, 1, 0.36, 1);
        }
        #${BAR_ID}.active {
            width: 88%;
            animation: moonFxBarGlow 900ms linear infinite;
        }
        .moon-fx-tap {
            touch-action: manipulation;
            transition: transform 180ms cubic-bezier(0.22, 1.35, 0.36, 1), box-shadow 220ms ease, border-color 220ms ease, background-color 180ms ease;
        }
        .moon-fx-tap > i,
        .moon-fx-tap > svg {
            pointer-events: none;
        }
        .moon-fx-tap:not(.moon-fx-flat):active,
        .moon-fx-tap:not(.moon-fx-flat).is-fx-pressed {
            transform: scale(0.94);
            box-shadow: 0 0 20px rgba(95, 189, 255, 0.5), inset 0 0 10px rgba(95, 189, 255, 0.16);
        }
        .moon-fx-flat:active,
        .moon-fx-flat.is-fx-pressed {
            background-color: rgba(95, 189, 255, 0.18) !important;
            box-shadow: inset 0 0 14px rgba(95, 189, 255, 0.22);
        }
        .moon-fx-tap.is-fx-opening {
            border-color: #5FBDFF !important;
            box-shadow: 0 0 24px rgba(95, 189, 255, 0.62), 0 0 38px rgba(255, 20, 147, 0.22) !important;
        }
        .moon-fx-layer {
            position: absolute;
            inset: 0;
            overflow: hidden;
            border-radius: inherit;
            pointer-events: none;
            z-index: 2;
        }
        .moon-fx-tap.is-fx-opening > .moon-fx-layer::after {
            content: '';
            position: absolute;
            inset: 0;
            width: 45%;
            background: linear-gradient(90deg, transparent, rgba(95, 189, 255, 0.42), rgba(255, 255, 255, 0.28), transparent);
            pointer-events: none;
            animation: moonFxSweep 380ms cubic-bezier(0.2, 0.8, 0.3, 1) forwards;
        }
        .moon-tap-ripple,
        .moon-fx-ripple {
            position: absolute;
            border-radius: 50%;
            pointer-events: none;
            transform: translate(-50%, -50%) scale(0);
            background: radial-gradient(circle, rgba(95, 189, 255, 0.68) 0%, rgba(255, 20, 147, 0.3) 58%, transparent 100%);
            animation: moonFxRipple 460ms cubic-bezier(0.18, 0.85, 0.32, 1) forwards;
            z-index: 2;
        }
        .moon-fx-ring {
            position: absolute;
            border-radius: 50%;
            pointer-events: none;
            border: 2px solid rgba(95, 189, 255, 0.85);
            box-shadow: 0 0 14px rgba(95, 189, 255, 0.75);
            transform: translate(-50%, -50%) scale(0.28);
            animation: moonFxRing 420ms cubic-bezier(0.16, 0.88, 0.3, 1) forwards;
            z-index: 3;
        }
        .moon-fx-spark {
            position: absolute;
            width: 5px;
            height: 5px;
            border-radius: 50%;
            pointer-events: none;
            background: #7cd8ff;
            box-shadow: 0 0 8px #5FBDFF, 0 0 12px #ff1493;
            animation: moonFxSpark 420ms cubic-bezier(0.2, 0.9, 0.3, 1) forwards;
            z-index: 4;
        }
        .moon-orb-btn {
            width: 40px !important;
            height: 40px !important;
            flex-shrink: 0 !important;
            border-radius: 50% !important;
            border: 1px solid rgba(95, 189, 255, 0.42) !important;
            background: linear-gradient(145deg, rgba(16, 26, 48, 0.88), rgba(7, 10, 20, 0.92)) !important;
            color: #eef8ff !important;
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.55), 0 0 14px rgba(95, 189, 255, 0.16);
            backdrop-filter: blur(10px);
            cursor: pointer;
        }
        .moon-orb-btn i {
            pointer-events: none;
            transition: transform 200ms ease, color 200ms ease;
        }
        .moon-back-kick i,
        i.moon-back-kick {
            animation: moonBackKick 260ms cubic-bezier(0.22, 1.3, 0.36, 1);
        }
        .moon-icon-pop i,
        i.moon-icon-pop {
            animation: moonIconPop 320ms cubic-bezier(0.22, 1.35, 0.36, 1);
        }
        .moon-modal-open {
            animation: moonModalRise 240ms cubic-bezier(0.22, 1.15, 0.36, 1) both !important;
        }
        .moon-modal-close {
            animation: moonModalDrop 180ms cubic-bezier(0.4, 0, 0.2, 1) forwards !important;
        }
        .moon-panel-open {
            animation: moonPanelPop 210ms cubic-bezier(0.22, 1.2, 0.36, 1) both !important;
        }
    `;

    let styleInjected = false;
    let isNavigating = false;
    let navTimer = null;

    function ensureChrome() {
        if (!styleInjected && document.head) {
            const existing = document.getElementById(STYLE_ID);
            if (!existing) {
                const style = document.createElement('style');
                style.id = STYLE_ID;
                style.textContent = CSS;
                document.head.appendChild(style);
            }
            styleInjected = true;
        }
        if (document.body) {
            if (!document.getElementById(BAR_ID)) {
                const bar = document.createElement('div');
                bar.id = BAR_ID;
                document.body.appendChild(bar);
            }
            if (!document.getElementById(CURTAIN_ID)) {
                const curtain = document.createElement('div');
                curtain.id = CURTAIN_ID;
                document.body.appendChild(curtain);
            }
        }
    }

    function ensureTapLayer(el) {
        let layer = Array.from(el.children).find(child => child.classList && child.classList.contains('moon-fx-layer'));
        if (!layer) {
            layer = document.createElement('span');
            layer.className = 'moon-fx-layer';
            layer.setAttribute('aria-hidden', 'true');
            el.appendChild(layer);
        }
        return layer;
    }

    function getClientPoint(el, event) {
        const rect = el.getBoundingClientRect();
        const touch = event && (event.touches?.[0] || event.changedTouches?.[0]);
        const rawX = touch ? touch.clientX : event?.clientX;
        const rawY = touch ? touch.clientY : event?.clientY;
        const hasCoords = typeof rawX === 'number' && typeof rawY === 'number' && (rawX !== 0 || rawY !== 0);
        return {
            rect,
            x: hasCoords ? rawX - rect.left : rect.width / 2,
            y: hasCoords ? rawY - rect.top : rect.height / 2,
        };
    }

    function spawnSparks(layer, x, y, count) {
        const sparkCount = count || 5;
        for (let i = 0; i < sparkCount; i += 1) {
            const angle = (Math.PI * 2 * i) / sparkCount + (Math.PI / 10);
            const dist = 16 + (i % 2) * 8;
            const spark = document.createElement('span');
            spark.className = 'moon-fx-spark';
            spark.style.left = x + 'px';
            spark.style.top = y + 'px';
            spark.style.setProperty('--dx', Math.round(Math.cos(angle) * dist) + 'px');
            spark.style.setProperty('--dy', Math.round(Math.sin(angle) * dist) + 'px');
            layer.appendChild(spark);
            window.setTimeout(() => spark.remove(), 440);
        }
    }

    function shouldUseFlatFeedback(el) {
        return el.matches('.menu-item, .context-menu-item, .pinned-store-item, .camera-menu-item, .tab, .tab-btn, .close-btn, .vis-option');
    }

    function triggerTap(el, event, options) {
        if (!el) return;
        ensureChrome();
        const opts = options || {};
        const now = Date.now();
        const lastTap = Number(el.dataset.moonFxAt || 0);
        if (!opts.force && now - lastTap < 160) return;
        el.dataset.moonFxAt = String(now);

        const computed = window.getComputedStyle(el);
        if (computed.position === 'static') el.style.position = 'relative';

        el.classList.add('moon-fx-tap', 'is-fx-pressed');
        if (shouldUseFlatFeedback(el)) el.classList.add('moon-fx-flat');
        window.setTimeout(() => el.classList.remove('is-fx-pressed'), 190);

        const { rect, x, y } = getClientPoint(el, event);
        if (!rect.width || !rect.height) return;

        const layer = ensureTapLayer(el);

        const size = Math.max(rect.width, rect.height) * 2.05;
        const ripple = document.createElement('span');
        ripple.className = 'moon-tap-ripple';
        ripple.style.width = size + 'px';
        ripple.style.height = size + 'px';
        ripple.style.left = x + 'px';
        ripple.style.top = y + 'px';
        layer.appendChild(ripple);
        window.setTimeout(() => ripple.remove(), 480);

        const ring = document.createElement('span');
        ring.className = 'moon-fx-ring';
        const ringSize = Math.min(Math.max(rect.width, rect.height) * 1.15, 110);
        ring.style.width = ringSize + 'px';
        ring.style.height = ringSize + 'px';
        ring.style.left = x + 'px';
        ring.style.top = y + 'px';
        layer.appendChild(ring);
        window.setTimeout(() => ring.remove(), 440);

        if (opts.sparks || el.matches('.moon-orb-btn, .header-icon-btn, .send-btn, .primary-action, .save-btn, .member-trigger, .pipe-card, .mate-item')) {
            spawnSparks(layer, x, y, 5);
        }
    }

    function animateIcon(el, className) {
        if (!el) return;
        el.classList.remove(className);
        void el.offsetWidth;
        el.classList.add(className);
        window.setTimeout(() => el.classList.remove(className), 340);
    }

    function resetNavigationState() {
        isNavigating = false;
        if (navTimer) {
            window.clearTimeout(navTimer);
            navTimer = null;
        }
        const bar = document.getElementById(BAR_ID);
        if (bar) bar.classList.remove('active');
        const curtain = document.getElementById(CURTAIN_ID);
        if (curtain) curtain.classList.remove('active-back', 'active-forward', 'active-open');
        if (document.body) {
            document.body.classList.remove('moon-fx-exit-back', 'moon-fx-exit-forward', 'moon-fx-exit-open');
            document.body.classList.remove('moon-fx-enter');
            void document.body.offsetWidth;
            document.body.classList.add('moon-fx-enter');
        }
        document.querySelectorAll('.is-fx-opening, .is-opening').forEach(el => {
            el.classList.remove('is-fx-opening', 'is-opening');
            el.querySelectorAll('.chat-opening-spinner').forEach(s => s.remove());
        });
    }

    function navigate(url, direction, el, event) {
        if (!url || isNavigating) return;
        isNavigating = true;
        ensureChrome();

        const mode = direction || 'forward';
        if (el) {
            triggerTap(el, event, { sparks: true });
            el.classList.add('is-fx-opening', 'is-opening');
            if (mode === 'back') animateIcon(el, 'moon-back-kick');
            else if (mode !== 'open') animateIcon(el, 'moon-icon-pop');
            if (el.classList.contains('pipe-card') && !el.querySelector('.chat-opening-spinner')) {
                const spin = document.createElement('i');
                spin.className = 'fa-solid fa-circle-notch fa-spin chat-opening-spinner';
                el.appendChild(spin);
            }
        }

        const bar = document.getElementById(BAR_ID);
        if (bar) bar.classList.add('active');

        const curtain = document.getElementById(CURTAIN_ID);
        if (curtain) {
            curtain.classList.add(mode === 'back' ? 'active-back' : (mode === 'open' ? 'active-open' : 'active-forward'));
        }

        if (document.body) {
            document.body.classList.remove('moon-fx-enter');
            const exitCls = mode === 'back'
                ? 'moon-fx-exit-back'
                : (mode === 'open' ? 'moon-fx-exit-open' : 'moon-fx-exit-forward');
            document.body.classList.add(exitCls);
        }

        const delayMs = mode === 'back' ? 200 : 190;
        navTimer = window.setTimeout(() => {
            window.location.href = url;
        }, delayMs);
    }

    function openPanel(el, displayValue) {
        if (!el) return;
        ensureChrome();
        el.style.display = displayValue || 'block';
        el.classList.remove('moon-modal-close', 'moon-panel-open');
        void el.offsetWidth;
        el.classList.add('moon-panel-open');
    }

    function openModal(el, displayValue) {
        if (!el) return;
        ensureChrome();
        el.style.display = displayValue || 'flex';
        el.classList.remove('moon-modal-close', 'moon-modal-open');
        void el.offsetWidth;
        el.classList.add('moon-modal-open');
    }

    function closeModal(el, afterClose) {
        if (!el) {
            if (afterClose) afterClose();
            return;
        }
        ensureChrome();
        el.classList.remove('moon-modal-open', 'moon-panel-open');
        el.classList.add('moon-modal-close');
        window.setTimeout(() => {
            el.style.display = 'none';
            el.classList.remove('moon-modal-close');
            if (afterClose) afterClose();
        }, 185);
    }

    function attachDelegatedTaps(selector) {
        ensureChrome();
        const targetSelector = selector || [
            'button',
            '.moon-orb-btn',
            '.header-icon-btn',
            '.icon-btn',
            '.tab-btn',
            '.tab',
            '.close-btn',
            '.pipe-card',
            '.mate-item',
            '.menu-item',
            '.context-menu-item',
            '.pinned-store-item',
            '.share-card',
            '.story-share-card',
            '.stored-message',
            '.member-trigger',
            '.mini-action',
            '.primary-action',
            '.leave-cancel',
            '.drawer-close',
            '.edit-badge',
            '.camera-menu-item',
            '.bg-btn',
            '.vis-option',
            '.send-btn',
            '.dp-capsule',
            '#mediaContent img',
            '.grid-content img'
        ].join(', ');

        document.addEventListener('pointerdown', function (event) {
            const target = event.target.closest(targetSelector);
            if (!target) return;
            triggerTap(target, event);
        }, true);
    }

    window.addEventListener('pageshow', resetNavigationState);
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => {
            ensureChrome();
            if (document.body) document.body.classList.add('moon-fx-enter');
        });
    } else {
        ensureChrome();
        if (document.body) document.body.classList.add('moon-fx-enter');
    }

    window.MoonChatFX = {
        ensureChrome,
        triggerTap,
        animateIcon,
        navigate,
        openPanel,
        openModal,
        closeModal,
        attachDelegatedTaps,
        resetNavigationState,
    };
})(window, document);
