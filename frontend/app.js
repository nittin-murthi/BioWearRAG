/**
 * Design Chat Agent — Frontend Application
 *
 * Handles chat interaction, design loading, intent-based routing,
 * and the new-design confirmation flow via the FastAPI backend.
 */

const API = '';  // Same origin

// ── DOM refs ───────────────────────────────────────────────────────────

const $messages = document.getElementById('chat-messages');
const $input = document.getElementById('chat-input');
const $sendBtn = document.getElementById('btn-send');
const $welcomeCard = document.getElementById('welcome-card');
const $designInd = document.getElementById('design-indicator');
const $statusBadge = document.getElementById('status-badge');
const $statusDot = $statusBadge.querySelector('.status-dot');

// Sidebar
const $sidebar = document.getElementById('sidebar');
const $hamburger = document.getElementById('hamburger');
const $btnLoad = document.getElementById('btn-load');
const $btnShow = document.getElementById('btn-show');
const $btnExport = document.getElementById('btn-export');
const $btnExportChat = document.getElementById('btn-export-chat');
const $btnClear = document.getElementById('btn-clear-chat');
const $btnWelcome = document.getElementById('btn-welcome-load');

// Design panel
const $designPanel = document.getElementById('design-panel');
const $designContent = document.getElementById('design-panel-content');
const $btnCloseDsgn = document.getElementById('btn-close-design');

// Load modal
const $loadModal = document.getElementById('load-modal');
const $loadInput = document.getElementById('load-path-input');
const $loadFileInput = document.getElementById('load-file-input');
const $btnLoadFilepicker = document.getElementById('btn-load-filepicker');
const $btnLoadCancel = document.getElementById('btn-load-cancel');
const $btnLoadConfirm = document.getElementById('btn-load-confirm');

// Confirm modal
const $confirmModal = document.getElementById('confirm-modal');
const $confirmPromptText = document.getElementById('confirm-prompt-text');
const $btnConfirmCancel = document.getElementById('btn-confirm-cancel');
const $btnConfirmYes = document.getElementById('btn-confirm-yes');

// Code Modal
const $codeModal = document.getElementById('code-modal');
const $btnCloseCode = document.getElementById('btn-close-code');
const $codeFileList = document.getElementById('code-file-list');
const $codeDisplayArea = document.getElementById('code-display-area');
const $btnCodeDone = document.getElementById('btn-code-done');
const $btnCodeDownload = document.getElementById('btn-code-download');

// File Upload
const $fileUploadInput = document.getElementById('file-upload-input');
const $btnAttach = document.getElementById('btn-attach');
const $attachedFiles = document.getElementById('attached-files');
const $btnGenerateCode = document.getElementById('btn-generate-code');

// Agent mode toggle
const $btnModeFull = document.getElementById('btn-mode-full');
const $btnModeMaterials = document.getElementById('btn-mode-materials');
const $btnModeWearables = document.getElementById('btn-mode-wearables');
const $btnModeCode = document.getElementById('btn-mode-code');

// Providers
const $provClassifier = document.getElementById('prov-classifier');
const $provChat = document.getElementById('prov-chat');
const $provDesign = document.getElementById('prov-design');

// ── State ──────────────────────────────────────────────────────────────

let currentDesign = null;
let pendingDesignPrompt = null;
let isSending = false;
let stagedFiles = [];
let generatedCodeFiles = {};
let agentMode = 'full'; // 'full', 'materials', 'wearables', or 'code'

// ── Init ───────────────────────────────────────────────────────────────

async function init() {
    await checkStatus();
    setupListeners();
    $input.focus();
}

async function checkStatus() {
    try {
        const res = await fetch(`${API}/api/status`);
        const data = await res.json();
        $statusDot.className = 'status-dot connected';
        $statusBadge.querySelector('span:last-child').textContent = 'Connected';
        $provClassifier.textContent = data.classifier_provider;
        $provChat.textContent = data.chat_provider;
        $provDesign.textContent = data.design_provider;

        if (data.has_design) {
            await loadDesignState();
        }
    } catch {
        $statusDot.className = 'status-dot error';
        $statusBadge.querySelector('span:last-child').textContent = 'Disconnected';
    }
}

async function loadDesignState() {
    try {
        const res = await fetch(`${API}/api/design`);
        const data = await res.json();
        if (data.design) {
            currentDesign = data.design;
            updateDesignIndicator(data.summary, data.valid);
        }
    } catch { }
}

// ── Event listeners ────────────────────────────────────────────────────

function setupListeners() {
    // Send
    $sendBtn.addEventListener('click', sendMessage);
    $input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendMessage();
        }
    });

    // Auto-resize textarea
    $input.addEventListener('input', () => {
        $input.style.height = 'auto';
        $input.style.height = Math.min($input.scrollHeight, 150) + 'px';
    });

    // Sidebar toggle
    $hamburger.addEventListener('click', () => $sidebar.classList.toggle('open'));

    // Load modal
    $btnLoad.addEventListener('click', openLoadModal);
    $btnWelcome.addEventListener('click', openLoadModal);
    $btnLoadCancel.addEventListener('click', closeLoadModal);
    $btnLoadConfirm.addEventListener('click', confirmLoad);
    $loadInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') confirmLoad();
    });

    // File picker inside load modal
    $btnLoadFilepicker.addEventListener('click', () => $loadFileInput.click());
    $loadFileInput.addEventListener('change', handleDesignFileUpload);

    // Show design
    $btnShow.addEventListener('click', toggleDesignPanel);
    $btnCloseDsgn.addEventListener('click', () => $designPanel.classList.remove('open'));

    // Export & Generate Code
    $btnExport.addEventListener('click', exportDesign);
    $btnGenerateCode.addEventListener('click', () => generateCodeRequest());

    // Export Chat & Clear Chat
    $btnExportChat.addEventListener('click', exportChat);
    $btnClear.addEventListener('click', clearChat);

    // Attach files
    $btnAttach.addEventListener('click', () => $fileUploadInput.click());
    $fileUploadInput.addEventListener('change', handleFileAttach);

    // Code Modal
    $btnCloseCode.addEventListener('click', () => $codeModal.classList.remove('open'));
    $btnCodeDone.addEventListener('click', () => $codeModal.classList.remove('open'));
    $btnCodeDownload.addEventListener('click', downloadAllCodeFiles);

    // Confirm modal
    $btnConfirmCancel.addEventListener('click', () => {
        $confirmModal.classList.remove('open');
        pendingDesignPrompt = null;
    });
    $btnConfirmYes.addEventListener('click', confirmGenerate);

    // Agent mode toggle
    $btnModeFull.addEventListener('click', () => switchAgentMode('full'));
    $btnModeMaterials.addEventListener('click', () => switchAgentMode('materials'));
    $btnModeWearables.addEventListener('click', () => switchAgentMode('wearables'));
    $btnModeCode.addEventListener('click', () => switchAgentMode('code'));
}

// ── Agent Mode ─────────────────────────────────────────────────────────

function switchAgentMode(mode) {
    agentMode = mode;

    // Update toggle buttons
    $btnModeFull.classList.toggle('active', mode === 'full');
    $btnModeMaterials.classList.toggle('active', mode === 'materials');
    $btnModeWearables.classList.toggle('active', mode === 'wearables');
    $btnModeCode.classList.toggle('active', mode === 'code');

    // Update topbar
    const $topbarTitle = document.querySelector('.topbar-title h1');
    if ($topbarTitle) {
        const titles = {
            full: 'Design Chat',
            materials: 'Materials Agent',
            wearables: 'Wearables Agent',
            code: 'Code Agent',
        };
        $topbarTitle.textContent = titles[mode] || 'Design Chat';
    }

    // Update placeholder
    const placeholders = {
        full: 'Ask a question, describe a design, or attach files for code generation...',
        materials: 'Ask about materials, electrodes, substrates, or fabrication...',
        wearables: 'Describe the wearable device to scaffold from your materials design...',
        code: 'Describe a coding task, ask a programming question, or attach files...',
    };
    $input.placeholder = placeholders[mode] || placeholders.full;

    // Update welcome card text
    const $welcomeTitle = document.querySelector('.welcome-card h2');
    const $welcomeDesc = document.querySelector('.welcome-card p');
    if ($welcomeTitle && $welcomeDesc) {
        if (mode === 'materials') {
            $welcomeTitle.textContent = '🧪 Materials Design Agent';
            $welcomeDesc.textContent = 'Load a design to explore its materials, or describe the materials you need.';
        } else if (mode === 'wearables') {
            $welcomeTitle.textContent = '⌚ Wearables Scaffold Agent';
            $welcomeDesc.textContent = 'Load or generate a materials design first, then scaffold the full wearable (sensing, hardware, power).';
        } else if (mode === 'code') {
            $welcomeTitle.textContent = '💻 Code Agent';
            $welcomeDesc.textContent = 'Upload files and describe a coding task, or ask programming questions.';
        } else {
            $welcomeTitle.textContent = '⚡ Wearable Device Design Agent';
            $welcomeDesc.textContent = 'Load an existing design to ask questions about it, or describe what you\'d like to design.';
        }
    }

    // Toggle design-related buttons visibility
    const isCodeMode = mode === 'code';
    $btnGenerateCode.style.display = (mode === 'materials' || isCodeMode) ? 'none' : '';
    // Hide design load/show/export in code mode
    document.querySelectorAll('#btn-load, #btn-show, #btn-export').forEach(btn => {
        btn.style.display = isCodeMode ? 'none' : '';
    });
    // Show/hide the Design sidebar section label
    const designSection = document.querySelector('#btn-load')?.closest('.sidebar-section');
    if (designSection) designSection.style.display = isCodeMode ? 'none' : '';

    // Hide welcome Load a Design button in code mode
    const $welcomeLoad = document.getElementById('btn-welcome-load');
    const $welcomeOr = document.querySelector('.welcome-or');
    if ($welcomeLoad) $welcomeLoad.style.display = isCodeMode ? 'none' : '';
    if ($welcomeOr) $welcomeOr.style.display = isCodeMode ? 'none' : '';
}

// ── Chat ───────────────────────────────────────────────────────────────

async function sendMessage(textOverride = null, forceIntent = null) {
    const text = textOverride || $input.value.trim();
    if ((!text && stagedFiles.length === 0) || isSending) return;

    // Hide welcome
    if ($welcomeCard) $welcomeCard.style.display = 'none';

    // Show user message (only if not forced resend)
    if (!textOverride) {
        let msgHtml = text;
        if (stagedFiles.length > 0) {
            msgHtml += `<br><br><em>Attached ${stagedFiles.length} file(s)</em>`;
        }
        appendMessage('user', msgHtml);
        $input.value = '';
        $input.style.height = 'auto';
    }

    // Show typing indicator
    const typingEl = showTyping();

    isSending = true;
    $sendBtn.disabled = true;

    try {
        // If there are staged files, upload them first, then trigger code generation instead of chat
        if (stagedFiles.length > 0) {
            await uploadStagedFiles();

            // Generate code using the prompt
            const res = await fetch(`${API}/api/code/generate`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    prompt: text,
                    force: true
                }),
            });

            removeTyping(typingEl);

            if (!res.ok) {
                const err = await res.json().catch(() => ({ detail: 'Server error' }));
                appendMessage('assistant', `Failed to generate code: ${err.detail}`, 'error');
                return;
            }

            const data = await res.json();
            generatedCodeFiles = data.files || {};

            if (Object.keys(generatedCodeFiles).length > 0) {
                appendMessage('assistant', `I've generated **${Object.keys(generatedCodeFiles).length}** code files based on your request.`, 'assistant');
                openCodeModal();
            } else {
                appendMessage('assistant', 'No code files were generated.', 'assistant');
            }

            return;
        }

        // Standard chat flow
        const chatEndpoints = {
            full: '/api/chat',
            materials: '/api/materials/chat',
            wearables: '/api/wearables/chat',
            code: '/api/code/chat',
        };
        const chatEndpoint = chatEndpoints[agentMode] || '/api/chat';
        const res = await fetch(`${API}${chatEndpoint}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message: text,
                force_intent: forceIntent
            }),
        });

        removeTyping(typingEl);

        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Server error' }));
            const detail = err.detail;
            const errMsg = typeof detail === 'string' ? detail
                : Array.isArray(detail) ? detail.map(e => e.msg || JSON.stringify(e)).join('; ')
                    : JSON.stringify(detail) || 'Unknown error';
            appendMessage('assistant', `Error: ${errMsg}`, 'error');
            return;
        }

        const data = await res.json();

        const providerInfo = data.classifier_provider && data.response_provider ? 
            { classifier: data.classifier_provider, response: data.response_provider } : null;

        if (data.type === 'new_design_confirm') {
            appendMessage('assistant', data.response, data.intent, data.citations, providerInfo);
            showConfirmBanner(data.design_prompt);
        } else if (data.type === 'mode_switch_confirm') {
            appendMessage('assistant', data.response, data.intent, data.citations, providerInfo);
            showModeSwitchBanner();
        } else {
            appendMessage('assistant', data.response, data.intent, data.citations, providerInfo);
        }

    } catch (e) {
        removeTyping(typingEl);
        appendMessage('assistant', `Connection error: ${e.message}`, 'error');
    } finally {
        isSending = false;
        $sendBtn.disabled = false;
        $input.focus();
    }
}

// ── Message rendering ──────────────────────────────────────────────────

function appendMessage(role, content, intent, citations, providerInfo = null) {
    const msg = document.createElement('div');
    msg.className = `message ${role}`;

    const avatar = document.createElement('div');
    avatar.className = 'message-avatar';
    const agentEmojis = { full: '⚡', materials: '🧪', wearables: '⌚', code: '💻' };
    avatar.textContent = role === 'user' ? '👤' : (agentEmojis[agentMode] || '⚡');

    const body = document.createElement('div');
    body.className = 'message-body';

    const bubble = document.createElement('div');
    bubble.className = 'message-content';
    bubble.innerHTML = formatMarkdown(content);
    body.appendChild(bubble);

    // Intent badge
    if (intent && role === 'assistant') {
        const meta = document.createElement('div');
        meta.className = 'message-meta';
        const badge = document.createElement('span');
        badge.className = `message-intent intent-${intent}`;
        const intentLabels = {
            new_design: 'new design',
            materials_design: 'materials design',
            wearables_scaffold: 'wearables scaffold',
            code_generate: 'code generation',
            out_of_scope: 'out of scope',
        };
        badge.textContent = intentLabels[intent] || intent;
        meta.appendChild(badge);
        body.appendChild(meta);
    }

    // Provider Badge
    if (providerInfo && role === 'assistant') {
        const provDiv = document.createElement('div');
        provDiv.className = 'message-provider-badge';
        provDiv.innerHTML = `<span><small>Intent: </small><strong>${providerInfo.classifier}</strong></span><span class="prov-divider">|</span><span><small>Response: </small><strong>${providerInfo.response}</strong></span>`;
        body.appendChild(provDiv);
    }

    // Citations
    if (citations && citations.length > 0) {
        const citeDiv = document.createElement('div');
        citeDiv.className = 'citations';
        citations.slice(0, 6).forEach(c => {
            const chip = document.createElement('span');
            chip.className = 'citation-chip';
            chip.textContent = c.source_id || c.title || 'source';
            chip.title = c.quote || '';
            citeDiv.appendChild(chip);
        });
        if (citations.length > 6) {
            const more = document.createElement('span');
            more.className = 'citation-chip';
            more.textContent = `+${citations.length - 6} more`;
            citeDiv.appendChild(more);
        }
        body.appendChild(citeDiv);
    }

    msg.appendChild(avatar);
    msg.appendChild(body);
    $messages.appendChild(msg);
    scrollToBottom();
}

function showConfirmBanner(originalPrompt) {
    pendingDesignPrompt = originalPrompt;
    const banner = document.createElement('div');
    banner.className = 'message assistant';
    banner.id = 'confirm-banner-msg';

    const avatar = document.createElement('div');
    avatar.className = 'message-avatar';
    avatar.textContent = '⚡';

    const body = document.createElement('div');
    body.className = 'message-body';

    const btns = document.createElement('div');
    btns.className = 'confirm-banner';

    const yesBtn = document.createElement('button');
    yesBtn.className = 'btn btn-primary btn-sm';
    yesBtn.textContent = '✓ Generate';
    yesBtn.addEventListener('click', () => confirmGenerate());

    const noBtn = document.createElement('button');
    noBtn.className = 'btn btn-ghost btn-sm';
    noBtn.textContent = '✗ Cancel';
    noBtn.addEventListener('click', () => {
        banner.remove();
        pendingDesignPrompt = null;
        appendMessage('assistant', 'Design generation cancelled. Answering as a question instead...');
        const promptStr = typeof originalPrompt === 'string'
            ? originalPrompt
            : JSON.stringify(originalPrompt);
        sendMessage(promptStr, 'question');
    });

    btns.appendChild(yesBtn);
    btns.appendChild(noBtn);
    body.appendChild(btns);
    banner.appendChild(avatar);
    banner.appendChild(body);
    $messages.appendChild(banner);
    scrollToBottom();
}

function showModeSwitchBanner() {
    const banner = document.createElement('div');
    banner.className = 'message assistant';
    banner.id = 'mode-switch-banner-msg';

    const avatar = document.createElement('div');
    avatar.className = 'message-avatar';
    avatar.textContent = '🧪';

    const body = document.createElement('div');
    body.className = 'message-body';

    const btns = document.createElement('div');
    btns.className = 'confirm-banner';

    const switchBtn = document.createElement('button');
    switchBtn.className = 'btn btn-primary btn-sm';
    switchBtn.textContent = '⚡ Switch to Full Agent';
    switchBtn.addEventListener('click', () => {
        banner.remove();
        switchAgentMode('full');
        appendMessage('assistant', 'Switched to **Full Wearables Agent**. How can I help with your hardware questions?');
    });

    const stayBtn = document.createElement('button');
    stayBtn.className = 'btn btn-ghost btn-sm';
    stayBtn.textContent = '🧪 Stay in Materials';
    stayBtn.addEventListener('click', () => {
        banner.remove();
        appendMessage('assistant', 'Alright, staying in **Materials Agent**. I will try to answer your question from a materials perspective, or you can ask something else about fabrication.');
        // Optionally re-send as a forced question if you want an actual answer
        // but the user said "If not continue the query as is"
    });

    btns.appendChild(switchBtn);
    btns.appendChild(stayBtn);
    body.appendChild(btns);
    banner.appendChild(avatar);
    banner.appendChild(body);
    $messages.appendChild(banner);
    scrollToBottom();
}

async function confirmGenerate() {
    if (!pendingDesignPrompt) return;

    // Remove confirm banner
    const bannerEl = document.getElementById('confirm-banner-msg');
    if (bannerEl) bannerEl.remove();
    $confirmModal.classList.remove('open');

    const prompt = pendingDesignPrompt;
    pendingDesignPrompt = null;

    // Show generating overlay
    const overlay = showGeneratingOverlay();

    try {
        const genEndpoints = {
            full: '/api/design/generate',
            materials: '/api/materials/generate',
            wearables: '/api/wearables/generate',
            code: '/api/code/generate',
        };
        const genEndpoint = genEndpoints[agentMode] || '/api/design/generate';
        const genBody = agentMode === 'materials' || agentMode === 'wearables'
            ? { prompt }
            : agentMode === 'code'
            ? { prompt, force: true }
            : { prompt, two_pass: true };
        const res = await fetch(`${API}${genEndpoint}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(genBody),
        });

        removeOverlay(overlay);

        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Generation failed' }));
            appendMessage('assistant', `Design generation failed: ${err.detail}`, 'error');
            return;
        }

        const data = await res.json();
        currentDesign = data.design;
        updateDesignIndicator(data.summary, data.valid);
        $btnShow.disabled = false;
        $btnExport.disabled = false;

        const designLabels = {
            full: 'New design',
            materials: 'Materials design',
            wearables: 'Wearable design scaffolded',
            code: 'Code',
        };
        const designIntents = {
            full: 'new_design',
            materials: 'materials_design',
            wearables: 'wearables_scaffold',
            code: 'code_generate',
        };
        const designLabel = designLabels[agentMode] || 'New design';
        appendMessage('assistant',
            `**${designLabel} generated!**\n\n${data.summary}\n\nValidation: ${data.valid ? '✓ Valid' : '✗ Invalid'}`,
            designIntents[agentMode] || 'new_design'
        );

    } catch (e) {
        removeOverlay(overlay);
        appendMessage('assistant', `Generation error: ${e.message}`, 'error');
    }
}

// ── Typing indicator ───────────────────────────────────────────────────

function showTyping() {
    const el = document.createElement('div');
    el.className = 'message assistant';
    el.id = 'typing-msg';
    const typingEmojis = { full: '⚡', materials: '🧪', wearables: '⌚', code: '💻' };
    const avatarEmoji = typingEmojis[agentMode] || '⚡';
    el.innerHTML = `
        <div class="message-avatar">${avatarEmoji}</div>
        <div class="typing-indicator">
            <div class="typing-dot"></div>
            <div class="typing-dot"></div>
            <div class="typing-dot"></div>
        </div>
    `;
    $messages.appendChild(el);
    scrollToBottom();
    return el;
}

function removeTyping(el) {
    if (el && el.parentNode) el.remove();
}

// ── Generating overlay ─────────────────────────────────────────────────

function showGeneratingOverlay() {
    const el = document.createElement('div');
    el.className = 'generating-overlay';
    const overlayTexts = {
        full: 'Generating design...',
        materials: 'Generating materials design...',
        wearables: 'Scaffolding wearable design...',
        code: 'Generating code...',
    };
    const overlayText = overlayTexts[agentMode] || 'Generating design...';
    el.innerHTML = `
        <div class="generating-spinner"></div>
        <div class="generating-text">${overlayText}</div>
        <div class="generating-subtext">This may take a few minutes</div>
    `;
    document.body.appendChild(el);
    return el;
}

function removeOverlay(el) {
    if (el && el.parentNode) el.remove();
}

// ── Load design ────────────────────────────────────────────────────────

function openLoadModal() {
    $loadModal.classList.add('open');
    $loadInput.value = 'design_runs/drop_cast/dropcast_01_strict.json';
    $loadInput.focus();
    $loadInput.select();
}

function closeLoadModal() {
    $loadModal.classList.remove('open');
}

async function confirmLoad() {
    const path = $loadInput.value.trim();
    if (!path) return;

    closeLoadModal();

    if ($welcomeCard) $welcomeCard.style.display = 'none';

    const typingEl = showTyping();

    try {
        const res = await fetch(`${API}/api/design/load`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path }),
        });

        removeTyping(typingEl);

        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Load failed' }));
            appendMessage('assistant', `Failed to load design: ${err.detail}`, 'error');
            return;
        }

        const data = await res.json();
        currentDesign = data.design;
        updateDesignIndicator(data.summary, data.valid);
        $btnShow.disabled = false;
        $btnExport.disabled = false;

        appendMessage('assistant',
            `**Design loaded!**\n\n${data.summary}\n\nValidation: ${data.valid ? '✓ Valid' : '✗ Invalid'}\n\nYou can now ask me questions about this design or request modifications.`,
            'other'
        );

    } catch (e) {
        removeTyping(typingEl);
        appendMessage('assistant', `Error loading design: ${e.message}`, 'error');
    }
}

// ── Design panel ───────────────────────────────────────────────────────

function toggleDesignPanel() {
    if (!currentDesign) return;
    $designPanel.classList.toggle('open');
    if ($designPanel.classList.contains('open')) {
        renderDesignPanel(currentDesign);
    }
}

function renderDesignPanel(design) {
    const app = design.application || {};
    const sensing = design.sensing || {};
    const hw = design.hardware || {};
    const power = design.power || {};
    const mat = design.materials || {};
    const fab = design.fabrication || {};
    const cites = design.citations || [];

    let html = '';

    // Application
    html += `<div class="design-section">
        <h3>Application</h3>
        <div class="design-field"><span class="design-field-label">Use Case</span><span class="design-field-value">${app.use_case || '—'}</span></div>
        <div class="design-field"><span class="design-field-label">Location</span><span class="design-field-value">${app.wear_location || '—'}</span></div>
        <div class="design-field"><span class="design-field-label">Target Wear</span><span class="design-field-value">${app.target_wear_time_hours || '—'}h</span></div>
    </div>`;

    // In materials mode, skip Sensing, Hardware, Power sections
    if (agentMode !== 'materials') {
        // Sensing
        const signals = (sensing.signals || []).map(s =>
            `${s.signal_type || '?'} via ${s.sensor_part || s.sensor_type || '?'}`
        ).join(', ');
        html += `<div class="design-section">
            <h3>Sensing</h3>
            <div class="design-field"><span class="design-field-label">Signals</span><span class="design-field-value">${signals || '—'}</span></div>
            <div class="design-field"><span class="design-field-label">Sample Rate</span><span class="design-field-value">${sensing.sampling_rate_hz || '—'} Hz</span></div>
        </div>`;

        // Hardware
        html += `<div class="design-section">
            <h3>Hardware</h3>
            <div class="design-field"><span class="design-field-label">MCU</span><span class="design-field-value">${hw.mcu || '—'}</span></div>
            <div class="design-field"><span class="design-field-label">Wireless</span><span class="design-field-value">${hw.wireless || '—'}</span></div>
        </div>`;

        // Power
        html += `<div class="design-section">
            <h3>Power</h3>
            <div class="design-field"><span class="design-field-label">Battery</span><span class="design-field-value">${power.battery_capacity_mAh || '—'} mAh</span></div>
            <div class="design-field"><span class="design-field-label">Avg Current</span><span class="design-field-value">${power.estimated_average_current_mA || '—'} mA</span></div>
            <div class="design-field"><span class="design-field-label">Runtime</span><span class="design-field-value">${power.estimated_runtime_hours || '—'}h</span></div>
        </div>`;
    }

    // Materials
    html += `<div class="design-section">
        <h3>Materials</h3>
        <div class="design-field"><span class="design-field-label">Substrate</span><span class="design-field-value">${mat.substrate || '—'}</span></div>
        <div class="design-field"><span class="design-field-label">Electrode</span><span class="design-field-value">${mat.electrode_material || '—'}</span></div>
        <div class="design-field"><span class="design-field-label">Encapsulation</span><span class="design-field-value">${mat.encapsulation || '—'}</span></div>`;
    if (mat.skin_contact_layer) {
        html += `<div class="design-field"><span class="design-field-label">Skin Contact</span><span class="design-field-value">${mat.skin_contact_layer}</span></div>`;
    }
    if (mat.electrode_type) {
        html += `<div class="design-field"><span class="design-field-label">Electrode Type</span><span class="design-field-value">${mat.electrode_type}</span></div>`;
    }
    if (mat.thickness_um) {
        html += `<div class="design-field"><span class="design-field-label">Thickness</span><span class="design-field-value">${mat.thickness_um} µm</span></div>`;
    }
    if (mat.max_strain_percent) {
        html += `<div class="design-field"><span class="design-field-label">Max Strain</span><span class="design-field-value">${mat.max_strain_percent}%</span></div>`;
    }
    html += `</div>`;

    // Fabrication steps
    const steps = fab.process_steps || [];
    if (steps.length) {
        html += `<div class="design-section"><h3>Fabrication (${steps.length} steps)</h3><ol class="design-steps">`;
        steps.forEach((step, i) => {
            const shortStep = step.length > 200 ? step.slice(0, 200) + '…' : step;
            html += `<li data-step="${i + 1}">${shortStep}</li>`;
        });
        html += `</ol></div>`;
    }

    // Equipment needed
    const equipment = fab.equipment_needed || [];
    if (equipment.length) {
        html += `<div class="design-section"><h3>Equipment Needed (${equipment.length})</h3>`;
        equipment.forEach(eq => {
            const specs = eq.specifications ? ` — ${eq.specifications}` : '';
            html += `<div class="design-field"><span class="design-field-label">${eq.name || '?'}</span><span class="design-field-value">${eq.purpose || ''}${specs}</span></div>`;
        });
        html += `</div>`;
    }

    // Citations
    if (cites.length) {
        html += `<div class="design-section"><h3>Citations (${cites.length})</h3>`;
        cites.forEach(c => {
            html += `<div class="design-field"><span class="design-field-label">${c.source_id || '?'}</span><span class="design-field-value">${(c.quote || '').slice(0, 100)}</span></div>`;
        });
        html += `</div>`;
    }

    $designContent.innerHTML = html;
}

// ── Export ──────────────────────────────────────────────────────────────

function exportDesign() {
    if (!currentDesign) return;
    const blob = new Blob([JSON.stringify(currentDesign, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'design_export.json';
    a.click();
    URL.revokeObjectURL(url);
}

// ── Clear chat ─────────────────────────────────────────────────────────

async function exportChat() {
    try {
        const res = await fetch(`${API}/api/chat/export`);
        const data = await res.json();
        const history = data.chat_history || [];

        let markdownContent = "# GPT Lab Chat Export\n\n";
        for (const msg of history) {
            const roleStr = msg.role === "user" ? "👤 User" : "⚡ Assistant";
            markdownContent += `### ${roleStr}\n${msg.content}\n\n---\n\n`;
        }

        const blob = new Blob([markdownContent], { type: "text/markdown" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "chat_history.md";
        a.click();
        URL.revokeObjectURL(url);
    } catch (e) {
        console.error("Failed to export chat:", e);
    }
}

async function clearChat() {
    try {
        await fetch(`${API}/api/chat/clear`, { method: 'POST' });
    } catch { }

    // Remove all messages except welcome
    const msgs = $messages.querySelectorAll('.message');
    msgs.forEach(m => m.remove());

    if (!currentDesign) {
        $welcomeCard.style.display = '';
    }
}

// ── File Uploads & Code Gen ─────────────────────────────────────────────

function handleFileAttach(e) {
    const files = Array.from(e.target.files);
    files.forEach(f => {
        // Prevent duplicate names
        if (!stagedFiles.find(sf => sf.name === f.name)) {
            stagedFiles.push(f);
        }
    });

    // Clear input so same file can be selected again if removed
    $fileUploadInput.value = '';

    renderAttachedFiles();
}

function renderAttachedFiles() {
    $attachedFiles.innerHTML = '';

    if (stagedFiles.length === 0) {
        $attachedFiles.style.display = 'none';
        return;
    }

    $attachedFiles.style.display = 'flex';

    stagedFiles.forEach((file, index) => {
        const chip = document.createElement('div');
        chip.className = 'file-chip';
        chip.innerHTML = `
            <span>📄 ${file.name}</span>
            <button class="file-chip-remove" data-index="${index}">✕</button>
        `;
        $attachedFiles.appendChild(chip);
    });

    // Add remove listeners
    $attachedFiles.querySelectorAll('.file-chip-remove').forEach(btn => {
        btn.addEventListener('click', (e) => {
            const idx = parseInt(e.target.dataset.index, 10);
            stagedFiles.splice(idx, 1);
            renderAttachedFiles();
        });
    });
}

async function uploadStagedFiles() {
    if (stagedFiles.length === 0) return;

    const formData = new FormData();
    stagedFiles.forEach(f => formData.append('files', f));

    try {
        await fetch(`${API}/api/upload`, {
            method: 'POST',
            body: formData
        });
        stagedFiles = [];
        renderAttachedFiles();
    } catch (e) {
        console.error("Failed to upload files:", e);
    }
}

async function handleDesignFileUpload(e) {
    const files = e.target.files;
    if (files.length === 0) return;

    closeLoadModal();
    if ($welcomeCard) $welcomeCard.style.display = 'none';

    const typingEl = showTyping();
    const formData = new FormData();
    formData.append('files', files[0]);

    try {
        const res = await fetch(`${API}/api/upload`, {
            method: 'POST',
            body: formData
        });

        removeTyping(typingEl);
        const data = await res.json();

        if (data.design_loaded) {
            currentDesign = data.design;
            updateDesignIndicator(data.summary, data.valid);
            $btnShow.disabled = false;
            $btnExport.disabled = false;
            $btnGenerateCode.disabled = false;

            appendMessage('assistant',
                `**Design profile loaded via file upload!**\n\n${data.summary}\n\nValidation: ${data.valid ? '✓ Valid' : '✗ Invalid'}`,
                'other'
            );
        } else {
            appendMessage('assistant', `Failed to load design from file. Ensure it is a valid JSON design format.`, 'error');
        }

    } catch (err) {
        removeTyping(typingEl);
        appendMessage('assistant', `Error uploading file: ${err.message}`, 'error');
    }

    $loadFileInput.value = '';
}

async function generateCodeRequest() {
    if (isSending) return;

    if ($welcomeCard) $welcomeCard.style.display = 'none';
    appendMessage('user', 'Please generate code for my current design.');

    const typingEl = showTyping();
    isSending = true;

    try {
        const res = await fetch(`${API}/api/code/generate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ prompt: "", force: true })
        });

        removeTyping(typingEl);

        if (!res.ok) {
            const err = await res.json().catch(() => ({ detail: 'Generation failed' }));
            appendMessage('assistant', `Code generation failed: ${err.detail}`, 'error');
            return;
        }

        const data = await res.json();
        generatedCodeFiles = data.files || {};

        if (Object.keys(generatedCodeFiles).length > 0) {
            appendMessage('assistant', `I've generated **${Object.keys(generatedCodeFiles).length}** code files for your design.`, 'assistant');
            openCodeModal();
        } else {
            appendMessage('assistant', 'No code files were generated. Are you sure the design requires code?', 'assistant');
        }

    } catch (e) {
        removeTyping(typingEl);
        appendMessage('assistant', `Generation error: ${e.message}`, 'error');
    } finally {
        isSending = false;
    }
}

function openCodeModal() {
    $codeModal.classList.add('open');
    renderCodeModal();
}

function renderCodeModal() {
    $codeFileList.innerHTML = '';
    const filenames = Object.keys(generatedCodeFiles);

    if (filenames.length === 0) {
        $codeDisplayArea.textContent = 'No files to display.';
        return;
    }

    filenames.forEach((filename, i) => {
        const tab = document.createElement('div');
        tab.className = `code-file-tab ${i === 0 ? 'active' : ''}`;
        tab.textContent = filename;
        tab.addEventListener('click', () => switchCodeTab(filename, tab));
        $codeFileList.appendChild(tab);
    });

    // Display first file
    $codeDisplayArea.textContent = generatedCodeFiles[filenames[0]];
}

function switchCodeTab(filename, activeTabElement) {
    document.querySelectorAll('.code-file-tab').forEach(t => t.classList.remove('active'));
    activeTabElement.classList.add('active');
    $codeDisplayArea.textContent = generatedCodeFiles[filename];
}

function downloadAllCodeFiles() {
    // A simple hack: stringify them into a single json, or just loop and download
    // A better approach would be JSZip, but here we just sequentially download as txt if not many
    const filenames = Object.keys(generatedCodeFiles);
    filenames.forEach(filename => {
        const blob = new Blob([generatedCodeFiles[filename]], { type: 'text/plain' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        a.click();
        URL.revokeObjectURL(url);
    });
}

// ── Helpers ────────────────────────────────────────────────────────────

function updateDesignIndicator(summary, valid) {
    const validStr = valid ? '✓ Valid' : '✗ Invalid';
    $designInd.innerHTML = `<span class="badge-valid ${valid ? 'pass' : 'fail'}">${validStr}</span> Design loaded`;
    $btnShow.disabled = false;
    $btnExport.disabled = false;
    $btnGenerateCode.disabled = false;
}

function scrollToBottom() {
    requestAnimationFrame(() => {
        $messages.scrollTop = $messages.scrollHeight;
    });
}

function formatMarkdown(text) {
    if (!text) return '';
    
    // First escape HTML to prevent XSS
    let formatted = text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
        
    // Handle closed multiline code blocks
    formatted = formatted.replace(/```[a-zA-Z0-9-]*\n([\s\S]*?)```/g, '<pre><code>$1</code></pre>');
    // Handle UNCLOSED multiline code blocks (when LLM cuts off mid-generation)
    formatted = formatted.replace(/```[a-zA-Z0-9-]*\n([\s\S]*)$/g, '<pre><code>$1</code></pre>');
    
    // Inline code
    formatted = formatted.replace(/`([^`]+)`/g, '<code>$1</code>');
    
    // Bold, citations
    formatted = formatted.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/\[Source:\s*([^\]]+)\]/g, '<code class="citation-inline">[Source: $1]</code>');
        
    // Handle newlines gracefully outside of pre blocks
    // Split by <pre> to avoid inserting <br> inside code blocks
    let parts = formatted.split(/(<pre><code>[\s\S]*?<\/code><\/pre>)/);
    for (let i = 0; i < parts.length; i++) {
        if (!parts[i].startsWith('<pre>')) {
            parts[i] = parts[i]
                .replace(/\n\n/g, '</p><p>')
                .replace(/\n/g, '<br>');
        }
    }
    
    return `<p>${parts.join('')}</p>`;
}

// ── Boot ───────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', init);
