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
            '.moon-dlg-btn.secondary{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.16);color:#e2e8f0}'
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

    function syncAndroidNotifications() {
        if (!window.MoonNotifications || typeof window.MoonNotifications.postMessage !== 'function') {
            return;
        }
        fetch('/notifications/sync_token/', { credentials: 'same-origin' })
            .then(function (res) {
                return res.ok ? res.json() : null;
            })
            .then(function (data) {
                if (!data) return;
                if (data.authenticated && data.token && data.user_id) {
                    window.MoonNotifications.postMessage(JSON.stringify({
                        action: 'sync',
                        user_id: data.user_id,
                        token: data.token,
                    }));
                } else if (data.authenticated === false) {
                    window.MoonNotifications.postMessage(JSON.stringify({ action: 'clear' }));
                }
            })
            .catch(function () {});
    }

    if (document.readyState === 'loading') {
        window.addEventListener('DOMContentLoaded', syncAndroidNotifications, { once: true });
    } else {
        syncAndroidNotifications();
    }
})();
