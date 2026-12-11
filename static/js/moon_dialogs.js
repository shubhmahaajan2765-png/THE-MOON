(function () {
    if (window.__moonDialogsInstalled) return;
    window.__moonDialogsInstalled = true;

    const STYLE_ID = 'moon-dialogs-style';
    const OVERLAY_ID = 'moon-dialog-overlay';
    const HINGLISH_FALLBACKS = {
        'Post nahi mili!': 'Post not found.',
        'User profile nahi mili!': 'User profile not found.',
        'User nahi mila!': 'User not found.',
        'Answer empty nahi hona chahiye.': 'Answer cannot be empty.',
        'Sirf question author hi grade kar sakta hai.': 'Only the question author can grade this answer.',
        'Captcha galat hai bhai!': 'Incorrect captcha. Please try again.',
        'Pura reset karein?': 'Reset everything on this pad?',
    };

    function normalizeEnglishText(raw) {
        let text = raw == null ? '' : String(raw).trim();
        if (!text) return 'Notice';
        text = text.replace(/^\?\s+/, '');
        if (HINGLISH_FALLBACKS[text]) {
            return HINGLISH_FALLBACKS[text];
        }
        return text;
    }

    function detectKind(text, requestedKind) {
        if (requestedKind) return requestedKind;
        const lower = text.toLowerCase();
        if (/(success|updated|saved|copied|applied|posted|sent|unlocked|unblocked|blocked successfully|reported successfully|synchronized|transmitted|order placed|granted)/i.test(lower)) {
            return 'success';
        }
        if (/(error|failed|fail|invalid|denied|blocked|incorrect|wrong|missing|cannot|could not|unable|not found|empty|issue|timeout)/i.test(lower)) {
            return 'error';
        }
        return 'info';
    }

    function getBadgeSvg(kind) {
        if (kind === 'success') {
            return '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#00f59b" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>';
        }
        if (kind === 'error') {
            return '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#ff5c77" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"></circle><line x1="12" y1="8" x2="12" y2="12.5"></line><circle cx="12" cy="16" r="0.8" fill="#ff5c77"></circle></svg>';
        }
        if (kind === 'confirm' || kind === 'prompt') {
            return '<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="#ff66b2" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 9a2.8 2.8 0 0 1 5.2 1.3c0 1.8-2.7 2.2-2.7 3.7"></path><circle cx="12" cy="17.5" r="0.9" fill="#ff66b2"></circle></svg>';
        }
        return '<svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="#5FBDFF" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3a7 7 0 0 0 9.79 9.79z"></path></svg>';
    }

    function getDefaultTitle(kind) {
        if (kind === 'success') return 'Done';
        if (kind === 'error') return 'Attention';
        if (kind === 'confirm') return 'Confirm Action';
        if (kind === 'prompt') return 'Enter Details';
        return 'MoonWay';
    }

    function ensureStyles() {
        if (document.getElementById(STYLE_ID)) return;
        const style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = [
            '@keyframes moonDlgFadeIn{from{opacity:0}to{opacity:1}}',
            '@keyframes moonDlgFadeOut{from{opacity:1}to{opacity:0}}',
            '@keyframes moonDlgPopIn{0%{opacity:0;transform:scale(.86) translateY(16px)}65%{opacity:1;transform:scale(1.02) translateY(-2px)}100%{opacity:1;transform:scale(1) translateY(0)}}',
            '@keyframes moonDlgPopOut{from{opacity:1;transform:scale(1)}to{opacity:0;transform:scale(.9) translateY(10px)}}',
            '@keyframes moonDlgSpin{from{transform:rotate(0deg)}to{transform:rotate(360deg)}}',
            '@keyframes moonDlgSweep{0%{transform:translateX(-120%)}100%{transform:translateX(220%)}}',
            '.moon-dlg-backdrop{position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;padding:20px;background:rgba(4,7,18,.74);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);animation:moonDlgFadeIn .2s ease forwards;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}',
            '.moon-dlg-backdrop.closing{animation:moonDlgFadeOut .16s ease forwards}',
            '.moon-dlg-card{position:relative;overflow:hidden;width:100%;max-width:356px;border-radius:22px;padding:22px 20px 18px;background:linear-gradient(160deg,rgba(18,22,44,.98),rgba(8,10,24,.98));border:1px solid rgba(95,189,255,.38);box-shadow:0 18px 48px rgba(0,0,0,.65),0 0 28px rgba(95,189,255,.18);color:#f8fafc;text-align:center;animation:moonDlgPopIn .28s cubic-bezier(.2,1.15,.35,1) forwards}',
            '.moon-dlg-backdrop.closing .moon-dlg-card{animation:moonDlgPopOut .16s ease forwards}',
            '.moon-dlg-card::before{content:"";position:absolute;top:0;left:0;width:45%;height:2px;background:linear-gradient(90deg,transparent,#5FBDFF,#ff2e93,transparent);animation:moonDlgSweep 2.4s ease-in-out infinite}',
            '.moon-dlg-card.kind-success{border-color:rgba(0,245,155,.45);box-shadow:0 18px 48px rgba(0,0,0,.65),0 0 26px rgba(0,245,155,.16)}',
            '.moon-dlg-card.kind-error{border-color:rgba(255,71,87,.5);box-shadow:0 18px 48px rgba(0,0,0,.65),0 0 26px rgba(255,71,87,.18)}',
            '.moon-dlg-card.kind-confirm,.moon-dlg-card.kind-prompt{border-color:rgba(255,46,147,.46);box-shadow:0 18px 48px rgba(0,0,0,.65),0 0 26px rgba(255,46,147,.16)}',
            '.moon-dlg-crest{position:relative;width:52px;height:52px;margin:0 auto 12px;border-radius:50%;background:rgba(255,255,255,.04);display:flex;align-items:center;justify-content:center}',
            '.moon-dlg-ring{position:absolute;inset:0;border-radius:50%;border:2px solid rgba(255,255,255,.12);border-top-color:#5FBDFF;border-right-color:#ff2e93;animation:moonDlgSpin 2.6s linear infinite}',
            '.moon-dlg-card.kind-success .moon-dlg-ring{border-top-color:#00f59b;border-right-color:#38bdf8}',
            '.moon-dlg-card.kind-error .moon-dlg-ring{border-top-color:#ff4757;border-right-color:#f59e0b}',
            '.moon-dlg-title{font-size:16px;font-weight:800;letter-spacing:.4px;margin-bottom:8px;color:#fff}',
            '.moon-dlg-msg{font-size:13.8px;line-height:1.48;color:#cbd5e1;white-space:pre-line;word-break:break-word;margin-bottom:16px;max-height:46vh;overflow-y:auto}',
            '.moon-dlg-input{width:100%;padding:11px 14px;border-radius:13px;border:1px solid rgba(95,189,255,.38);background:rgba(255,255,255,.06);color:#fff;font-size:14px;outline:none;margin-bottom:16px}',
            '.moon-dlg-input:focus{border-color:#5FBDFF}',
            '.moon-dlg-actions{display:flex;gap:10px;justify-content:center}',
            '.moon-dlg-btn{flex:1;border:none;border-radius:13px;padding:11px 16px;font-size:13.5px;font-weight:700;cursor:pointer;touch-action:manipulation;transition:transform .12s ease,opacity .15s ease}',
            '.moon-dlg-btn:active{transform:scale(.96)}',
            '.moon-dlg-btn.primary{background:linear-gradient(135deg,#5FBDFF,#a855f7);color:#040814}',
            '.moon-dlg-card.kind-success .moon-dlg-btn.primary{background:linear-gradient(135deg,#00f59b,#38bdf8);color:#031510}',
            '.moon-dlg-card.kind-error .moon-dlg-btn.primary{background:linear-gradient(135deg,#ff4757,#ff6b81);color:#fff}',
            '.moon-dlg-card.kind-confirm .moon-dlg-btn.primary,.moon-dlg-card.kind-prompt .moon-dlg-btn.primary{background:linear-gradient(135deg,#ff2e93,#a855f7);color:#fff}',
            '.moon-dlg-btn.secondary{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.16);color:#e2e8f0}',
            '@keyframes moonLiveSlideIn{0%{opacity:0;transform:translate(-50%,-24px) scale(.94)}100%{opacity:1;transform:translate(-50%,0) scale(1)}}',
            '@keyframes moonLiveSlideOut{0%{opacity:1;transform:translate(-50%,0) scale(1)}100%{opacity:0;transform:translate(-50%,-20px) scale(.95)}}',
            '.moon-live-banner{position:fixed;top:max(12px,env(safe-area-inset-top));left:50%;transform:translate(-50%,0);z-index:2147483645;width:min(calc(100vw - 24px),410px);padding:12px 14px;border-radius:18px;background:linear-gradient(150deg,rgba(14,22,42,.97),rgba(6,9,20,.98));border:1px solid rgba(95,189,255,.55);box-shadow:0 16px 40px rgba(0,0,0,.78),0 0 24px rgba(95,189,255,.28);color:#fff;display:flex;align-items:center;gap:12px;cursor:pointer;backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;animation:moonLiveSlideIn .28s cubic-bezier(.22,1.2,.36,1) forwards}',
            '.moon-live-banner.closing{animation:moonLiveSlideOut .2s ease forwards}',
            '.moon-live-banner.kind-message{border-color:rgba(255,20,147,.62);box-shadow:0 16px 40px rgba(0,0,0,.78),0 0 24px rgba(255,20,147,.26)}',
            '.moon-live-badge{width:38px;height:38px;flex-shrink:0;border-radius:50%;display:flex;align-items:center;justify-content:center;background:radial-gradient(circle,rgba(95,189,255,.26),rgba(255,20,147,.18));border:1px solid rgba(95,189,255,.5);color:#5FBDFF;font-weight:800;font-size:15px}',
            '.moon-live-copy{flex:1;min-width:0;text-align:left}',
            '.moon-live-title{font-size:13px;font-weight:800;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
            '.moon-live-body{font-size:12px;color:#cbd5e1;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
            '.moon-live-close{width:26px;height:26px;flex-shrink:0;border:0;border-radius:50%;background:rgba(255,255,255,.08);color:#cbd5e1;font-size:14px;cursor:pointer}'
        ].join('');
        (document.head || document.documentElement).appendChild(style);
    }

    const queue = [];
    let showing = false;

    function flushQueue() {
        if (showing || !queue.length) return;
        const hostRoot = document.body || document.documentElement;
        if (!hostRoot) {
            window.addEventListener('DOMContentLoaded', flushQueue, { once: true });
            return;
        }
        showing = true;
        ensureStyles();

        const item = queue.shift();
        const text = normalizeEnglishText(item.message);
        const kind = detectKind(text, item.kind);
        const old = document.getElementById(OVERLAY_ID);
        if (old) old.remove();

        const overlay = document.createElement('div');
        overlay.id = OVERLAY_ID;
        overlay.className = 'moon-dlg-backdrop';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');

        const card = document.createElement('div');
        card.className = 'moon-dlg-card kind-' + kind;

        const crest = document.createElement('div');
        crest.className = 'moon-dlg-crest';
        const ring = document.createElement('span');
        ring.className = 'moon-dlg-ring';
        const badge = document.createElement('span');
        badge.innerHTML = getBadgeSvg(kind);
        crest.append(ring, badge);

        const titleEl = document.createElement('div');
        titleEl.className = 'moon-dlg-title';
        titleEl.textContent = item.title || getDefaultTitle(kind);

        const msgEl = document.createElement('div');
        msgEl.className = 'moon-dlg-msg';
        msgEl.textContent = text;

        card.append(crest, titleEl, msgEl);

        let inputEl = null;
        if (item.mode === 'prompt') {
            inputEl = document.createElement('input');
            inputEl.type = 'text';
            inputEl.className = 'moon-dlg-input';
            inputEl.value = item.defaultValue == null ? '' : String(item.defaultValue);
            inputEl.placeholder = item.placeholder || 'Type here...';
            card.appendChild(inputEl);
        }

        const actions = document.createElement('div');
        actions.className = 'moon-dlg-actions';

        function closeWith(value) {
            overlay.classList.add('closing');
            window.removeEventListener('keydown', onKeyDown, true);
            setTimeout(() => {
                overlay.remove();
                showing = false;
                try {
                    item.resolve(value);
                } finally {
                    flushQueue();
                }
            }, 150);
        }

        if (item.mode === 'confirm' || item.mode === 'prompt') {
            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'moon-dlg-btn secondary';
            cancelBtn.textContent = item.cancelText || 'Cancel';
            cancelBtn.onclick = () => closeWith(item.mode === 'prompt' ? null : false);
            actions.appendChild(cancelBtn);
        }

        const okBtn = document.createElement('button');
        okBtn.type = 'button';
        okBtn.className = 'moon-dlg-btn primary';
        okBtn.textContent = item.okText || (item.mode === 'confirm' ? 'Confirm' : item.mode === 'prompt' ? 'Submit' : 'OK');
        okBtn.onclick = () => {
            if (item.mode === 'prompt') {
                closeWith(inputEl ? inputEl.value : '');
            } else if (item.mode === 'confirm') {
                closeWith(true);
            } else {
                closeWith(undefined);
            }
        };
        actions.appendChild(okBtn);
        card.appendChild(actions);
        overlay.appendChild(card);
        hostRoot.appendChild(overlay);

        function onKeyDown(ev) {
            if (ev.key === 'Escape') {
                ev.preventDefault();
                closeWith(item.mode === 'prompt' ? null : item.mode === 'confirm' ? false : undefined);
            } else if (ev.key === 'Enter' && (item.mode !== 'prompt' || document.activeElement === inputEl)) {
                ev.preventDefault();
                okBtn.click();
            }
        }
        window.addEventListener('keydown', onKeyDown, true);

        setTimeout(() => {
            if (inputEl) {
                inputEl.focus();
                inputEl.select();
            } else {
                okBtn.focus();
            }
        }, 30);
    }

    function enqueueDialog(config) {
        return new Promise((resolve) => {
            queue.push(Object.assign({}, config, { resolve }));
            flushQueue();
        });
    }

    window.moonAlert = function (message, options) {
        const opts = options || {};
        return enqueueDialog({
            mode: 'alert',
            message: message,
            title: opts.title,
            kind: opts.kind,
            okText: opts.okText || 'OK',
        });
    };

    window.moonConfirm = function (message, options) {
        const opts = options || {};
        return enqueueDialog({
            mode: 'confirm',
            message: message,
            title: opts.title,
            kind: 'confirm',
            okText: opts.okText || 'Confirm',
            cancelText: opts.cancelText || 'Cancel',
        });
    };

    window.moonPrompt = function (message, defaultValue, options) {
        const opts = options || {};
        return enqueueDialog({
            mode: 'prompt',
            message: message,
            defaultValue: defaultValue,
            placeholder: opts.placeholder || 'Type here...',
            title: opts.title,
            kind: 'prompt',
            okText: opts.okText || 'Submit',
            cancelText: opts.cancelText || 'Cancel',
        });
    };

    window.alert = function (message) {
        window.moonAlert(message);
    };

    let activeLiveUser = null;
    let livePollTimer = null;
    let liveBannerTimer = null;

    function normalizePath(rawUrl) {
        try {
            return new URL(rawUrl, window.location.origin).pathname.replace(/\/+$/, '');
        } catch (e) {
            return String(rawUrl || '').split('?')[0].replace(/\/+$/, '');
        }
    }

    function showLiveDisplayBanner(item) {
        if (!item || !document.body) return;
        const targetUrl = item.target_url || '/tm_notify/';
        if (normalizePath(targetUrl) === normalizePath(window.location.pathname)) {
            return;
        }
        ensureStyles();
        const prev = document.getElementById('moon-live-banner');
        if (prev) prev.remove();
        if (liveBannerTimer) window.clearTimeout(liveBannerTimer);

        const banner = document.createElement('div');
        banner.id = 'moon-live-banner';
        banner.className = 'moon-live-banner ' + (item.kind === 'message' ? 'kind-message' : 'kind-social');

        const badge = document.createElement('div');
        badge.className = 'moon-live-badge';
        badge.textContent = item.kind === 'message' ? '💬' : '☾';

        const copy = document.createElement('div');
        copy.className = 'moon-live-copy';
        const titleEl = document.createElement('div');
        titleEl.className = 'moon-live-title';
        titleEl.textContent = item.title || 'The Moon';
        const bodyEl = document.createElement('div');
        bodyEl.className = 'moon-live-body';
        bodyEl.textContent = item.body || 'New notification';
        copy.append(titleEl, bodyEl);

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'moon-live-close';
        closeBtn.setAttribute('aria-label', 'Dismiss notification');
        closeBtn.textContent = '×';
        closeBtn.onclick = function (ev) {
            ev.stopPropagation();
            banner.classList.add('closing');
            window.setTimeout(() => banner.remove(), 190);
        };

        banner.onclick = function () {
            window.location.href = targetUrl;
        };

        banner.append(badge, copy, closeBtn);
        document.body.appendChild(banner);
        liveBannerTimer = window.setTimeout(() => {
            if (document.body.contains(banner)) {
                banner.classList.add('closing');
                window.setTimeout(() => banner.remove(), 190);
            }
        }, 5500);
    }

    function pollLiveBannerFeed() {
        if (!activeLiveUser || document.hidden) return;
        fetch('/notifications/live_feed/', { credentials: 'same-origin', cache: 'no-store' })
            .then(res => (res.ok ? res.json() : null))
            .then(data => {
                if (!data || data.status !== 'success' || !Array.isArray(data.items)) return;
                const uid = data.user_id || activeLiveUser;
                const storageKey = 'moon_banner_seen_' + uid;
                const seededKey = 'moon_banner_seeded_' + uid;
                let seenList = [];
                try { seenList = JSON.parse(localStorage.getItem(storageKey) || '[]'); } catch (e) {}
                const seenSet = new Set(seenList);
                const seeded = localStorage.getItem(seededKey) === '1';

                let latestToShow = null;
                for (let i = 0; i < data.items.length; i += 1) {
                    const item = data.items[i];
                    if (!item || !item.id || seenSet.has(item.id)) continue;
                    seenList.push(item.id);
                    seenSet.add(item.id);
                    if (!latestToShow && (seeded || Number(item.age_seconds || 9999) <= 45)) {
                        latestToShow = item;
                    }
                }
                try {
                    localStorage.setItem(seededKey, '1');
                    localStorage.setItem(storageKey, JSON.stringify(seenList.slice(-150)));
                } catch (e) {}

                if (latestToShow) {
                    showLiveDisplayBanner(latestToShow);
                    if (window.MoonNotifications && typeof window.MoonNotifications.postMessage === 'function') {
                        try { window.MoonNotifications.postMessage(JSON.stringify({ action: 'poll' })); } catch (e) {}
                    }
                }
            })
            .catch(() => {});
    }

    function startLiveBannerPolling(userId) {
        activeLiveUser = userId;
        if (livePollTimer) return;
        pollLiveBannerFeed();
        livePollTimer = window.setInterval(pollLiveBannerFeed, 8000);
        window.addEventListener('focus', pollLiveBannerFeed);
    }

    function syncAndroidNotifications() {
        fetch('/notifications/sync_token/', { credentials: 'same-origin' })
            .then(function (res) {
                return res.ok ? res.json() : null;
            })
            .then(function (data) {
                if (!data) return;
                if (data.authenticated && data.token && data.user_id) {
                    startLiveBannerPolling(data.user_id);
                    if (window.MoonNotifications && typeof window.MoonNotifications.postMessage === 'function') {
                        window.MoonNotifications.postMessage(JSON.stringify({
                            action: 'sync',
                            user_id: data.user_id,
                            token: data.token,
                        }));
                    }
                } else if (data.authenticated === false) {
                    activeLiveUser = null;
                    if (livePollTimer) {
                        window.clearInterval(livePollTimer);
                        livePollTimer = null;
                    }
                    if (window.MoonNotifications && typeof window.MoonNotifications.postMessage === 'function') {
                        window.MoonNotifications.postMessage(JSON.stringify({ action: 'clear' }));
                    }
                }
            })
            .catch(function () {});
    }

    function ensureViewportAndLayoutGuard() {
        var head = document.head || document.getElementsByTagName('head')[0];
        if (head) {
            var desiredContent = 'width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover';
            var vp = head.querySelector('meta[name="viewport"]');
            if (!vp) {
                vp = document.createElement('meta');
                vp.name = 'viewport';
                vp.content = desiredContent;
                head.appendChild(vp);
            } else {
                var currentContent = vp.getAttribute('content') || '';
                if (currentContent.indexOf('maximum-scale=1') === -1 || currentContent.indexOf('1.0 viewport-fit') !== -1) {
                    vp.setAttribute('content', desiredContent);
                }
            }
        }
        if (!document.getElementById('moon-responsive-guard-style')) {
            var style = document.createElement('style');
            style.id = 'moon-responsive-guard-style';
            style.textContent =
                'html,body{max-width:100%;overflow-x:hidden;overflow-x:clip;-webkit-text-size-adjust:100%;text-size-adjust:100%;}' +
                '@media (max-width:520px){' +
                '.action-panel,.modal-box,.modal-content,.login-box,.setup-card,.error-card,.leave-card,.share-panel{max-width:calc(100vw - 24px) !important;box-sizing:border-box !important;}' +
                '.mic-menu-container{max-width:calc(100vw - 16px) !important;max-height:calc(100vw - 16px) !important;}' +
                '}';
            (document.head || document.documentElement).appendChild(style);
        }
    }

    ensureViewportAndLayoutGuard();

    if (document.readyState === 'loading') {
        window.addEventListener('DOMContentLoaded', function () {
            ensureViewportAndLayoutGuard();
            syncAndroidNotifications();
        }, { once: true });
    } else {
        syncAndroidNotifications();
    }
})();
