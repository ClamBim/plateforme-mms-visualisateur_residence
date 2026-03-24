/* ============================================================
   chatbot.js — Widget assistant natif Plateforme MMS
   • Bouton flottant → panneau de chat
   • Route Flask /chat pour les réponses IA
   • Persistance de la conversation via localStorage
   ============================================================ */
(function () {
    'use strict';

    // ── Configuration ─────────────────────────────────────────
    const API_URL   = 'http://localhost:5000/chat';
    const STORAGE_KEY = 'mms_chat_history';
    const MAX_HISTORY = 40; // nb de messages conservés

    // Chips de démarrage rapide
    const QUICK_CHIPS = [
        { label: '📁 Charger des données',   text: 'Comment charger mes données ?' },
        { label: '🗺️ Minimap & étages',      text: 'Comment filtrer par étage sur la carte ?' },
        { label: '📐 Mesures',               text: 'Comment effectuer des mesures ?' },
        { label: '🌍 Globe 3D',              text: 'Comment utiliser le globe 3D Cesium ?' },
        { label: '🫧 Floutage IA',           text: 'Comment flouter les personnes ?' },
        { label: '⌨️ Raccourcis clavier',    text: 'Quels sont les raccourcis clavier ?' },
    ];

    // ── État ──────────────────────────────────────────────────
    let isOpen      = false;
    let isTyping    = false;
    let unreadCount = 0;
    const messages  = loadHistory();  // [{role, text, ts}]

    // ── Injection CSS ─────────────────────────────────────────
    function injectCSS() {
        if (document.querySelector('link[href="chatbot.css"]')) return;
        const link = document.createElement('link');
        link.rel  = 'stylesheet';
        link.href = 'chatbot.css';
        document.head.appendChild(link);
    }

    // ── Création du DOM ───────────────────────────────────────
    function buildWidget() {
        // --- Bouton flottant ---
        const toggle = document.createElement('button');
        toggle.id        = 'cb-toggle';
        toggle.title     = 'Assistant MMS';
        toggle.innerHTML = `
          <span class="cb-icon-chat">💬</span>
          <span class="cb-icon-close">✕</span>
          <span id="cb-badge"></span>`;
        document.body.appendChild(toggle);

        // --- Panneau ---
        const panel = document.createElement('div');
        panel.id = 'cb-panel';
        panel.innerHTML = `
          <!-- En-tête -->
          <div id="cb-header">
            <div class="cb-avatar">🤖</div>
            <div class="cb-header-info">
              <div class="cb-header-name">Assistant MMS</div>
              <div class="cb-header-status">
                <span class="cb-status-dot"></span>
                En ligne · Plateforme CLAM BIM
              </div>
            </div>
            <div class="cb-header-actions">
              <button class="cb-hbtn" id="cb-btn-clear" title="Effacer la conversation">🗑</button>
              <button class="cb-hbtn" id="cb-btn-minimize" title="Réduire">−</button>
            </div>
          </div>

          <!-- Chips d'actions rapides -->
          <div id="cb-quick"></div>

          <!-- Messages -->
          <div id="cb-messages">
            <div id="cb-typing">
              <div class="cb-msg-avatar">🤖</div>
              <div class="cb-typing-bubble">
                <div class="cb-dot"></div>
                <div class="cb-dot"></div>
                <div class="cb-dot"></div>
              </div>
            </div>
          </div>

          <!-- Saisie -->
          <div id="cb-footer">
            <form id="cb-form" autocomplete="off">
              <textarea
                id="cb-input"
                placeholder="Posez votre question…"
                rows="1"
                autocomplete="off"
                spellcheck="true"
              ></textarea>
              <button type="submit" id="cb-send" title="Envoyer">➤</button>
            </form>
            <div id="cb-credit">Propulsé par CLAM BIM · Plateforme MMS</div>
          </div>`;
        document.body.appendChild(panel);
    }

    // ── Chips ─────────────────────────────────────────────────
    function renderChips() {
        const zone = document.getElementById('cb-quick');
        if (!zone) return;
        zone.innerHTML = '';
        QUICK_CHIPS.forEach(chip => {
            const btn = document.createElement('button');
            btn.className   = 'cb-chip';
            btn.textContent = chip.label;
            btn.addEventListener('click', () => {
                sendMessage(chip.text);
                // Masquer les chips après utilisation
                zone.style.display = 'none';
            });
            zone.appendChild(btn);
        });
    }

    // ── Persistance ───────────────────────────────────────────
    function loadHistory() {
        try {
            const raw = localStorage.getItem(STORAGE_KEY);
            return raw ? JSON.parse(raw) : [];
        } catch { return []; }
    }

    function saveHistory() {
        try {
            const trimmed = messages.slice(-MAX_HISTORY);
            localStorage.setItem(STORAGE_KEY, JSON.stringify(trimmed));
        } catch { /* quota dépassé → ignorer */ }
    }

    // ── Rendu des messages ────────────────────────────────────
    function renderHistory() {
        // Vider les anciens (hors indicateur de frappe)
        const container = document.getElementById('cb-messages');
        if (!container) return;
        // Supprimer tout sauf le cb-typing
        [...container.children].forEach(el => {
            if (el.id !== 'cb-typing') el.remove();
        });
        messages.forEach(m => appendBubble(m.role, m.text, m.ts, false));
        scrollBottom();
    }

    function appendBubble(role, text, ts, animate = true) {
        const container = document.getElementById('cb-messages');
        if (!container) return;

        const typing = document.getElementById('cb-typing');

        const wrap = document.createElement('div');
        wrap.className = `cb-msg ${role}`;
        if (!animate) wrap.style.animation = 'none';

        const timeStr = ts
            ? new Date(ts).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
            : '';

        if (role === 'bot') {
            wrap.innerHTML = `
              <div class="cb-msg-avatar">🤖</div>
              <div>
                <div class="cb-bubble">${mdToHtml(text)}</div>
                <div class="cb-time">${timeStr}</div>
              </div>`;
        } else {
            wrap.innerHTML = `
              <div>
                <div class="cb-bubble">${escapeHtml(text)}</div>
                <div class="cb-time">${timeStr}</div>
              </div>`;
        }

        // Insérer avant l'indicateur de frappe
        container.insertBefore(wrap, typing);
        if (animate) scrollBottom();
    }

    function scrollBottom() {
        const container = document.getElementById('cb-messages');
        if (container) {
            requestAnimationFrame(() => {
                container.scrollTop = container.scrollHeight;
            });
        }
    }

    // ── Mini markdown → HTML ──────────────────────────────────
    function mdToHtml(text) {
        return escapeHtml(text)
            .replace(/\*\*(.+?)\*\*/g,   '<strong>$1</strong>')
            .replace(/\*(.+?)\*/g,        '<em>$1</em>')
            .replace(/`(.+?)`/g,          '<code>$1</code>')
            .replace(/^[-•]\s(.+)$/gm,    '<li>$1</li>')
            .replace(/(<li>[\s\S]*?<\/li>)/g, '<ul>$1</ul>')
            .replace(/\n/g,               '<br>');
    }

    function escapeHtml(s) {
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    // ── Envoi de message ──────────────────────────────────────
    async function sendMessage(text) {
        text = text.trim();
        if (!text || isTyping) return;

        const now = Date.now();

        // Ajouter message utilisateur
        messages.push({ role: 'user', text, ts: now });
        appendBubble('user', text, now);
        saveHistory();
        clearInput();
        updateSendBtn();
        showTyping(true);

        // Masquer les chips après le 1er message
        const chips = document.getElementById('cb-quick');
        if (chips) chips.style.display = 'none';

        try {
            const resp = await fetch(API_URL, {
                method : 'POST',
                headers: { 'Content-Type': 'application/json' },
                body   : JSON.stringify({
                    message : text,
                    history : messages.slice(-8).map(m => ({
                        role   : m.role === 'user' ? 'user' : 'assistant',
                        content: m.text
                    }))
                })
            });

            showTyping(false);

            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const data = await resp.json();
            const reply = data.reply || 'Désolé, je n\'ai pas pu traiter votre demande.';

            const replyTs = Date.now();
            messages.push({ role: 'bot', text: reply, ts: replyTs });
            appendBubble('bot', reply, replyTs);
            saveHistory();

            // Badge si panneau fermé
            if (!isOpen) {
                unreadCount++;
                updateBadge();
            }

        } catch (err) {
            showTyping(false);
            console.error('[Chatbot]', err);
            const errTs  = Date.now();
            const errMsg = '⚠️ Impossible de joindre le serveur. Vérifiez que le serveur MMS est démarré sur le port 5000.';
            messages.push({ role: 'bot', text: errMsg, ts: errTs });
            appendBubble('bot', errMsg, errTs);
            saveHistory();
        }
    }

    // ── Indicateur de frappe ──────────────────────────────────
    function showTyping(show) {
        isTyping = show;
        const el = document.getElementById('cb-typing');
        if (el) el.classList.toggle('visible', show);
        if (show) scrollBottom();
    }

    // ── Input dynamique ───────────────────────────────────────
    function clearInput() {
        const input = document.getElementById('cb-input');
        if (input) { input.value = ''; autoResize(input); }
    }

    function autoResize(el) {
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 80) + 'px';
    }

    function updateSendBtn() {
        const input = document.getElementById('cb-input');
        const send  = document.getElementById('cb-send');
        if (!input || !send) return;
        const hasText = input.value.trim().length > 0;
        send.classList.toggle('ready', hasText);
    }

    // ── Badge ─────────────────────────────────────────────────
    function updateBadge() {
        const badge = document.getElementById('cb-badge');
        if (!badge) return;
        if (unreadCount > 0) {
            badge.textContent = unreadCount > 9 ? '9+' : String(unreadCount);
            badge.classList.add('visible');
        } else {
            badge.classList.remove('visible');
        }
    }

    // ── Ouverture / fermeture ─────────────────────────────────
    function openPanel() {
        isOpen = true;
        const panel  = document.getElementById('cb-panel');
        const toggle = document.getElementById('cb-toggle');
        if (panel)  panel.classList.add('is-open');
        if (toggle) toggle.classList.add('is-open');

        unreadCount = 0;
        updateBadge();

        // Premier message de bienvenue
        if (messages.length === 0) {
            const welcomeTs = Date.now();
            const welcome = '👋 Bonjour ! Je suis votre **assistant MMS**.\n\nJe peux vous aider à :\n- Naviguer dans la plateforme\n- Comprendre les fonctionnalités\n- Résoudre vos questions\n\nQue puis-je faire pour vous ?';
            messages.push({ role: 'bot', text: welcome, ts: welcomeTs });
            appendBubble('bot', welcome, welcomeTs);
            saveHistory();
        } else {
            renderHistory();
        }

        setTimeout(scrollBottom, 50);
        document.getElementById('cb-input')?.focus();
    }

    function closePanel() {
        isOpen = false;
        const panel  = document.getElementById('cb-panel');
        const toggle = document.getElementById('cb-toggle');
        if (panel)  panel.classList.remove('is-open');
        if (toggle) toggle.classList.remove('is-open');
    }

    function clearConversation() {
        messages.length = 0;
        localStorage.removeItem(STORAGE_KEY);
        renderHistory();
        // Réafficher les chips
        const chips = document.getElementById('cb-quick');
        if (chips) chips.style.display = '';
        // Nouveau message de bienvenue
        const welcomeTs = Date.now();
        const welcome = '🔄 Conversation réinitialisée. Comment puis-je vous aider ?';
        messages.push({ role: 'bot', text: welcome, ts: welcomeTs });
        appendBubble('bot', welcome, welcomeTs);
        saveHistory();
    }

    // ── Événements ────────────────────────────────────────────
    function bindEvents() {
        // Toggle ouverture
        document.getElementById('cb-toggle')?.addEventListener('click', () => {
            isOpen ? closePanel() : openPanel();
        });

        // Réduire
        document.getElementById('cb-btn-minimize')?.addEventListener('click', closePanel);

        // Effacer
        document.getElementById('cb-btn-clear')?.addEventListener('click', clearConversation);

        // Formulaire
        document.getElementById('cb-form')?.addEventListener('submit', e => {
            e.preventDefault();
            const input = document.getElementById('cb-input');
            if (input) sendMessage(input.value);
        });

        // Input : auto-resize + état bouton
        const input = document.getElementById('cb-input');
        if (input) {
            input.addEventListener('input', () => {
                autoResize(input);
                updateSendBtn();
            });
            // Entrée = envoyer, Maj+Entrée = nouvelle ligne
            input.addEventListener('keydown', e => {
                if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendMessage(input.value);
                }
            });
        }

        // Fermer en cliquant ailleurs (optionnel)
        document.addEventListener('click', e => {
            if (isOpen && !e.target.closest('#cb-panel') && !e.target.closest('#cb-toggle')) {
                // Ne pas fermer automatiquement — meilleure UX
            }
        });
    }

    // ── Message de bienvenue différé ──────────────────────────
    function scheduleBadgeHint() {
        // Afficher le badge au bout de 3 s si l'utilisateur n'a pas ouvert
        setTimeout(() => {
            if (!isOpen && messages.length === 0) {
                unreadCount = 1;
                updateBadge();
            }
        }, 3000);
    }

    // ── Init ──────────────────────────────────────────────────
    function init() {
        injectCSS();
        buildWidget();
        renderChips();
        bindEvents();
        scheduleBadgeHint();
        console.log('💬 Chatbot MMS initialisé');
    }

    // Lancer après le chargement du DOM
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // Exposer pour usage externe (optionnel)
    window.MMSChatbot = { open: openPanel, close: closePanel, send: sendMessage };

})();
