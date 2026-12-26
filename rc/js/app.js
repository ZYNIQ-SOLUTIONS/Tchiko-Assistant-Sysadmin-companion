// Tchiko RC — Main web application controller.
// Pure vanilla ES modules, zero frameworks, full Tchiko Desktop parity over an encrypted channel.

import { BoopFaceAvatar, COATS, MOODS } from './boopface.js';
import { TchikoChannel } from './channel.js';
import { HoldToTalkRecorder, LiveTtsPlayer } from './live_audio.js';
import { initHomeScreenInstall } from './pwa.js';
import { renderMarkdownInto } from './markdown.js';
import { SigilCameraScanner, consumeHashPairToken, decodeManualPairCode, decodeSigilFromBlob } from './scanner.js';
import { RingGauge, copyText, iconSvg, showToast } from './ui.js';

const STORAGE_KEY = 'tchiko_rc_pair_v1';
const SSH_KEY_PROMPT = 'create an ssh key for my remote hetzner server in OpenSSH format';

const STARTERS = [
  { code: 'DIAG // SYS_HEALTH', icon: 'monitor', title: 'System Health Audit', desc: '/doctor · cpu, ram, storage, systemd', prompt: '/doctor' },
  { code: 'NET // PORT_AUDIT', icon: 'network', title: 'Open Socket Radar', desc: 'ss -tulpn · inspect listening daemon ports', prompt: 'check listening ports' },
  { code: 'SEC // SSH_KEYSMITH', icon: 'key', title: 'Ed25519 Key Forge', desc: 'generate hardened OpenSSH auth keypair', prompt: SSH_KEY_PROMPT },
  { code: 'MEM // CONTEXT_LEDGER', icon: 'memory', title: 'Active State & Ledger', desc: '/memory · session notes & active runbooks', prompt: '/memory' },
];

const QUICK_ACTIONS = [
  { code: 'SYS // DOCTOR', icon: 'monitor', title: 'Doctor Audit', desc: 'Full systemd & hardware diagnosis', prompt: '/doctor' },
  { code: 'PROC // TOP_LOAD', icon: 'list', title: 'Process Telemetry', desc: 'Active CPU/RSS memory hogs', prompt: '/procs' },
  { code: 'NET // SOCKETS', icon: 'network', title: 'Listening Ports', desc: 'Inspect listening sockets & bindings', prompt: 'check listening ports' },
  { code: 'CONT // DOCKER', icon: 'package', title: 'Docker Containers', desc: 'Daemon container fleet status', prompt: 'check docker containers' },
  { code: 'ENV // TOOLCHAINS', icon: 'wrench', title: 'Runtime Manifest', desc: 'python, node, git, rust toolchains', prompt: 'check installed tools versions' },
  { code: 'SEC // SSH_KEY', icon: 'key', title: 'Generate SSH Key', desc: 'Hardened Ed25519 OpenSSH pair', prompt: SSH_KEY_PROMPT },
];

const SLASH_MENU = [
  ['System doctor', '/doctor'],
  ['System report', '/sysinfo'],
  ['Top processes', '/procs'],
  ['Listening ports', 'check listening ports'],
  ['Desktop files', '/files ~/Desktop'],
  ['Learned experiences', '/experiences'],
  ['Learn from last task', '/learn'],
  ['Memory and notes', '/memory'],
  ['Permission policy', '/permissions'],
  ['Help', '/help'],
];

const CAPABILITIES = [
  ['bash_execution', 'terminal', 'Shell commands', 'Run bash and terminal commands'],
  ['filesystem_read_write', 'folder', 'Files', 'Read and write anywhere on the filesystem'],
  ['process_management', 'cpu', 'Processes and services', 'Inspect and manage with ps and systemctl'],
  ['desktop_automation', 'desktop', 'Desktop', 'Open apps, files and links; send notifications'],
  ['package_management', 'package', 'Packages', 'Install and update with apt, pip and npm'],
  ['network_requests', 'network', 'Network', 'Diagnostics and outbound requests'],
];

const TOOL_POLICIES = [
  ['always-proceed', 'Run without asking'],
  ['request-review', 'Ask before each command'],
  ['proceed-in-sandbox', 'Run inside the sandbox'],
  ['strict', 'Read-only'],
];

const ACCESS_CHOICES = [
  ['allow', 'Allow'],
  ['ask', 'Ask first'],
  ['deny', 'Block'],
];

const MODELS = ['gemini-2.5-pro', 'gemini-2.5-flash', 'gemini-next', 'antigravity-default'];

const $ = (id) => document.getElementById(id);
const isDesktopPointer = () => Boolean(window.matchMedia && window.matchMedia('(pointer: fine)').matches);

function syncRangeFill(input) {
  if (!input) return;
  const min = Number(input.min) || 0;
  const max = Number(input.max) || 100;
  const val = Number(input.value) || 0;
  const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
  input.style.setProperty('--range-pct', `${Math.max(0, Math.min(100, pct))}%`);
}

function wsEndpoint() {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws`;
}

function loadSavedPair() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    if (obj && obj.deviceId && obj.resumeSecret) return obj;
  } catch {}
  return null;
}

function savePair(rec) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(rec));
  } catch {}
}

function clearSavedPair() {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {}
}

class TchikoRCApp {
  constructor() {
    this.channel = null;
    this.scanner = null;
    this.avatars = {};
    this.gauges = {};
    this.config = null;
    this.state = {
      view: 'chat',
      settingsTab: 'access',
      activityFilter: 'all',
      busy: false,
      host: '',
      safetyCode: '',
      deviceName: '',
      engineLabel: '',
      cwd: '~',
      pendingApprovalId: null,
      latencyMs: null,
      experiences: [],
      learningMetrics: null,
      selectedExpSlug: '',
      expFilter: 'ALL',
      expQuery: '',
    };
    this._stream = null;
    this._pingTimer = null;
    this._blurTimer = null;
    this._updatingSettings = false;
    this._coatPreviews = {};
    this._pendingClarification = null;
    this._pendingExpEvents = [];
    this._liveCatalog = null;
    this._liveSnap = null;
    this._liveScreenOn = false;
    this._livePtrMode = 'click';
    this._liveHoldActive = false;
    this._liveUtteranceSeq = 0;
    this._liveHoldTimer = null;
    this._liveRecorder = null;
    this._liveTts = null;
  }

  init() {
    initHomeScreenInstall();
    this._initMobileChrome();
    this._initPairScreen();
    this._initAppShell();
    this._initPopovers();
    this._initGlobalPaste();
    this._bindVisualViewport();

    // 1. One-step link (#pair=<token>) takes immediate priority.
    const hashPair = consumeHashPairToken();
    if (hashPair) {
      this._connectWithSigil(hashPair);
      return;
    }

    // 2. Previously paired device: auto-resume encrypted channel.
    const saved = loadSavedPair();
    if (saved) {
      this._showSavedBanner(saved);
      this._connectWithResume(saved, true);
    }
  }

  _initMobileChrome() {
    const mq = window.matchMedia('(max-width: 767px)');
    const apply = () => {
      document.documentElement.classList.toggle('native-mobile', mq.matches);
    };
    mq.addEventListener('change', apply);
    apply();
  }

  _tapHaptic() {
    try {
      if (navigator.vibrate) navigator.vibrate(8);
    } catch {}
  }

  // ── Pair screen ────────────────────────────────────────────────────────────
  _initPairScreen() {
    const pairSize = window.matchMedia('(max-width: 767px)').matches
      ? Math.min(300, Math.round(window.innerWidth * 0.72))
      : 180;
    this.avatars.pair = new BoopFaceAvatar($('pair-boopface'), { size: pairSize, coat: 'phantom_cyan' });

    const videoEl = $('scanner-video');
    this.scanner = new SigilCameraScanner(videoEl, {
      onDetected: (decoded) => {
        this._hideCameraOverlay();
        showToast('Tchiko Sigil recognized — securing channel…', 'success');
        this._connectWithSigil(decoded);
      },
      onError: (msg) => {
        this._hideCameraOverlay();
        this._setPairError(msg);
      },
      onState: (st) => {
        $('scanner-state').textContent =
          st === 'starting'
            ? 'Opening camera…'
            : st === 'scanning'
              ? 'Align the Tchiko Sigil inside the ring'
              : '';
      },
    });

    $('btn-scan-sigil').addEventListener('click', () => {
      if ($('pair-action-rail').classList.contains('mode-code')) {
        this._setPairMode('scan');
        return;
      }
      this._setPairError('');
      $('scanner-overlay').hidden = false;
      this.scanner.start();
    });

    $('btn-close-scanner').addEventListener('click', () => {
      this.scanner.stop();
      this._hideCameraOverlay();
    });

    const fileInput = $('sigil-file-input');
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files && fileInput.files[0];
      fileInput.value = '';
      if (file) await this._handleSigilBlob(file);
    });

    const dropZone = $('pair-dropzone');
    for (const evName of ['dragenter', 'dragover']) {
      dropZone.addEventListener(evName, (e) => {
        e.preventDefault();
        dropZone.classList.add('dragover');
      });
    }
    for (const evName of ['dragleave', 'drop']) {
      dropZone.addEventListener(evName, (e) => {
        e.preventDefault();
        dropZone.classList.remove('dragover');
      });
    }
    dropZone.addEventListener('drop', async (e) => {
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) await this._handleSigilBlob(file);
    });

    $('btn-resume-saved').addEventListener('click', () => {
      const saved = loadSavedPair();
      if (saved) this._connectWithResume(saved, false);
    });
    $('btn-forget-saved').addEventListener('click', () => {
      clearSavedPair();
      $('saved-pair-card').hidden = true;
      showToast('Cleared saved device pairing');
    });

    $('manual-code-form').addEventListener('submit', (e) => {
      e.preventDefault();
      if (!$('pair-action-rail').classList.contains('mode-code')) {
        this._setPairMode('code');
        return;
      }
      this._connectWithManualCode($('manual-code-input').value);
    });
    $('btn-manual-connect').addEventListener('click', () => {
      if (!$('pair-action-rail').classList.contains('mode-code')) {
        this._setPairMode('code');
        return;
      }
      this._connectWithManualCode($('manual-code-input').value);
    });
    this._bindPairCompanionFollow();
  }

  _setPairMode(mode) {
    const rail = $('pair-action-rail');
    const code = mode === 'code';
    rail.classList.toggle('mode-code', code);
    const toggle = $('btn-manual-connect');
    toggle.setAttribute('aria-expanded', code ? 'true' : 'false');
    toggle.setAttribute('aria-label', code ? 'Connect' : 'Connect by code');
    $('manual-code-input').tabIndex = code ? 0 : -1;
    if (code) $('manual-code-input').focus();
  }

  _bindPairCompanionFollow() {
    const screen = $('pair-screen');
    const bay = document.querySelector('.specimen-bay');
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const place = (x, y) => {
      const face = this.avatars.pair;
      if (!face || screen.hidden) return;
      const look = face.lookAt(x, y);
      if (reduced || !bay) return;
      bay.style.transform = `translate(${(look.x * 14).toFixed(1)}px, ${(look.y * 10).toFixed(1)}px)`;
    };
    const reset = () => {
      const face = this.avatars.pair;
      if (face) {
        face.targetX = 0;
        face.targetY = 0;
      }
      if (bay) bay.style.transform = '';
    };
    screen.addEventListener('pointerdown', (ev) => place(ev.clientX, ev.clientY));
    screen.addEventListener('pointermove', (ev) => place(ev.clientX, ev.clientY));
    screen.addEventListener('pointerleave', reset);
    screen.addEventListener('pointercancel', reset);
  }

  _connectWithManualCode(raw) {
    const decoded = decodeManualPairCode(raw);
    if (!decoded) {
      this._setPairError('That code is not a Tchiko pairing code. Paste the one-step link or the code from Tchiko Desktop.');
      $('manual-code-input').focus();
      return;
    }
    this._setPairError('');
    this._connectWithSigil(decoded);
  }

  _initGlobalPaste() {
    window.addEventListener('paste', async (e) => {
      if ($('pair-screen').hidden) return;
      const items = (e.clipboardData && e.clipboardData.items) || [];
      for (const item of items) {
        if (item.type && item.type.startsWith('image/')) {
          const blob = item.getAsFile();
          if (blob) {
            e.preventDefault();
            await this._handleSigilBlob(blob);
            return;
          }
        }
      }
      const text = e.clipboardData && e.clipboardData.getData('text');
      const target = e.target;
      const typingCode = target && target.id === 'manual-code-input';
      if (!typingCode && text && decodeManualPairCode(text)) {
        e.preventDefault();
        this._connectWithManualCode(text);
      }
    });
  }

  async _handleSigilBlob(blob) {
    this._setPairError('');
    this._setPairBusy(true, 'Reading Tchiko Sigil…');
    try {
      const decoded = await decodeSigilFromBlob(blob);
      if (!decoded) {
        this._setPairBusy(false);
        this._setPairError('No Tchiko Sigil found in that image. Make sure the full circular ring is visible.');
        return;
      }
      await this._connectWithSigil(decoded);
    } catch (err) {
      this._setPairBusy(false);
      this._setPairError(err.message || 'Could not decode image.');
    }
  }

  _hideCameraOverlay() {
    $('scanner-overlay').hidden = true;
  }

  _showSavedBanner(saved) {
    $('saved-pair-host').textContent = saved.host || 'Tchiko Desktop';
    $('saved-pair-card').hidden = false;
  }

  _setPairError(msg) {
    const el = $('pair-error');
    el.textContent = msg;
    el.hidden = !msg;
  }

  _setPairBusy(busy, label = '') {
    $('pair-busy').hidden = !busy;
    if (label) $('pair-busy-label').textContent = label;
    $('btn-scan-sigil').disabled = busy;
    $('btn-manual-connect').disabled = busy;
    $('manual-code-input').disabled = busy;
  }

  // ── Connection lifecycle ───────────────────────────────────────────────────
  _createChannel() {
    if (this.channel) this.channel.disconnect();
    this.channel = new TchikoChannel(wsEndpoint(), {
      onMessage: (msg) => this._onServerMessage(msg),
      onPaired: (rec) => {
        savePair(rec);
        this._showSavedBanner(rec);
      },
      onStatus: (status, detail, code) => {
        if (status === 'disconnected') {
          this._stopPing();
          const intentionalUnpair = Boolean(this._unpairing);
          this._unpairing = false;
          this.state.busy = false;
          this._syncSend();
          if (intentionalUnpair) {
            this._showPairScreen('');
            return;
          }
          this._showPairScreen(detail || 'Disconnected from Tchiko Desktop');
          if (code === 4009) {
            showToast('Session moved to another Tchiko RC connection', 'warn');
          } else if (code === 4008) {
            showToast(detail || 'Disconnected by desktop', 'warn');
          }
        }
      },
      onError: () => {},
    });
    return this.channel;
  }

  async _connectWithSigil(decoded) {
    this._setPairError('');
    this._setPairBusy(true, 'Handshaking (ECDH P-256 + AES-256-GCM)…');
    try {
      const ch = this._createChannel();
      const res = await ch.connect({
        mode: 'pair',
        sessionId: decoded.sessionId,
        secret: decoded.secret,
      });
      this._onAuthenticated(res);
    } catch (err) {
      this._setPairBusy(false);
      this._setPairError(err.message || 'Pairing failed.');
    }
  }

  async _connectWithResume(saved, silent) {
    this._setPairError('');
    this._setPairBusy(true, `Reconnecting to ${saved.host || 'Tchiko Desktop'}…`);
    try {
      const ch = this._createChannel();
      const res = await ch.connect({
        mode: 'resume',
        deviceId: saved.deviceId,
        resumeSecret: saved.resumeSecret,
      });
      this._onAuthenticated(res);
    } catch (err) {
      this._setPairBusy(false);
      if (err.code === 'unpaired') {
        clearSavedPair();
        $('saved-pair-card').hidden = true;
      }
      if (!silent || err.code === 'unpaired') {
        this._setPairError(err.message || 'Could not reconnect.');
      }
    }
  }

  _onAuthenticated({ host, safetyCode }) {
    this._unpairing = false;
    this._setPairBusy(false);
    this._setPairError('');
    this.state.host = host;
    this.state.safetyCode = safetyCode;
    $('pair-screen').hidden = true;
    $('app-shell').hidden = false;
    this.avatars.pair?.stop();
    this.avatars.mini?.start();
    if (!$('chat-welcome').hidden) this.avatars.welcome?.start();
    $('safety-code-value').textContent = safetyCode;
    $('remote-safety-code').textContent = safetyCode;
    $('remote-host-name').textContent = host || 'Tchiko Desktop';
    $('session-host-label').textContent = host || 'Tchiko Desktop';
    this._startPing();
    showToast(`Encrypted channel active · ${safetyCode}`, 'success');
    if (isDesktopPointer()) $('prompt-input').focus();
  }

  _showPairScreen(reason) {
    this._teardownLiveSession();
    $('session-modal').hidden = true;
    $('app-shell').hidden = true;
    $('pair-screen').hidden = false;
    this.avatars.mini?.stop();
    this.avatars.welcome?.stop();
    this.avatars.pair?.start();
    this._setPairBusy(false);
    this._setPairError(reason || '');
    const saved = loadSavedPair();
    if (saved) this._showSavedBanner(saved);
  }

  _startPing() {
    this._stopPing();
    const sendPing = () => {
      if (this.channel && this.channel.connected) {
        this.channel.send({ type: 'ping', t: Date.now() }).catch(() => {});
      }
    };
    sendPing();
    this._pingTimer = setInterval(sendPing, 12000);
  }

  _stopPing() {
    if (this._pingTimer) {
      clearInterval(this._pingTimer);
      this._pingTimer = null;
    }
  }

  // Keep the shell inside the visible viewport when the mobile keyboard opens.
  // Android already shrinks window.innerHeight; iOS does not, so follow visualViewport.
  _bindVisualViewport() {
    const vv = window.visualViewport;
    if (!vv) return;
    const root = document.documentElement;
    const apply = () => {
      root.style.setProperty('--app-height', `${Math.round(vv.height)}px`);
      root.style.setProperty('--app-offset', `${Math.round(vv.offsetTop)}px`);
    };
    vv.addEventListener('resize', apply);
    vv.addEventListener('scroll', apply);
    window.addEventListener('orientationchange', () => setTimeout(apply, 280));
    apply();
  }

  _bindSheetSwipe(el, close) {
    if (!el || !close) return;
    let startY = 0;
    let tracking = false;
    el.addEventListener('touchstart', (e) => {
      if (!e.touches || e.touches.length !== 1) return;
      const touch = e.touches[0];
      const handle = el.querySelector('.sheet-handle');
      const fromHandle = Boolean(handle && (handle === e.target || handle.contains(e.target)));
      const fromTop = touch.clientY - el.getBoundingClientRect().top < 36;
      if (!fromHandle && !fromTop) {
        tracking = false;
        return;
      }
      startY = touch.clientY;
      tracking = true;
    }, { passive: true });
    el.addEventListener('touchend', (e) => {
      if (!tracking || !e.changedTouches || !e.changedTouches.length) return;
      tracking = false;
      if (e.changedTouches[0].clientY - startY > 72) close();
    }, { passive: true });
  }

  // ── App shell setup ────────────────────────────────────────────────────────
  _initAppShell() {
    this.avatars.mini = new BoopFaceAvatar($('header-boopface'), { size: 34, coat: 'phantom_cyan' });
    this.avatars.welcome = new BoopFaceAvatar($('welcome-boopface'), { size: 88, coat: 'phantom_cyan' });

    // Segmented nav switcher (desktop topbar + mobile bottom tabbar)
    document.querySelectorAll('[data-nav]').forEach((btn) => {
      btn.addEventListener('click', () => this._switchView(btn.dataset.nav));
    });

    // Header actions
    $('btn-new-chat').addEventListener('click', () => {
      if (this.state.busy) {
        showToast('Wait for Tchiko to finish the current reply', 'warn');
        return;
      }
      this._send({ type: 'new_chat' });
    });

    $('btn-perm-pill').addEventListener('click', () => {
      this._switchView('settings');
      this._switchSettingsTab('access');
    });

    $('btn-security-pill').addEventListener('click', () => {
      $('session-modal').hidden = false;
    });
    $('btn-close-session-modal').addEventListener('click', () => {
      $('session-modal').hidden = true;
    });
    $('session-modal').addEventListener('click', (e) => {
      if (e.target === $('session-modal')) $('session-modal').hidden = true;
    });

    $('btn-modal-disconnect').addEventListener('click', () => {
      $('session-modal').hidden = true;
      this._disconnectManual();
    });
    $('btn-modal-unpair').addEventListener('click', () => {
      $('session-modal').hidden = true;
      this._unpairDevice();
    });

    // Welcome starter tiles
    const starterGrid = $('starter-grid');
    starterGrid.innerHTML = '';
    for (const s of STARTERS) starterGrid.append(this._makeTile(s));

    // Quick actions grid on System page
    const qaGrid = $('quick-actions-grid');
    qaGrid.innerHTML = '';
    for (const a of QUICK_ACTIONS) qaGrid.append(this._makeTile(a));

    // Ring gauges (SVG viewBox scales cleanly via CSS)
    this.gauges.cpu = new RingGauge($('gauge-cpu'), 84);
    this.gauges.ram = new RingGauge($('gauge-ram'), 84);
    this.gauges.disk = new RingGauge($('gauge-disk'), 84);
    if ($('exp-rate-gauge')) {
      this.gauges.expRate = new RingGauge($('exp-rate-gauge'), 64);
    }

    // Manual telemetry refresh
    const refreshBtn = $('btn-refresh-telemetry');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', () => {
        this._send({ type: 'request_telemetry' });
        refreshBtn.classList.add('spinning');
        setTimeout(() => refreshBtn.classList.remove('spinning'), 620);
      });
    }

    // System page Full Access toggle
    $('sys-full-access').addEventListener('change', (e) => {
      if (this._updatingSettings) return;
      this._send({ type: 'update_config', patch: { approve_all_system_permissions: e.target.checked } });
    });

    // Approval banner buttons
    $('btn-approve-run').addEventListener('click', () => this._sendApproval('allow'));
    $('btn-approve-always').addEventListener('click', () => this._sendApproval('always'));
    $('btn-approve-deny').addEventListener('click', () => this._sendApproval('deny'));

    // Chat composer + mobile bottom-bar auto-hide on keyboard focus
    const input = $('prompt-input');
    const composer = $('composer-box');
    const shell = $('app-shell');
    const syncSend = () => {
      $('btn-send').disabled = this.state.busy || !input.value.trim();
    };
    input.addEventListener('input', () => {
      input.style.height = 'auto';
      input.style.height = `${Math.min(input.scrollHeight, 132)}px`;
      syncSend();
    });
    input.addEventListener('focus', () => {
      if (this._blurTimer) clearTimeout(this._blurTimer);
      composer.classList.add('focused');
      shell.classList.add('composer-focused');
    });
    input.addEventListener('blur', () => {
      composer.classList.remove('focused');
      this._blurTimer = setTimeout(() => {
        shell.classList.remove('composer-focused');
      }, 160);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        this._submitComposer();
      }
    });
    $('btn-send').addEventListener('click', () => this._submitComposer());
    this._syncSend = syncSend;
    this._initRcVoice();
    this._initLiveMode();
    $('app-shell').setAttribute('data-view', this.state.view || 'chat');

    // Activity clear & client-side filter chips
    $('btn-clear-activity').addEventListener('click', () => {
      this._send({ type: 'clear_activity' });
    });
    document.querySelectorAll('[data-activity-filter]').forEach((chip) => {
      chip.addEventListener('click', () => {
        this.state.activityFilter = chip.dataset.activityFilter || 'all';
        document.querySelectorAll('[data-activity-filter]').forEach((c) => {
          c.classList.toggle('active', c.dataset.activityFilter === this.state.activityFilter);
        });
        this._applyActivityFilter();
      });
    });

    this._initBrainPage();
    this._initExperiencesPage();
    this._buildSettingsPage();
  }

  _initPopovers() {
    const slashPop = $('slash-popover');
    const moodPop = $('mood-popover');
    const backdrop = $('sheet-backdrop');

    const closeSheets = () => {
      slashPop.hidden = true;
      moodPop.hidden = true;
      if (backdrop) backdrop.hidden = true;
    };

    slashPop.innerHTML = '<div class="sheet-handle" aria-hidden="true"></div><div class="popover-title">Quick Commands</div><div class="popover-list"></div>';
    const slashList = slashPop.querySelector('.popover-list');
    for (const [label, cmd] of SLASH_MENU) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'popover-item';
      btn.innerHTML = `<span>${label}</span><span class="mono muted">${cmd}</span>`;
      btn.addEventListener('click', () => {
        closeSheets();
        this._submitPrompt(cmd);
      });
      slashList.append(btn);
    }

    moodPop.innerHTML = '<div class="sheet-handle" aria-hidden="true"></div><div class="popover-title">Companion Mood</div><div class="popover-mood-grid"></div>';
    const moodGrid = moodPop.querySelector('.popover-mood-grid');
    for (const [key, label] of MOODS) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'popover-item mood-pill';
      btn.textContent = label;
      btn.addEventListener('click', () => {
        closeSheets();
        this._triggerMood(key);
      });
      moodGrid.append(btn);
    }

    $('btn-slash-menu').addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = slashPop.hidden;
      closeSheets();
      if (willOpen) {
        slashPop.hidden = false;
        if (backdrop) backdrop.hidden = false;
      }
    });
    $('btn-mood-menu').addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = moodPop.hidden;
      closeSheets();
      if (willOpen) {
        moodPop.hidden = false;
        if (backdrop) backdrop.hidden = false;
      }
    });
    if (backdrop) {
      backdrop.addEventListener('click', (e) => {
        e.stopPropagation();
        closeSheets();
      });
    }
    this._bindSheetSwipe(slashPop, closeSheets);
    this._bindSheetSwipe(moodPop, closeSheets);
    this._bindSheetSwipe(document.querySelector('#session-modal .modal-card'), () => {
      $('session-modal').hidden = true;
    });
    slashPop.addEventListener('click', (e) => e.stopPropagation());
    moodPop.addEventListener('click', (e) => e.stopPropagation());
    document.addEventListener('click', closeSheets);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        closeSheets();
        $('session-modal').hidden = true;
      }
    });
  }

  _buildSettingsPage() {
    document.querySelectorAll('[data-settings-tab]').forEach((btn) => {
      btn.addEventListener('click', () => this._switchSettingsTab(btn.dataset.settingsTab));
    });

    // Capabilities rows
    const capsCard = $('settings-caps-card');
    capsCard.innerHTML = '';
    for (const [key, ico, title, desc] of CAPABILITIES) {
      const row = document.createElement('label');
      row.className = 'pref-row';
      row.innerHTML = `
        <span class="pref-ico">${iconSvg(ico, 16)}</span>
        <span class="pref-text">
          <span class="pref-title">${title}</span>
          <span class="pref-desc">${desc}</span>
        </span>
        <input type="checkbox" class="tchiko-switch" data-cap="${key}" />
      `;
      capsCard.append(row);
    }

    // Select choices
    const fillSelect = (id, list) => {
      const sel = $(id);
      if (!sel) return;
      sel.innerHTML = '';
      for (const [val, label] of list) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = label;
        sel.append(opt);
      }
    };
    fillSelect('set-tool-policy', TOOL_POLICIES);
    fillSelect('set-file-access', ACCESS_CHOICES);
    fillSelect('set-net-access', ACCESS_CHOICES);
    fillSelect('set-model', MODELS.map((m) => [m, m]));
    fillSelect('set-voice-backend', [['auto', 'Auto'], ['vllm', 'vLLM'], ['ollama', 'Ollama']]);
    fillSelect('set-live-command-path', [['current', 'Current matcher and agent'], ['noca', 'NVIDIA NOCA']]);
    fillSelect('set-speech-path', [['local', 'Local STT and TTS'], ['gemini', 'Gemini STT and TTS']]);
    this._fillSelect = fillSelect;

    // Coat picker
    const coatGrid = $('settings-coat-grid');
    coatGrid.innerHTML = '';
    for (const [key, spec] of Object.entries(COATS)) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'coat-btn';
      btn.dataset.coat = key;
      const thumb = document.createElement('div');
      thumb.className = 'coat-thumb';
      const lbl = document.createElement('span');
      lbl.textContent = spec.label;
      btn.append(thumb, lbl);
      this._coatPreviews[key] = new BoopFaceAvatar(thumb, { size: 68, coat: key, interactive: false, animate: false });
      btn.addEventListener('click', () => {
        if (this._updatingSettings) return;
        this._send({ type: 'update_config', patch: { ghost_widget: { theme: key } } });
      });
      coatGrid.append(btn);
    }

    // Wire settings controls
    $('set-master-switch').addEventListener('change', (e) => {
      if (this._updatingSettings) return;
      this._send({ type: 'update_config', patch: { approve_all_system_permissions: e.target.checked } });
    });

    const sendPermPatch = () => {
      if (this._updatingSettings) return;
      const capabilities = {};
      document.querySelectorAll('[data-cap]').forEach((el) => {
        capabilities[el.dataset.cap] = el.checked;
      });
      this._send({
        type: 'update_config',
        patch: {
          permissions: {
            tool_execution_policy: $('set-tool-policy').value,
            non_workspace_file_access: $('set-file-access').value,
            internet_access_policy: $('set-net-access').value,
            terminal_sandbox: $('set-sandbox').checked,
            capabilities,
          },
        },
      });
    };

    document.querySelectorAll('[data-cap]').forEach((el) => el.addEventListener('change', sendPermPatch));
    for (const id of ['set-tool-policy', 'set-file-access', 'set-net-access', 'set-sandbox']) {
      $(id).addEventListener('change', sendPermPatch);
    }

    $('set-model').addEventListener('change', (e) => {
      if (this._updatingSettings) return;
      this._send({ type: 'update_config', patch: { agent: { model: e.target.value } } });
    });

    const sendLearningPatch = () => {
      if (this._updatingSettings) return;
      this._send({
        type: 'update_config',
        patch: {
          learning: {
            ask_before_ambiguous: $('set-ask-ambiguous').checked,
            auto_learn_experiences: $('set-auto-learn').checked,
            auto_promote_verified: $('set-auto-promote').checked,
            auto_rollback_on_failure: $('set-auto-rollback').checked,
          },
        },
      });
    };
    for (const id of ['set-ask-ambiguous', 'set-auto-learn', 'set-auto-promote', 'set-auto-rollback']) {
      if ($(id)) $(id).addEventListener('change', sendLearningPatch);
    }

    const sendGhostPatch = () => {
      if (this._updatingSettings) return;
      const sizeEl = $('set-size');
      const opacityEl = $('set-opacity');
      syncRangeFill(sizeEl);
      syncRangeFill(opacityEl);
      const size = Number(sizeEl.value);
      const opacity = Number(opacityEl.value);
      $('set-size-val').textContent = `${size} px`;
      $('set-opacity-val').textContent = `${Math.round(opacity * 100)}%`;
      this._send({
        type: 'update_config',
        patch: {
          ghost_widget: {
            size,
            opacity,
            always_on_top: $('set-always-top').checked,
            show_speech_bubble: $('set-bubble').checked,
          },
        },
      });
    };
    let ghostPatchTimer = null;
    const flushGhostPatch = () => {
      if (ghostPatchTimer) {
        clearTimeout(ghostPatchTimer);
        ghostPatchTimer = null;
      }
      sendGhostPatch();
    };
    const scheduleGhostPatch = () => {
      const size = Number($('set-size').value);
      const opacity = Number($('set-opacity').value);
      $('set-size-val').textContent = `${size} px`;
      $('set-opacity-val').textContent = `${Math.round(opacity * 100)}%`;
      if (ghostPatchTimer) clearTimeout(ghostPatchTimer);
      ghostPatchTimer = setTimeout(flushGhostPatch, 120);
    };
    for (const id of ['set-size', 'set-opacity']) {
      $(id).addEventListener('input', scheduleGhostPatch);
      $(id).addEventListener('change', flushGhostPatch);
    }
    for (const id of ['set-always-top', 'set-bubble']) {
      $(id).addEventListener('change', flushGhostPatch);
    }
    syncRangeFill($('set-size'));
    syncRangeFill($('set-opacity'));

    $('btn-settings-disconnect').addEventListener('click', () => this._disconnectManual());
    $('btn-settings-unpair').addEventListener('click', () => this._unpairDevice());
    this._bindLiveSettings();
  }

  _makeTile({ icon, title, desc, prompt, code }) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'action-tile';
    btn.innerHTML = `
      <span class="tile-icon">${iconSvg(icon, 16)}</span>
      <span class="tile-text">
        ${code ? `<span class="tile-code">${code}</span>` : ''}
        <span class="tile-title">${title}</span>
        <span class="tile-desc">${desc}</span>
      </span>
    `;
    btn.addEventListener('click', () => {
      this._switchView('chat');
      this._submitPrompt(prompt);
    });
    return btn;
  }

  _switchView(view) {
    if (view !== this.state.view) this._tapHaptic();
    const previous = this.state.view;
    document.querySelectorAll('[data-nav]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.nav === view);
    });
    if (view === 'experiences') {
      view = 'brain';
      this._switchBrainTab('experiences');
    }
    this.state.view = view;
    $('app-shell')?.setAttribute('data-view', view);
    for (const v of ['chat', 'live', 'system', 'brain', 'activity', 'settings']) {
      const panel = $(`view-${v}`);
      if (!panel) continue;
      const show = v === view;
      panel.hidden = !show;
      if (show && document.documentElement.classList.contains('native-mobile')) {
        panel.classList.remove('view-enter');
        void panel.offsetWidth;
        panel.classList.add('view-enter');
      }
    }
    if (previous === 'live' && view !== 'live') this._leaveLiveView();
    if (view === 'live') this._enterLiveView();
    if (view === 'system') this._send({ type: 'request_telemetry' });
    if (view === 'brain') {
      this._renderBrainPage();
      this._renderExperiencesPage();
      this._send({ type: 'brain_get' });
      this._send({ type: 'experiences_list' });
    }
    if (view === 'chat' && isDesktopPointer()) $('prompt-input').focus();
  }

  _switchSettingsTab(tab) {
    this.state.settingsTab = tab;
    document.querySelectorAll('[data-settings-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.settingsTab === tab);
    });
    for (const t of ['access', 'agent', 'live', 'companion', 'remote']) {
      const panel = $(`settings-panel-${t}`);
      if (panel) panel.hidden = t !== tab;
    }
  }

  // ── Outbound commands ──────────────────────────────────────────────────────
  _send(msg, onFail) {
    if (!this.channel || !this.channel.connected) {
      if (typeof onFail === 'function') onFail(new Error('Not connected'));
      return;
    }
    this.channel.send(msg).catch((err) => {
      if (typeof onFail === 'function') onFail(err);
    });
  }

  _submitComposer() {
    const input = $('prompt-input');
    const text = input.value.trim();
    if (!text || this.state.busy) return;
    input.value = '';
    input.style.height = 'auto';
    this._syncSend();
    this._submitPrompt(text);
  }

  _submitPrompt(text) {
    if (!text.trim() || this.state.busy) return;
    this.state.busy = true;
    this._syncSend();
    this._setStatus('thinking', 'Thinking…');
    this._send({ type: 'prompt', text: text.trim() }, () => {
      this.state.busy = false;
      this._syncSend();
      this._setStatus('idle', 'Ready');
      showToast('Could not send message — check connection', 'error');
    });
  }

  _submitClarificationReply(text) {
    if (!text.trim() || this.state.busy) return;
    this.state.busy = true;
    this._syncSend();
    this._setStatus('thinking', 'Continuing…');
    this._send({ type: 'clarification_reply', text: text.trim() }, () => {
      this.state.busy = false;
      this._syncSend();
      this._setStatus('idle', 'Ready');
      showToast('Could not send clarification — check connection', 'error');
    });
  }

  _sendApproval(decision) {
    const id = this.state.pendingApprovalId;
    if (!id) return;
    this.state.pendingApprovalId = null;
    $('approval-banner').hidden = true;
    this._send({ type: 'approval_response', id, decision });
  }

  _triggerMood(mood) {
    this.avatars.mini.setMood(mood, 6);
    this.avatars.welcome.setMood(mood, 6);
    this._send({ type: 'trigger_mood', mood });
  }

  _disconnectManual() {
    this._stopPing();
    if (this.channel) this.channel.disconnect();
    this._showPairScreen('');
    showToast('Disconnected from Tchiko Desktop');
  }

  _unpairDevice() {
    this._unpairing = true;
    this._send({ type: 'unpair' });
    clearSavedPair();
    $('saved-pair-card').hidden = true;
    setTimeout(() => {
      this._stopPing();
      if (this.channel) this.channel.disconnect();
      this._showPairScreen('');
      showToast('Device unpaired from Tchiko Desktop', 'warn');
    }, 120);
  }

  // ── Inbound server messages ────────────────────────────────────────────────
  _onServerMessage(msg) {
    switch (msg.type) {
      case 'state_sync':
        this._applyStateSync(msg);
        break;
      case 'telemetry':
        this._applyTelemetry(msg.telemetry);
        if (msg.cwd) this._setCwd(msg.cwd);
        break;
      case 'config_updated':
        this._applyConfig(msg.config);
        break;
      case 'live_state':
        this._applyLiveState(msg.live || {});
        break;
      case 'live_voice_stage':
        this._onLiveVoiceStage(msg);
        break;
      case 'live_voice_transcript':
        this._onLiveVoiceTranscript(msg);
        break;
      case 'live_tts_chunk':
        this._onLiveTtsChunk(msg);
        break;
      case 'live_tts_done':
        this._onLiveTtsDone(msg);
        break;
      case 'live_tts_stop':
        this._liveTts?.stop();
        this._setLiveViewClass('is-speaking', false);
        break;
      case 'live_narration':
        this._setLiveCaption('assistant', msg.text || '');
        break;
      case 'live_screen_frame':
        this._onLiveScreenFrame(msg);
        break;
      case 'live_screen_unavailable':
        this._onLiveScreenUnavailable(msg);
        break;
      case 'live_vision_result':
        if (msg.message) showToast(msg.message, msg.ok ? 'success' : 'warn');
        break;
      case 'live_input_ack':
        if (msg.ok === false && msg.detail) showToast(msg.detail, 'warn');
        break;
      case 'tunnel_status':
        this._applyTransportLabel(msg.tunnel, this.state.viaProxy);
        break;
      case 'experiences_sync':
        this._applyExperiencesSync(msg.experiences, msg.learning_metrics);
        break;
      case 'brain_sync':
        if (msg.brain) this._applyBrainSync(msg.brain);
        break;
      case 'brain_result':
        if (msg.output) showToast(msg.output);
        break;
      case 'experience_result':
        this._showExperienceResult(msg);
        break;
      case 'experience_event':
        this._pendingExpEvents.push(msg);
        this._appendActivity(
          'learn',
          `${(msg.event || msg.kind) === 'used' ? 'Used' : 'Learned'} Experience ${msg.slug || ''}${msg.maturity ? ` (${msg.maturity})` : ''}`,
          msg.ts
        );
        if (!this._stream && this.state.view === 'chat') {
          const feed = $('chat-feed');
          if (feed && feed.lastElementChild && feed.lastElementChild.classList.contains('assistant')) {
            feed.lastElementChild.append(this._buildExperienceBanner(msg));
            this._pendingExpEvents.pop();
            this._scrollChatToBottom(false);
          }
        }
        break;
      case 'clarification_needed':
        this._pendingClarification = msg;
        this._appendActivity('ask_user', msg.question || 'Clarification requested', msg.ts);
        this._setStreamChip('Waiting for your clarification…');
        break;
      case 'phase':
        this._appendActivity((msg.phase || 'think').toLowerCase(), msg.text || '', msg.ts);
        if (msg.text) this._setStreamChip(msg.text);
        break;
      case 'chat_user':
        this._hideWelcome();
        this._appendUserBubble(msg.text);
        break;
      case 'reply_start':
        this.state.busy = true;
        this._pendingClarification = null;
        this._pendingExpEvents = [];
        this._syncSend();
        this._startStreamingReply(msg.ts);
        break;
      case 'thought':
        this._appendActivity('think', msg.text, msg.ts);
        this._setStreamChip(msg.text);
        break;
      case 'tool_call':
        this._appendActivity('tool', `${msg.name}  ${msg.args}`, msg.ts);
        this._setStreamChip(`Running ${msg.name}…`);
        this._setStatus('executing', `Running ${msg.name}…`);
        break;
      case 'token':
        this._appendStreamToken(msg.text);
        break;
      case 'reply_complete':
        this._finishStreamingReply(msg);
        if (this._rcVoiceReplyPending && msg.text) {
          this._rcVoiceReplyPending = false;
          this._speakRcReply(msg.text);
        }
        break;
      case 'agent_state':
        this._applyAgentState(msg.state, msg.mood);
        break;
      case 'approval_needed':
        this._showApprovalBanner(msg.id, msg.command);
        break;
      case 'approval_resolved':
        if (this.state.pendingApprovalId === msg.id) {
          this.state.pendingApprovalId = null;
          $('approval-banner').hidden = true;
        }
        break;
      case 'chat_reset':
        this._resetChatUi();
        break;
      case 'activity_cleared':
        this._clearActivityUi();
        break;
      case 'watchdog_alert':
        showToast(msg.message.replace(/\*\*/g, ''), 'warn');
        this._appendActivity('think', msg.message);
        break;
      case 'error':
        if (!this._stream) {
          this.state.busy = false;
          this._syncSend();
          this._setStatus('idle', 'Ready');
        }
        showToast(msg.message || 'Error', 'error');
        break;
      case 'pong':
        if (msg.t) {
          this.state.latencyMs = Math.max(1, Date.now() - msg.t);
          $('session-latency').textContent = `${this.state.latencyMs} ms`;
        }
        break;
      case 'replaced':
      case 'kicked':
        if (!this._unpairing) {
          showToast(msg.reason || 'Disconnected', 'warn');
        }
        break;
    }
  }

  _applyTransportLabel(tunnel, viaProxy) {
    const el = $('session-transport-label');
    if (!el) return;
    const isTryCf = window.location.hostname.endsWith('.trycloudflare.com');
    const tunRunning = Boolean(tunnel && tunnel.state === 'running');
    if (isTryCf || (tunRunning && viaProxy)) {
      const mode = tunnel && tunnel.mode === 'named' ? 'Named' : 'Quick';
      el.textContent = `Cloudflare Tunnel (${mode})`;
    } else if (viaProxy) {
      el.textContent = 'Reverse Proxy / Tunnel';
    } else {
      el.textContent = 'Direct LAN';
    }
  }

  _applyStateSync(sync) {
    this.state.host = sync.host || this.state.host;
    this.state.safetyCode = sync.safety_code || this.state.safetyCode;
    this.state.engineLabel = sync.engine_label || '';
    this.state.busy = Boolean(sync.busy);
    this._syncSend();

    $('remote-host-name').textContent = this.state.host;
    $('session-host-label').textContent = this.state.host;
    $('session-engine-label').textContent = this.state.engineLabel || 'Antigravity';
    $('safety-code-value').textContent = this.state.safetyCode;
    $('remote-safety-code').textContent = this.state.safetyCode;
    this.state.viaProxy = Boolean(sync.via_proxy);
    this._applyTransportLabel(sync.tunnel, this.state.viaProxy);

    if (sync.cwd) this._setCwd(sync.cwd);
    if (sync.telemetry) this._applyTelemetry(sync.telemetry);
    if (sync.config) this._applyConfig(sync.config);
    if (sync.live_catalog) this._applyLiveCatalog(sync.live_catalog);
    if (sync.live) this._applyLiveState(sync.live);
    if (Array.isArray(sync.experiences) || sync.learning_metrics) {
      this._applyExperiencesSync(sync.experiences || [], sync.learning_metrics || null);
    }
    if (sync.brain) {
      this._applyBrainSync(sync.brain);
    }
    this._applyAgentState(sync.status || 'idle', sync.mood || 'idle');

    // Restore chat history
    const feed = $('chat-feed');
    feed.innerHTML = '';
    const history = Array.isArray(sync.history) ? sync.history : [];
    if (history.length > 0) {
      $('chat-welcome').hidden = true;
      for (const turn of history) {
        if (turn.role === 'user') {
          this._appendUserBubble(turn.content || '');
        } else {
          this._appendFinishedReply(turn.content || '', '', '');
        }
      }
      this._scrollChatToBottom(true);
    } else {
      $('chat-welcome').hidden = false;
    }

    // Restore activity timeline
    this._clearActivityUi();
    for (const item of sync.activity || []) {
      this._appendActivity(item.kind, item.text, item.ts);
    }

    // Pending approval if any
    if (sync.pending_approvals && sync.pending_approvals.length > 0) {
      const p = sync.pending_approvals[0];
      this._showApprovalBanner(p.id, p.command);
    } else {
      $('approval-banner').hidden = true;
    }
  }

  _applyTelemetry(t) {
    if (!t) return;
    $('sys-hostname').textContent = t.hostname || 'Ubuntu Host';
    $('sys-sub').textContent = `${t.distro || 'Linux'}  ·  up ${t.uptime_str || '—'}`;

    const cores = Math.max(1, Number(t.cpu_cores) || 1);
    const load1 = Number(t.cpu_load_1m) || 0;
    this.gauges.cpu.setFraction(load1 / cores);
    $('val-cpu').textContent = String(t.cpu_load_1m ?? '—');
    $('det-cpu').textContent = `1-min load · ${cores} cores`;

    this.gauges.ram.setFraction((Number(t.ram_percent) || 0) / 100);
    $('val-ram').textContent = `${t.ram_used_gb ?? '—'} GB`;
    $('det-ram').textContent = `of ${t.ram_total_gb ?? '—'} GB`;

    this.gauges.disk.setFraction((Number(t.disk_percent) || 0) / 100);
    $('val-disk').textContent = `${t.disk_used_gb ?? '—'} GB`;
    $('det-disk').textContent = `of ${t.disk_total_gb ?? '—'} GB`;
  }

  _applyConfig(cfg) {
    if (!cfg) return;
    this.config = cfg;
    this._updatingSettings = true;
    try {
      const perms = cfg.permissions || {};
      const allOk = Boolean(perms.approve_all_system_permissions);

      const pill = $('btn-perm-pill');
      pill.classList.toggle('ok', allOk);
      pill.classList.toggle('review', !allOk);
      pill.innerHTML = `<span class="perm-dot"></span><span class="perm-label">${allOk ? 'Full access' : 'Review'}</span>`;

      $('sys-full-access').checked = allOk;
      $('set-master-switch').checked = allOk;

      const hero = $('settings-access-hero');
      hero.classList.toggle('hero-ok', allOk);
      hero.classList.toggle('hero-review', !allOk);
      $('settings-hero-title').textContent = allOk ? 'Full access is on' : 'Supervised mode';
      $('settings-hero-desc').textContent = allOk
        ? 'Tchiko runs commands, edits files and manages services on its own, without asking.'
        : 'Tchiko is limited to the capabilities below and follows the execution policy.';

      const caps = perms.capabilities || {};
      document.querySelectorAll('[data-cap]').forEach((el) => {
        el.checked = Boolean(caps[el.dataset.cap]);
      });

      $('set-tool-policy').value = perms.tool_execution_policy || 'always-proceed';
      $('set-file-access').value = perms.non_workspace_file_access || 'allow';
      $('set-net-access').value = perms.internet_access_policy || 'allow';
      $('set-sandbox').checked = Boolean(perms.terminal_sandbox);
      $('set-model').value = (cfg.agent && cfg.agent.model) || 'gemini-2.5-pro';

      const learn = cfg.learning || {};
      if ($('set-ask-ambiguous')) $('set-ask-ambiguous').checked = learn.ask_before_ambiguous !== false;
      if ($('set-auto-learn')) $('set-auto-learn').checked = learn.auto_learn_experiences !== false;
      if ($('set-auto-promote')) $('set-auto-promote').checked = learn.auto_promote_verified !== false;
      if ($('set-auto-rollback')) $('set-auto-rollback').checked = learn.auto_rollback_on_failure !== false;

      const gw = cfg.ghost_widget || {};
      const coat = gw.theme || 'phantom_cyan';
      this.avatars.mini.setCoat(coat);
      this.avatars.welcome.setCoat(coat);
      this.avatars.pair.setCoat(coat);

      document.querySelectorAll('.coat-btn').forEach((b) => {
        b.classList.toggle('selected', b.dataset.coat === coat);
      });

      const size = Number(gw.size) || 140;
      const opacity = Number(gw.opacity) || 0.96;
      $('set-size').value = String(size);
      $('set-size-val').textContent = `${size} px`;
      $('set-opacity').value = String(opacity);
      $('set-opacity-val').textContent = `${Math.round(opacity * 100)}%`;
      syncRangeFill($('set-size'));
      syncRangeFill($('set-opacity'));
      $('set-always-top').checked = Boolean(gw.always_on_top);
      $('set-bubble').checked = Boolean(gw.show_speech_bubble);

      const liveOn = Boolean((cfg.live_mode && cfg.live_mode.enabled) || (cfg.voice && cfg.voice.enabled));
      if ($('set-live-enabled')) $('set-live-enabled').checked = liveOn;
      const vc = cfg.voice || {};
      if ($('set-voice-backend') && vc.backend) $('set-voice-backend').value = vc.backend;
      const commandPath = (cfg.live_mode && cfg.live_mode.command_path) || 'current';
      if ($('set-live-command-path')) $('set-live-command-path').value = commandPath === 'noca' ? 'noca' : 'current';
      const speechPath = vc.speech_path || 'local';
      if ($('set-speech-path')) $('set-speech-path').value = speechPath === 'gemini' ? 'gemini' : 'local';
      if ($('set-voice-model') && vc.model) $('set-voice-model').value = vc.model;
      if ($('set-voice-preset') && vc.voice) $('set-voice-preset').value = vc.voice;
      if ($('set-voice-ack')) $('set-voice-ack').checked = vc.speak_acknowledgements !== false;
      if ($('set-voice-progress')) $('set-voice-progress').checked = vc.speak_progress !== false;
      if ($('set-voice-done')) $('set-voice-done').checked = vc.speak_completions !== false;
      if ($('set-voice-barge')) $('set-voice-barge').checked = vc.barge_in !== false;
      if ($('set-voice-wake')) $('set-voice-wake').checked = Boolean(vc.wake_word_only);
      const dc = cfg.desktop_control || {};
      if ($('set-vision-model') && dc.vision_model) $('set-vision-model').value = dc.vision_model;
      if ($('set-desktop-backend') && dc.backend) $('set-desktop-backend').value = dc.backend;
      if ($('set-desktop-atspi')) $('set-desktop-atspi').checked = Boolean(dc.use_atspi_invoke);
      if ($('set-vision-steps')) {
        const steps = Math.max(3, Math.min(25, Number(dc.max_steps) || 10));
        $('set-vision-steps').value = String(steps);
        if ($('set-vision-steps-val')) $('set-vision-steps-val').textContent = `${steps} steps`;
        syncRangeFill($('set-vision-steps'));
      }
      this._syncHostLiveChip(liveOn);
    } finally {
      this._updatingSettings = false;
    }
  }

  _applyAgentState(state, mood) {
    const labels = {
      idle: 'Ready',
      happy: 'Ready',
      thinking: 'Thinking…',
      executing: 'Working…',
      alert: 'Needs attention',
    };
    this._setStatus(state, labels[state] || state);
    if (mood) {
      this.avatars.mini.setMood(mood, ['thinking', 'executing'].includes(mood) ? 0 : 4);
      this.avatars.welcome.setMood(mood, ['thinking', 'executing'].includes(mood) ? 0 : 4);
    }
  }

  _setStatus(state, text) {
    const dot = $('header-status-dot');
    dot.className = `status-dot state-${state}`;
    $('header-status-text').textContent = text;
  }

  _setCwd(cwd) {
    this.state.cwd = cwd;
    $('composer-cwd').textContent = cwd;
  }

  // ── Chat rendering ─────────────────────────────────────────────────────────
  _hideWelcome() {
    $('chat-welcome').hidden = true;
    this.avatars.welcome?.stop();
  }

  _resetChatUi() {
    $('chat-feed').innerHTML = '';
    $('chat-welcome').hidden = false;
    this.avatars.welcome?.start();
    this._stream = null;
    this._pendingClarification = null;
    this._pendingExpEvents = [];
    this._switchView('chat');
    showToast('Started a fresh chat');
  }

  _appendUserBubble(text) {
    const row = document.createElement('div');
    row.className = 'msg-row user';
    const bubble = document.createElement('div');
    bubble.className = 'user-bubble';
    bubble.textContent = text;
    row.append(bubble);
    $('chat-feed').append(row);
    this._scrollChatToBottom(true);
  }

  _startStreamingReply(ts) {
    const wrap = document.createElement('div');
    wrap.className = 'msg-row assistant';

    const head = document.createElement('div');
    head.className = 'reply-head';
    head.innerHTML = `<span class="accent-dot">●</span> <strong>Tchiko</strong> <span class="reply-ts">${ts || ''}</span>`;

    const chip = document.createElement('div');
    chip.className = 'activity-chip';
    chip.innerHTML = '<span class="skydive-orb thinking" aria-hidden="true"></span><span class="chip-text">Thinking…</span><span class="skydive-shimmer" aria-hidden="true"></span>';

    const content = document.createElement('div');
    content.className = 'reply-content';

    const footer = document.createElement('div');
    footer.className = 'reply-footer';
    footer.hidden = true;

    wrap.append(head, chip, content, footer);
    $('chat-feed').append(wrap);
    this._scrollChatToBottom(true);

    this._stream = {
      raw: '',
      wrap,
      chip,
      chipText: chip.querySelector('.chip-text'),
      content,
      footer,
      flushTimer: null,
    };
  }

  _setStreamChip(text) {
    if (!this._stream || !this._stream.chipText) return;
    this._stream.chipText.textContent = String(text || '').replace(/\s+/g, ' ').slice(0, 140);
  }

  _appendStreamToken(tok) {
    if (!this._stream) this._startStreamingReply('');
    this._stream.raw += tok;
    if (!this._stream.flushTimer) {
      this._stream.flushTimer = setTimeout(() => {
        if (!this._stream) return;
        this._stream.flushTimer = null;
        renderMarkdownInto(this._stream.content, this._stream.raw, copyText);
        this._scrollChatToBottom(false);
      }, 45);
    }
  }

  _finishStreamingReply(msg) {
    const streamedClean = (this._stream && this._stream.raw ? this._stream.raw : '').trim();
    const hasClar = Boolean(this._pendingClarification);
    const full = (hasClar && this._stream ? streamedClean : (msg.text || streamedClean || '')).trim();
    const parts = [];
    if (msg.tools) parts.push(`${msg.tools} tool call${msg.tools === 1 ? '' : 's'}`);
    if (msg.elapsed_sec != null) {
      const s = Number(msg.elapsed_sec);
      parts.push(s < 60 ? `${s.toFixed(1)}s` : `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`);
    }
    const meta = parts.join('  ·  ');

    let targetWrap = null;
    let targetFooter = null;

    if (this._stream) {
      if (this._stream.flushTimer) clearTimeout(this._stream.flushTimer);
      this._stream.chip.remove();
      if (full || !hasClar) {
        renderMarkdownInto(this._stream.content, full || '(no reply)', copyText);
      } else {
        this._stream.content.innerHTML = '';
      }
      this._populateFooter(this._stream.footer, (msg.text || full), meta);
      targetWrap = this._stream.wrap;
      targetFooter = this._stream.footer;
      this._stream = null;
    } else {
      const built = this._appendFinishedReply(full, msg.ts || '', meta);
      targetWrap = built.wrap;
      targetFooter = built.footer;
    }

    if (targetWrap && this._pendingClarification) {
      const card = this._buildClarificationCard(this._pendingClarification);
      targetWrap.insertBefore(card, targetFooter);
      this._pendingClarification = null;
    }

    if (targetWrap && this._pendingExpEvents.length > 0) {
      for (const ev of this._pendingExpEvents) {
        targetWrap.insertBefore(this._buildExperienceBanner(ev), targetFooter);
      }
      this._pendingExpEvents = [];
    }

    this.state.busy = false;
    this._syncSend();
    if (msg.cwd) this._setCwd(msg.cwd);
    this._applyAgentState('idle', 'happy');
    this._scrollChatToBottom(false);
  }

  _appendFinishedReply(text, ts, meta) {
    const wrap = document.createElement('div');
    wrap.className = 'msg-row assistant';
    const head = document.createElement('div');
    head.className = 'reply-head';
    head.innerHTML = `<span class="accent-dot">●</span> <strong>Tchiko</strong> <span class="reply-ts">${ts}</span>`;
    const content = document.createElement('div');
    content.className = 'reply-content';
    renderMarkdownInto(content, text, copyText);
    const footer = document.createElement('div');
    footer.className = 'reply-footer';
    this._populateFooter(footer, text, meta);
    wrap.append(head, content, footer);
    $('chat-feed').append(wrap);
    return { wrap, footer };
  }

  _buildClarificationCard(payload) {
    const card = document.createElement('div');
    card.className = 'clarify-card';

    const head = document.createElement('div');
    head.className = 'clarify-head';
    const badge = document.createElement('span');
    badge.className = 'tl-badge ask';
    badge.textContent = 'CLARIFY';
    const title = document.createElement('strong');
    title.style.fontSize = '13px';
    title.textContent = payload.question || 'Quick question before I proceed';
    head.append(badge, title);
    card.append(head);

    const detail = payload.context || payload.reason;
    if (detail) {
      const reason = document.createElement('div');
      reason.className = 'dim';
      reason.style.fontSize = '12px';
      reason.textContent = detail;
      card.append(reason);
    }

    const options = Array.isArray(payload.options) ? payload.options.filter(Boolean) : [];
    if (options.length > 0) {
      const row = document.createElement('div');
      row.className = 'clarify-options';
      const buttons = [];
      for (const opt of options) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'option-chip';
        btn.textContent = opt;
        btn.addEventListener('click', () => {
          buttons.forEach((b) => { b.disabled = true; });
          this._submitClarificationReply(opt);
        });
        buttons.push(btn);
        row.append(btn);
      }
      card.append(row);
    }

    const hint = document.createElement('div');
    hint.className = 'dim';
    hint.style.fontSize = '11.5px';
    hint.textContent = 'Pick an option above or type your own details in the chat box.';
    card.append(hint);
    return card;
  }

  _buildExperienceBanner(payload) {
    const bar = document.createElement('div');
    bar.className = 'exp-banner';

    const left = document.createElement('div');
    left.className = 'exp-banner-left';

    const evKind = payload.event || payload.kind;
    const badge = document.createElement('span');
    badge.className = `exp-badge ${(payload.maturity || 'verified').toLowerCase()}`;
    badge.textContent = evKind === 'used' ? 'REUSED TOOL' : 'LEARNED TOOL';

    const txt = document.createElement('span');
    txt.style.fontSize = '12.5px';
    const label = payload.title || payload.name || payload.slug || 'Experience';
    txt.textContent =
      evKind === 'used'
        ? `Used learned Python Experience "${label}"`
        : `Distilled new Experience "${label}" (${payload.maturity || 'VERIFIED'})`;

    left.append(badge, txt);
    bar.append(left);

    if (payload.slug) {
      const inspectBtn = document.createElement('button');
      inspectBtn.type = 'button';
      inspectBtn.className = 'btn btn-sm';
      inspectBtn.textContent = 'Inspect';
      inspectBtn.addEventListener('click', () => {
        this.state.selectedExpSlug = payload.slug;
        this._switchView('experiences');
      });
      bar.append(inspectBtn);
    }
    return bar;
  }

  _populateFooter(footer, rawText, meta) {
    footer.hidden = false;
    footer.innerHTML = '';
    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'icon-btn';
    copyBtn.title = 'Copy reply';
    copyBtn.innerHTML = iconSvg('copy', 14);
    copyBtn.addEventListener('click', () => copyText(rawText, copyBtn));
    footer.append(copyBtn);
    if (meta) {
      const span = document.createElement('span');
      span.className = 'muted';
      span.textContent = meta;
      footer.append(span);
    }
  }

  _showApprovalBanner(id, command) {
    this.state.pendingApprovalId = id;
    $('approval-cmd').textContent = command;
    $('approval-banner').hidden = false;
    this._setStatus('alert', 'Waiting for approval');
    this._setStreamChip('Waiting for your approval…');
    this._switchView('chat');
  }

  _scrollChatToBottom(force) {
    const scroller = $('chat-scroll');
    const nearBottom = scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop < 120;
    if (force || nearBottom) {
      scroller.scrollTop = scroller.scrollHeight;
    }
  }

  // ── Adaptive Brain Dashboard ───────────────────────────────────────────────
  _initBrainPage() {
    if (!$('view-brain')) return;
    this.state.brainTab = 'overview';
    this.state.brainCat = 'all';
    this.state.brainQuery = '';
    this.state.brain = null;

    document.querySelectorAll('[data-brain-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this._switchBrainTab(btn.dataset.brainTab);
      });
    });

    $('btn-brain-sync')?.addEventListener('click', () => {
      this._send({ type: 'brain_consolidate' });
      showToast('Consolidating Adaptive Brain…');
    });

    $('btn-brain-refresh')?.addEventListener('click', () => {
      this._send({ type: 'brain_get' });
    });

    const submitTeach = () => {
      const inp = $('brain-teach-input');
      const fact = (inp?.value || '').trim();
      if (!fact) return;
      inp.value = '';
      this._send({ type: 'brain_teach', fact, category: 'preference' });
    };
    $('btn-brain-teach')?.addEventListener('click', submitTeach);
    $('brain-teach-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        submitTeach();
      }
    });

    $('brain-k-search')?.addEventListener('input', (e) => {
      this.state.brainQuery = (e.target.value || '').trim().toLowerCase();
      this._renderBrainKnowledge();
    });

    document.querySelectorAll('[data-brain-cat]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.state.brainCat = btn.dataset.brainCat || 'all';
        document.querySelectorAll('[data-brain-cat]').forEach((b) => {
          b.classList.toggle('active', b.dataset.brainCat === this.state.brainCat);
        });
        this._renderBrainKnowledge();
      });
    });
  }

  _switchBrainTab(tab) {
    const valid = ['overview', 'knowledge', 'profile', 'skills', 'experiences'];
    const target = valid.includes(tab) ? tab : 'overview';
    this.state.brainTab = target;
    document.querySelectorAll('[data-brain-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.brainTab === target);
    });
    for (const t of valid) {
      const el = $(`brain-panel-${t}`);
      if (el) el.hidden = t !== target;
    }
    if (target === 'experiences') {
      this._renderExperiencesPage();
    }
  }

  _applyBrainSync(brain) {
    this.state.brain = brain;
    this._renderBrainPage();
  }

  _renderBrainPage() {
    if (!$('view-brain') || !this.state.brain) return;
    const { metrics, skills } = this.state.brain;
    if (!metrics) return;
    const lvl = metrics.level_info || { level: 1, rank: 'Spark', xp: 0, next_xp: 60, next_rank: 'Observer' };
    const score = Number(metrics.adaptation_score || 0);
    const src = (metrics.stats && metrics.stats.sources) || {};

    if ($('brain-rank-badge')) {
      $('brain-rank-badge').textContent = `Lv.${lvl.level} · ${lvl.rank} · ${Math.round(score)}%`;
    }
    if ($('brain-sync-meta')) {
      const lastTs = (metrics.stats && metrics.stats.last_consolidated_at) || '';
      $('brain-sync-meta').textContent = lastTs
        ? `Last consolidated ${lastTs.slice(0, 19).replace('T', ' ')} UTC · Auto-sync every ${metrics.interval_min || 15}m`
        : 'Unified self-learning intelligence across chats, commands, memory, skills & experiences.';
    }
    if ($('brain-kpi-score')) $('brain-kpi-score').textContent = `${score.toFixed(1)}%`;
    if ($('brain-kpi-xp')) $('brain-kpi-xp').textContent = `${lvl.xp} / ${lvl.next_xp} XP → ${lvl.next_rank}`;
    if ($('brain-kpi-nodes')) $('brain-kpi-nodes').textContent = String(metrics.total_knowledge || 0);
    if ($('brain-kpi-pinned')) {
      $('brain-kpi-pinned').textContent = `${metrics.pinned_count || 0} pinned · ${metrics.total_applied || 0} recalls`;
    }
    const totalSig = Number(src.messages || 0) + Number(src.audit_commands || 0) + Number(src.mem0_facts || 0);
    if ($('brain-kpi-signals')) $('brain-kpi-signals').textContent = String(totalSig);
    if ($('brain-kpi-sources')) {
      $('brain-kpi-sources').textContent = `${metrics.active_sources || 0} / ${metrics.total_sources || 6} active sources`;
    }

    this._renderBrainCurveSvg(metrics.curve_points || []);
    this._renderBrainPillars(metrics.pillars || {});
    this._renderBrainRules((metrics.user_profile && metrics.user_profile.adaptation_rules) || []);
    this._renderBrainKnowledge();
    this._renderBrainProfile(metrics.user_profile || {}, metrics.system_profile || {});
    this._renderBrainSkills(skills || []);
  }

  _renderBrainCurveSvg(pts) {
    const host = $('brain-curve-svg');
    if (!host) return;
    if (!Array.isArray(pts) || pts.length < 2) {
      host.innerHTML = '<p class="dim" style="padding:18px 8px;text-align:center;">Tap "Consolidate Now" to plot your Adaptive Brain learning curve.</p>';
      return;
    }
    const w = 620, h = 156, pl = 34, pr = 36, pt = 14, pb = 22;
    const pw = w - pl - pr, ph = h - pt - pb;
    const maxK = Math.max(2, ...pts.map((p) => Number(p.knowledge_count || 0)));
    const n = pts.length;
    const xAt = (i) => pl + (pw * i) / Math.max(1, n - 1);
    const kPts = pts.map((p, i) => [xAt(i), pt + ph * (1 - Number(p.knowledge_count || 0) / maxK)]);
    const aPts = pts.map((p, i) => [xAt(i), pt + ph * (1 - Math.min(100, Math.max(0, Number(p.adaptation_score || 0))) / 100)]);
    const rPts = pts.map((p, i) => [xAt(i), pt + ph * (1 - Math.min(100, Math.max(0, Number(p.success_rate || 0))) / 100)]);
    const toD = (arr) => arr.map((c, i) => `${i === 0 ? 'M' : 'L'}${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');
    const areaD = `${toD(kPts)} L${kPts[kPts.length - 1][0].toFixed(1)},${(pt + ph).toFixed(1)} L${kPts[0][0].toFixed(1)},${(pt + ph).toFixed(1)} Z`;
    const lastK = kPts[kPts.length - 1];
    const lastA = aPts[aPts.length - 1];

    host.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="Adaptive Brain Learning Curve">
        <defs>
          <linearGradient id="brainFillGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="var(--accent)" stop-opacity="0.26"/>
            <stop offset="100%" stop-color="var(--accent)" stop-opacity="0.02"/>
          </linearGradient>
        </defs>
        <line x1="${pl}" y1="${pt}" x2="${pl + pw}" y2="${pt}" stroke="var(--border)" stroke-width="1"/>
        <line x1="${pl}" y1="${pt + ph * 0.5}" x2="${pl + pw}" y2="${pt + ph * 0.5}" stroke="var(--border)" stroke-width="1"/>
        <line x1="${pl}" y1="${pt + ph}" x2="${pl + pw}" y2="${pt + ph}" stroke="var(--border)" stroke-width="1"/>
        <text x="6" y="${pt + 4}" fill="var(--text-muted)" font-size="9">${maxK}</text>
        <text x="6" y="${pt + ph + 3}" fill="var(--text-muted)" font-size="9">0</text>
        <text x="${pl + pw + 5}" y="${pt + 4}" fill="#a78bfa" font-size="9">100%</text>
        <text x="${pl + pw + 5}" y="${pt + ph + 3}" fill="#a78bfa" font-size="9">0%</text>
        <path d="${areaD}" fill="url(#brainFillGrad)"/>
        <path d="${toD(rPts)}" fill="none" stroke="var(--success)" stroke-width="1.6" stroke-dasharray="4 3"/>
        <path d="${toD(kPts)}" fill="none" stroke="var(--accent)" stroke-width="2.2" stroke-linecap="round"/>
        <path d="${toD(aPts)}" fill="none" stroke="#a78bfa" stroke-width="2.4" stroke-linecap="round"/>
        <circle cx="${lastK[0].toFixed(1)}" cy="${lastK[1].toFixed(1)}" r="3.4" fill="var(--accent)"/>
        <circle cx="${lastA[0].toFixed(1)}" cy="${lastA[1].toFixed(1)}" r="3.4" fill="#a78bfa"/>
      </svg>`;
  }

  _renderBrainPillars(pillars) {
    const host = $('brain-pillars');
    if (!host) return;
    const rows = [
      ['user_habits', 'User Habits & Style', '#38bdf8'],
      ['command_fluency', 'Command & Log Fluency', '#34d399'],
      ['memory_depth', 'Memory & Recall Depth', '#a78bfa'],
      ['system_mastery', 'System & Host Mastery', '#60a5fa'],
      ['experiences', 'Learned Experiences', '#f59e0b'],
      ['skills_coverage', 'Skills & Runbooks', '#f472b6'],
    ];
    host.innerHTML = rows.map(([key, label, color]) => {
      const val = Math.round(Number(pillars[key] || 0));
      return `
        <div class="brain-pillar-row">
          <div class="brain-pillar-top"><span>${label}</span><span class="mono">${val}%</span></div>
          <div class="brain-pillar-track"><div class="brain-pillar-fill" style="width:${val}%;background:${color};"></div></div>
        </div>`;
    }).join('');
  }

  _renderBrainRules(rules) {
    const host = $('brain-rules');
    if (!host) return;
    if (!rules.length) {
      host.innerHTML = '<p class="dim">No adaptation directives yet — consolidate or teach Tchiko a preference.</p>';
      return;
    }
    host.innerHTML = '';
    for (const r of rules) {
      const item = document.createElement('div');
      item.className = 'brain-rule-item';
      item.textContent = `• ${r}`;
      host.append(item);
    }
  }

  _renderBrainKnowledge() {
    const host = $('brain-knowledge-list');
    if (!host || !this.state.brain) return;
    const items = (this.state.brain.knowledge || []).filter((it) => {
      if (this.state.brainCat !== 'all' && it.category !== this.state.brainCat) return false;
      if (this.state.brainQuery) {
        const hay = `${it.title} ${it.summary} ${it.source} ${(it.tags || []).join(' ')}`.toLowerCase();
        if (!hay.includes(this.state.brainQuery)) return false;
      }
      return true;
    });
    host.innerHTML = '';
    if (!items.length) {
      host.innerHTML = '<p class="dim" style="padding:12px;">No knowledge items match this filter.</p>';
      return;
    }
    for (const it of items) {
      const card = document.createElement('div');
      card.className = `card card-pad brain-k-card${it.enabled ? '' : ' muted'}`;
      const head = document.createElement('div');
      head.className = 'exp-detail-head';
      const title = document.createElement('strong');
      title.textContent = `${it.pinned ? '📌 ' : ''}${it.title}`;
      const badge = document.createElement('span');
      badge.className = 'exp-badge verified';
      badge.textContent = String(it.source || '').toUpperCase();
      head.append(title, badge);

      const desc = document.createElement('p');
      desc.className = 'pref-desc';
      desc.textContent = it.summary;

      const meta = document.createElement('div');
      meta.className = 'dim mono';
      meta.style.fontSize = '11px';
      meta.textContent = `${it.category} · ${Math.round((it.confidence || 0) * 100)}% conf · ${it.reinforcements || 1}x observed · ${it.applied_count || 0}x recalled`;

      const actions = document.createElement('div');
      actions.className = 'exp-actions-bar';
      const mkBtn = (label, onClick, cls = 'btn btn-sm') => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = cls;
        b.textContent = label;
        b.addEventListener('click', onClick);
        return b;
      };
      actions.append(
        mkBtn(it.pinned ? 'Unpin' : 'Pin', () => this._send({ type: 'brain_pin', id: it.id, pinned: !it.pinned })),
        mkBtn(it.enabled ? 'Disable' : 'Enable', () => this._send({ type: 'brain_toggle', id: it.id, enabled: !it.enabled })),
        mkBtn('To Skill', () => this._send({ type: 'brain_promote_skill', id: it.id })),
        mkBtn('Forget', () => this._send({ type: 'brain_delete', id: it.id }), 'btn btn-danger btn-sm'),
      );
      card.append(head, desc, meta, actions);
      host.append(card);
    }
  }

  _renderBrainProfile(up, sp) {
    const uHost = $('brain-profile-user');
    const sHost = $('brain-profile-sys');
    if (uHost) {
      const doms = (up.top_domains || []).map((d) => `${d.name} (${d.count})`).join(', ') || 'Learning…';
      const cmds = (up.favorite_commands || []).slice(0, 6).map((c) => `${c.name} (${c.count}x · ${c.success_rate}%)`).join(', ') || 'Learning…';
      const ws = (up.active_workspaces || []).slice(0, 3).map((w) => w.path).join(', ') || '—';
      uHost.innerHTML = '';
      for (const [k, v] of [
        ['Communication Style', `${up.communication_style || 'adaptive'} (avg ${up.avg_prompt_words || 0} words)`],
        ['Primary Domains', doms],
        ['Favorite Commands', cmds],
        ['Active Workspaces', ws],
      ]) {
        const p = document.createElement('p');
        p.className = 'pref-desc';
        p.innerHTML = `<strong>${k}:</strong> `;
        p.append(document.createTextNode(v));
        uHost.append(p);
      }
    }
    if (sHost) {
      sHost.innerHTML = '';
      for (const [k, v] of [
        ['Host & OS', `${sp.hostname || 'localhost'} · ${sp.distro || 'Linux'} (${sp.kernel || ''})`],
        ['Hardware', `${sp.cpu_cores || '?'} cores · ${sp.ram_total_gb || '?'} GB RAM · Disk ${sp.disk_percent || '?'}%`],
        ['Shell & Desktop', `${sp.shell || 'bash'} · ${sp.desktop || 'headless'} (${sp.session_type || ''})`],
        ['Toolchains', (sp.toolchains || []).join(', ') || '—'],
      ]) {
        const p = document.createElement('p');
        p.className = 'pref-desc';
        p.innerHTML = `<strong>${k}:</strong> `;
        p.append(document.createTextNode(v));
        sHost.append(p);
      }
    }
  }

  _renderBrainSkills(skills) {
    const host = $('brain-skills-list');
    if (!host) return;
    host.innerHTML = '';
    if (!skills.length) {
      host.innerHTML = '<p class="dim" style="padding:12px;">No skills found in skills/.</p>';
      return;
    }
    for (const s of skills) {
      const card = document.createElement('div');
      card.className = 'card card-pad brain-k-card';
      const h = document.createElement('div');
      h.className = 'exp-detail-head';
      const t = document.createElement('strong');
      t.textContent = s.name;
      const b = document.createElement('span');
      b.className = 'exp-badge hardened';
      b.textContent = `${s.matches || 0}x matched`;
      h.append(t, b);
      const d = document.createElement('p');
      d.className = 'pref-desc';
      d.textContent = s.description || '';
      const tr = document.createElement('div');
      tr.className = 'dim mono';
      tr.style.fontSize = '11px';
      tr.textContent = `Triggers: ${(s.triggers || []).join(', ')}`;
      card.append(h, d, tr);
      host.append(card);
    }
  }

  // ── Experiences & Learning Dashboard (sub-tab under Brain) ─────────────────
  _initExperiencesPage() {
    if (!$('brain-panel-experiences')) return;

    $('btn-exp-learn').addEventListener('click', () => {
      this._send({ type: 'experience_learn' });
      showToast('Distilling Python Experience from last task…');
    });

    $('btn-exp-refresh').addEventListener('click', () => {
      this._send({ type: 'experiences_list' });
    });

    $('exp-search').addEventListener('input', (e) => {
      this.state.expQuery = e.target.value.trim().toLowerCase();
      this._renderExperiencesList();
    });

    document.querySelectorAll('[data-exp-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.state.expFilter = btn.dataset.expFilter;
        document.querySelectorAll('[data-exp-filter]').forEach((b) => {
          b.classList.toggle('active', b.dataset.expFilter === this.state.expFilter);
        });
        this._renderExperiencesList();
      });
    });

    $('btn-exp-run').addEventListener('click', () => {
      const slug = this.state.selectedExpSlug;
      if (!slug) return;
      this._send({ type: 'experience_run', slug, dry_run: false });
      showToast(`Running ${slug}…`);
    });

    $('btn-exp-dry').addEventListener('click', () => {
      const slug = this.state.selectedExpSlug;
      if (!slug) return;
      this._send({ type: 'experience_test', slug, dry_run: true });
      showToast(`Dry-running ${slug}…`);
    });

    $('btn-exp-approve').addEventListener('click', () => {
      const slug = this.state.selectedExpSlug;
      if (slug) this._send({ type: 'experience_approve', slug });
    });

    $('btn-exp-toggle').addEventListener('click', () => {
      const exp = this._getSelectedExperience();
      if (!exp) return;
      this._send({ type: 'experience_toggle', slug: exp.slug, enabled: !exp.enabled });
    });

    $('btn-exp-rollback').addEventListener('click', () => {
      const slug = this.state.selectedExpSlug;
      if (slug) this._send({ type: 'experience_rollback', slug });
    });

    $('btn-exp-delete').addEventListener('click', () => {
      const slug = this.state.selectedExpSlug;
      if (!slug) return;
      this._send({ type: 'experience_delete', slug });
    });

    $('btn-exp-copy').addEventListener('click', () => {
      const exp = this._getSelectedExperience();
      if (exp && exp.code) {
        copyText(exp.code, $('btn-exp-copy'));
      }
    });
  }

  _applyExperiencesSync(experiences, metrics) {
    this.state.experiences = Array.isArray(experiences) ? experiences : [];
    if (metrics) this.state.learningMetrics = metrics;

    let selectionChanged = false;
    if (
      this.state.selectedExpSlug &&
      !this.state.experiences.some((e) => e.slug === this.state.selectedExpSlug)
    ) {
      this.state.selectedExpSlug = '';
      selectionChanged = true;
    }
    if (!this.state.selectedExpSlug && this.state.experiences.length > 0) {
      this.state.selectedExpSlug = this.state.experiences[0].slug;
      selectionChanged = true;
    }
    if (selectionChanged) {
      const box = $('exp-run-output');
      if (box) box.hidden = true;
    }
    this._renderExperiencesPage();
  }

  _getSelectedExperience() {
    return this.state.experiences.find((e) => e.slug === this.state.selectedExpSlug) || null;
  }

  _renderExperiencesPage() {
    if (!$('brain-panel-experiences')) return;
    const m = this.state.learningMetrics || {};
    const bm = m.by_maturity || {};
    const total = m.total ?? this.state.experiences.length;
    const hardened = bm.HARDENED ?? 0;
    const verified = bm.VERIFIED ?? 0;
    const draft = bm.DRAFT ?? 0;
    const runs = m.total_runs ?? 0;
    const recoveries = m.total_recoveries ?? 0;
    const rate = Math.max(0, Math.min(1, Number(m.overall_success_rate ?? (total > 0 ? 1 : 0))));

    $('exp-kpi-total').textContent = String(total);
    $('exp-kpi-breakdown').textContent = `${hardened} hardened · ${verified} verified · ${draft} draft`;
    $('exp-kpi-runs').textContent = String(runs);
    $('exp-kpi-recoveries').textContent = `${recoveries} self-recoveries`;

    $('exp-kpi-rate').textContent = `${Math.round(rate * 100)}%`;
    if (this.gauges.expRate) this.gauges.expRate.setFraction(rate);

    this._renderLearningCurveSvg(m.curve_points || []);
    this._renderExperiencesList();
    this._renderExperienceInspector();
  }

  _renderLearningCurveSvg(points) {
    const host = $('exp-curve-svg');
    if (!host) return;
    const W = 680;
    const H = 150;
    const padL = 34;
    const padR = 34;
    const padT = 14;
    const padB = 22;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const pts = Array.isArray(points) && points.length > 0
      ? points
      : [{ label: 'Now', cumulative: this.state.experiences.length, success_rate: 1.0 }];
    const series = pts.length === 1 ? [pts[0], { ...pts[0], label: 'Now' }] : pts;

    const toolVal = (p) => Number(p.cumulative ?? p.tools ?? 0);
    const maxTools = Math.max(4, ...series.map(toolVal));
    const xAt = (i) => padL + (plotW * i) / Math.max(1, series.length - 1);
    const yTool = (t) => padT + plotH * (1 - Math.max(0, Number(t) || 0) / maxTools);
    const yRate = (r) => padT + plotH * (1 - Math.max(0, Math.min(1, Number(r) ?? 1)));

    const toolCoords = series.map((p, i) => [xAt(i), yTool(toolVal(p))]);
    const rateCoords = series.map((p, i) => [xAt(i), yRate(p.success_rate)]);

    const toolLine = toolCoords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
    const toolArea = `${padL},${padT + plotH} ${toolLine} ${xAt(series.length - 1).toFixed(1)},${padT + plotH}`;
    const rateLine = rateCoords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');

    const gridLines = [0, 0.25, 0.5, 0.75, 1]
      .map((f) => {
        const y = (padT + plotH * (1 - f)).toFixed(1);
        const pct = Math.round(f * 100);
        return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="rgba(255,255,255,0.06)" stroke-width="1"/>
                <text x="${W - padR + 5}" y="${Number(y) + 3}" fill="#6e7681" font-size="9" font-family="monospace">${pct}%</text>`;
      })
      .join('');

    const toolDots = toolCoords
      .map(([x, y]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.8" fill="#f43f5e"/>`)
      .join('');
    const rateDots = rateCoords
      .map(([x, y]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.8" fill="#10b981"/>`)
      .join('');

    const step = Math.max(1, Math.floor(series.length / 6));
    const xLabels = series
      .map((p, i) => {
        if (i !== 0 && i !== series.length - 1 && i % step !== 0) return '';
        const x = xAt(i).toFixed(1);
        const lbl = String(p.label || '').slice(0, 12).replace(/[<>&]/g, '');
        return `<text x="${x}" y="${H - 6}" text-anchor="middle" fill="#687086" font-size="9" font-family="monospace">${lbl}</text>`;
      })
      .join('');

    host.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="Learning curve chart">
        <defs>
          <linearGradient id="expToolFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#f43f5e" stop-opacity="0.28"/>
            <stop offset="100%" stop-color="#f43f5e" stop-opacity="0.01"/>
          </linearGradient>
        </defs>
        ${gridLines}
        <text x="${padL - 6}" y="${padT + 4}" text-anchor="end" fill="#687086" font-size="9" font-family="monospace">${maxTools}</text>
        <text x="${padL - 6}" y="${padT + plotH + 3}" text-anchor="end" fill="#687086" font-size="9" font-family="monospace">0</text>
        <polygon points="${toolArea}" fill="url(#expToolFill)"/>
        <polyline points="${toolLine}" fill="none" stroke="#f43f5e" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        <polyline points="${rateLine}" fill="none" stroke="#10b981" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        ${toolDots}
        ${rateDots}
        ${xLabels}
      </svg>
    `;
  }

  _renderExperiencesList() {
    const list = $('exp-list');
    if (!list) return;
    list.innerHTML = '';

    const q = this.state.expQuery;
    const filt = this.state.expFilter;

    const filtered = this.state.experiences.filter((exp) => {
      if (filt !== 'ALL' && exp.maturity !== filt) return false;
      if (q) {
        const hay = `${exp.slug} ${exp.title || ''} ${exp.description || ''} ${exp.category || ''} ${(exp.triggers || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'timeline-empty';
      empty.textContent = 'No Experiences match this filter.';
      list.append(empty);
      return;
    }

    for (const exp of filtered) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `exp-item ${exp.slug === this.state.selectedExpSlug ? 'selected' : ''}`;

      const top = document.createElement('div');
      top.className = 'exp-item-top';

      const title = document.createElement('span');
      title.className = 'exp-item-title';
      title.textContent = exp.title || exp.name || exp.slug;

      const badge = document.createElement('span');
      badge.className = `exp-badge ${(exp.maturity || 'draft').toLowerCase()}`;
      badge.textContent = exp.maturity || 'DRAFT';

      top.append(title, badge);

      const sub = document.createElement('span');
      sub.className = 'exp-item-sub';
      const runs = Number(exp.stats && exp.stats.runs) || 0;
      const ok = Number(exp.stats && exp.stats.successes) || 0;
      const pct = runs > 0 ? Math.round((ok / runs) * 100) : 100;
      sub.textContent = `${exp.slug} · v${exp.version || 1} · ${runs} runs (${pct}%)${exp.enabled === false ? ' · disabled' : ''}`;

      btn.append(top, sub);
      btn.addEventListener('click', () => {
        this.state.selectedExpSlug = exp.slug;
        this._renderExperiencesList();
        this._renderExperienceInspector();
        $('exp-run-output').hidden = true;
        if (window.matchMedia('(max-width: 767px)').matches) {
          document.querySelector('.exp-inspector-col')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      });
      list.append(btn);
    }
  }

  _renderExperienceInspector() {
    const exp = this._getSelectedExperience();
    const hasExp = Boolean(exp);

    for (const id of ['btn-exp-run', 'btn-exp-dry', 'btn-exp-approve', 'btn-exp-toggle', 'btn-exp-rollback', 'btn-exp-delete', 'btn-exp-copy']) {
      if ($(id)) $(id).disabled = !hasExp;
    }

    if (!exp) {
      $('exp-insp-title').textContent = 'Select an Experience';
      $('exp-insp-badge').textContent = '';
      $('exp-insp-badge').className = 'exp-badge';
      $('exp-insp-desc').textContent = 'Pick a learned Python tool to inspect its script, runs, and evolution.';
      $('exp-insp-meta').textContent = '';
      $('exp-code-path').textContent = 'PYTHON SCRIPT · tool.py';
      $('exp-code-view').textContent = '';
      $('exp-history-list').textContent = 'No executions recorded yet.';
      return;
    }

    const st = exp.stats || {};
    const runs = Number(st.runs) || 0;
    const ok = Number(st.successes) || 0;
    const pct = runs > 0 ? Math.round((ok / runs) * 100) : 100;

    $('exp-insp-title').textContent = exp.title || exp.name || exp.slug;
    const badge = $('exp-insp-badge');
    badge.textContent = exp.maturity || 'DRAFT';
    badge.className = `exp-badge ${(exp.maturity || 'draft').toLowerCase()}`;
    $('exp-insp-desc').textContent = exp.description || '';
    $('exp-insp-meta').textContent = [
      `slug: ${exp.slug}   ·   v${exp.version || 1}   ·   category: ${exp.category || 'general'}   ·   risk: ${exp.risk_tier || 'SAFE_READONLY'}`,
      `runs: ${runs} (${pct}% ok)   ·   enabled: ${exp.enabled !== false ? 'yes' : 'no'}   ·   triggers: ${(exp.triggers || []).join(', ') || '—'}`,
    ].join('\n');

    $('btn-exp-toggle').textContent = exp.enabled === false ? 'Enable' : 'Disable';
    $('btn-exp-approve').disabled = exp.maturity === 'HARDENED';
    $('btn-exp-rollback').disabled = !(Array.isArray(exp.versions) && exp.versions.length > 0);

    $('exp-code-path').textContent = `experiences/${exp.slug}/tool.py`;
    $('exp-code-view').textContent = exp.code || '# Script source unavailable';

    const hist = Array.isArray(exp.history) ? exp.history : [];
    const vers = Array.isArray(exp.versions) ? exp.versions : [];
    const lines = [];
    if (vers.length > 0) {
      lines.push(`Archived versions: ${vers.map((v) => `v${v}`).join(', ')}`);
    }
    if (hist.length === 0) {
      lines.push('No executions recorded yet. Click Run or Dry-Run to verify.');
    } else {
      for (const h of hist.slice(-8).reverse()) {
        const rawTs = h.ts;
        const ts =
          typeof rawTs === 'number' && rawTs > 0
            ? new Date(rawTs * 1000).toISOString().replace('T', ' ').slice(0, 19)
            : String(rawTs || '').replace('T', ' ').slice(0, 19);
        const icon = h.ok ? 'OK' : 'ERR';
        const dur = h.duration_ms != null ? ` ${h.duration_ms}ms` : '';
        lines.push(`${ts}  [${icon}]${dur}  ${String(h.summary || '').replace(/\s+/g, ' ').slice(0, 120)}`);
      }
    }
    $('exp-history-list').textContent = lines.join('\n');
  }

  _showExperienceResult(msg) {
    if (msg.slug) this.state.selectedExpSlug = msg.slug;
    const box = $('exp-run-output');
    if (box) {
      box.hidden = false;
      const mode = msg.dry_run ? 'DRY-RUN' : 'EXECUTION';
      const dur = msg.duration_ms != null ? ` · ${msg.duration_ms}ms` : '';
      $('exp-run-output-title').textContent = `${mode} · ${msg.ok ? 'SUCCESS' : 'FAILED'}${dur} · ${msg.title || msg.slug || ''}`;
      $('exp-run-output-body').textContent = msg.output || '(no output)';
    }
    showToast(msg.title || (msg.ok ? 'Experience succeeded' : 'Experience failed'), msg.ok ? 'success' : 'warn');
  }

  // ── Activity timeline ──────────────────────────────────────────────────────
  _clearActivityUi() {
    $('activity-list').innerHTML = '';
    this._applyActivityFilter();
  }

  _applyActivityFilter() {
    const list = $('activity-list');
    const empty = $('activity-empty');
    if (!list || !empty) return;
    const filt = this.state.activityFilter || 'all';
    let visible = 0;
    for (const row of list.children) {
      const show = filt === 'all' || row.dataset.filterGroup === filt;
      row.hidden = !show;
      if (show) visible += 1;
    }
    empty.hidden = visible > 0;
  }

  _appendActivity(kind, text, ts) {
    const row = document.createElement('div');
    row.className = 'timeline-row';

    const k = String(kind || 'think').toLowerCase();
    const isAction = ['tool', 'recover', 'rollback', 'verify', 'learn', 'experience'].includes(k);
    row.dataset.filterGroup = isAction ? 'tool' : 'think';

    const meta = document.createElement('div');
    meta.className = 'tl-meta';

    const badgeMap = {
      tool: ['tool', 'TOOL'],
      recover: ['recover', 'RECOVER'],
      rollback: ['recover', 'ROLLBACK'],
      verify: ['verify', 'VERIFY'],
      learn: ['learn', 'LEARN'],
      experience: ['learn', 'EXP'],
      ask_user: ['ask', 'ASK'],
      ask: ['ask', 'ASK'],
      think: ['', 'THINK'],
    };
    const [cls, lbl] = badgeMap[k] || ['', k.toUpperCase().slice(0, 8)];

    const badge = document.createElement('span');
    badge.className = `tl-badge ${cls}`;
    badge.textContent = lbl;

    const timeEl = document.createElement('span');
    timeEl.className = 'tl-time mono';
    timeEl.textContent = ts || new Date().toTimeString().slice(0, 8);

    meta.append(badge, timeEl);

    const body = document.createElement('span');
    body.className = ['tool', 'recover', 'rollback'].includes(k) ? 'tl-body mono' : 'tl-body dim';
    body.textContent = text;

    row.append(meta, body);
    const list = $('activity-list');
    list.append(row);
    while (list.children.length > 300) list.firstElementChild.remove();
    this._applyActivityFilter();
  }

  _initLiveMode() {
    const liveFace = $('live-boopface');
    if (liveFace) {
      this.avatars.live = new BoopFaceAvatar(liveFace, { size: 92, coat: 'phantom_cyan' });
    }
    this._liveRecorder = new HoldToTalkRecorder({
      onLevel: (level) => {
        const view = $('view-live');
        if (view) view.style.setProperty('--live-level', String(level || 0));
      },
      onError: (msg) => showToast(msg || 'Microphone permission denied.', 'error'),
    });
    this._liveTts = new LiveTtsPlayer({
      onSpeakingChange: (speaking) => {
        this._setLiveViewClass('is-speaking', speaking);
        if (speaking) this._setLiveStatus('speaking', 'Speaking…');
        else if (!this._liveHoldActive) this._restoreLiveStatusFromSnap();
      },
    });

    const ptt = $('btn-live-ptt');
    if (ptt) {
      const start = (ev) => {
        ev.preventDefault();
        try { ptt.setPointerCapture(ev.pointerId); } catch {}
        this._startLiveHold();
      };
      const end = (ev) => {
        ev.preventDefault();
        this._finishLiveHold();
      };
      ptt.addEventListener('pointerdown', start);
      ptt.addEventListener('pointerup', end);
      ptt.addEventListener('pointercancel', () => this._cancelLiveHold());
      ptt.addEventListener('lostpointercapture', () => {
        if (this._liveHoldActive) this._finishLiveHold();
      });
    }

    $('btn-live-host-toggle')?.addEventListener('click', () => {
      const want = !Boolean(this._liveSnap && this._liveSnap.active);
      this._send({ type: 'live_mode_toggle', enabled: want });
    });
    $('btn-live-audio-toggle')?.addEventListener('click', () => this._toggleLiveAudioMute());
    $('btn-live-stop')?.addEventListener('click', () => {
      this._liveTts?.stop();
      this._send({ type: 'live_stop_control' });
    });
    $('btn-live-screen-toggle')?.addEventListener('click', () => this._toggleLiveScreen());
    $('btn-live-screen-refresh')?.addEventListener('click', () => {
      this._send({ type: 'live_screen_snapshot', allow_portal: false });
    });
    $('btn-live-arm-vision')?.addEventListener('click', () => {
      this._send({ type: 'live_vision_arm', enabled: true });
    });
    $('btn-live-ask-screen')?.addEventListener('click', () => {
      this._send({ type: 'prompt', text: 'look at my screen' });
    });
    $('btn-live-type-toggle')?.addEventListener('click', () => {
      const bar = $('live-key-bar');
      const btn = $('btn-live-type-toggle');
      if (!bar || !btn) return;
      const open = bar.hidden;
      bar.hidden = !open;
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    document.querySelectorAll('[data-live-ptr]').forEach((btn) => {
      btn.addEventListener('click', () => {
        this._livePtrMode = btn.dataset.livePtr || 'click';
        document.querySelectorAll('[data-live-ptr]').forEach((b) => {
          b.classList.toggle('active', b === btn);
        });
      });
    });
    document.querySelectorAll('[data-live-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const keys = String(btn.dataset.liveKey || '');
        const action = keys.includes('+') ? 'hotkey' : 'key';
        this._send({ type: 'live_screen_input', input: { action, keys } });
      });
    });
    $('live-type-form')?.addEventListener('submit', (ev) => {
      ev.preventDefault();
      const input = $('live-type-input');
      const text = (input?.value || '').trim();
      if (!text) return;
      input.value = '';
      this._send({ type: 'live_screen_input', input: { action: 'type', text, press_enter: true } });
    });
    $('live-screen-viewport')?.addEventListener('click', (ev) => this._onLiveScreenTap(ev));
  }

  _bindLiveSettings() {
    const sendLivePatch = () => {
      if (this._updatingSettings) return;
      this._send({
        type: 'update_config',
        patch: {
          live_mode: {
            enabled: Boolean($('set-live-enabled')?.checked),
            command_path: $('set-live-command-path')?.value || 'current',
          },
          voice: {
            enabled: Boolean($('set-live-enabled')?.checked),
            backend: $('set-voice-backend')?.value,
            speech_path: $('set-speech-path')?.value || 'local',
            model: $('set-voice-model')?.value,
            voice: $('set-voice-preset')?.value,
            speak_acknowledgements: Boolean($('set-voice-ack')?.checked),
            speak_progress: Boolean($('set-voice-progress')?.checked),
            speak_completions: Boolean($('set-voice-done')?.checked),
            barge_in: Boolean($('set-voice-barge')?.checked),
            wake_word_only: Boolean($('set-voice-wake')?.checked),
          },
          desktop_control: {
            vision_model: $('set-vision-model')?.value,
            backend: $('set-desktop-backend')?.value,
            use_atspi_invoke: Boolean($('set-desktop-atspi')?.checked),
            max_steps: Number($('set-vision-steps')?.value) || 10,
          },
        },
      });
    };
    for (const id of [
      'set-live-enabled', 'set-live-command-path', 'set-speech-path', 'set-voice-backend', 'set-voice-model', 'set-voice-preset',
      'set-voice-ack', 'set-voice-progress', 'set-voice-done', 'set-voice-barge', 'set-voice-wake',
      'set-vision-model', 'set-desktop-backend', 'set-desktop-atspi',
    ]) {
      $(id)?.addEventListener('change', sendLivePatch);
    }
    $('set-vision-steps')?.addEventListener('input', () => {
      const steps = Number($('set-vision-steps').value) || 10;
      if ($('set-vision-steps-val')) $('set-vision-steps-val').textContent = `${steps} steps`;
      syncRangeFill($('set-vision-steps'));
    });
    $('set-vision-steps')?.addEventListener('change', sendLivePatch);
    $('btn-set-test-voice')?.addEventListener('click', () => {
      this._liveTts?.unlock();
      this._send({ type: 'live_test_voice', speak_on_host: false });
    });
  }

  _applyLiveCatalog(catalog) {
    this._liveCatalog = catalog || {};
    const fill = this._fillSelect;
    if (typeof fill !== 'function') return;
    const voices = Array.isArray(catalog.voice_choices) ? catalog.voice_choices : [];
    const models = Array.isArray(catalog.voice_models) ? catalog.voice_models.map((m) => [m, m]) : [];
    const vision = Array.isArray(catalog.vision_models) ? catalog.vision_models.map((m) => [m, m]) : [];
    const backends = Array.isArray(catalog.desktop_backends) ? catalog.desktop_backends : [];
    if (voices.length) fill('set-voice-preset', voices);
    if (models.length) fill('set-voice-model', models);
    if (vision.length) fill('set-vision-model', vision);
    if (backends.length) fill('set-desktop-backend', backends);
    if (this.config) this._applyConfig(this.config);
  }

  _applyLiveState(live) {
    this._liveSnap = live || {};
    const active = Boolean(live.active);
    this._syncHostLiveChip(active);
    const navDot = $('nav-live-dot');
    if (navDot) navDot.hidden = !active;
    const stopBtn = $('btn-live-stop');
    if (stopBtn) stopBtn.hidden = !(live.controlling || live.state === 'speaking' || this._liveTts?.isSpeaking);
    if (this.state.view === 'live' && !this._liveHoldActive && !this._liveTts?.isSpeaking) {
      this._setLiveStatus(live.state || (active ? 'listening' : 'ready'), live.detail || (active ? 'Live Mode ready' : 'Ready'));
    }
    if (live.vision_active && this._liveScreenOn) {
      const empty = $('live-screen-empty-text');
      if (empty && $('live-screen-img')?.hidden) empty.textContent = 'Waiting for live desktop frame…';
    }
  }

  _syncHostLiveChip(active) {
    const btn = $('btn-live-host-toggle');
    if (!btn) return;
    btn.classList.toggle('active', Boolean(active));
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  }

  _setLiveStatus(state, detail) {
    const pill = $('live-status-pill');
    const label = $('live-status-label');
    if (pill) {
      pill.className = `live-status-pill state-${state || 'ready'}`;
    }
    if (label) label.textContent = detail || 'Ready';
  }

  _restoreLiveStatusFromSnap() {
    const live = this._liveSnap || {};
    this._setLiveStatus(live.state || 'ready', live.detail || 'Ready');
  }

  _setLiveViewClass(cls, on) {
    $('view-live')?.classList.toggle(cls, Boolean(on));
  }

  _setLiveCaption(which, text) {
    const user = $('live-user-transcript');
    const assistant = $('live-assistant-caption');
    const clean = String(text || '').trim();
    if (which === 'user' && user) {
      user.hidden = !clean;
      user.textContent = clean;
    }
    if (which === 'assistant' && assistant) {
      assistant.hidden = !clean;
      assistant.textContent = clean;
    }
  }

  _enterLiveView() {
    this.avatars.live?.start();
    this._liveTts?.unlock();
    if (this._liveSnap) this._applyLiveState(this._liveSnap);
    else this._setLiveStatus('ready', 'Ready');
    if (this._liveScreenOn) this._send({ type: 'live_screen_subscribe', fps: 4 });
  }

  _leaveLiveView() {
    this._cancelLiveHold();
    this.avatars.live?.stop();
    if (this._liveScreenOn) this._send({ type: 'live_screen_unsubscribe' });
  }

  _teardownLiveSession() {
    this._cancelLiveHold();
    this._liveRecorder?.release();
    this._liveTts?.stop();
    this._liveScreenOn = false;
    this.avatars.live?.stop();
  }

  async _startLiveHold() {
    if (this._liveHoldActive) return;
    this._liveTts?.unlock();
    this._liveTts?.stop();
    this._send({ type: 'live_tts_interrupt' });
    const result = await this._liveRecorder.startHold();
    if (!result || !result.started) return;
    this._liveHoldActive = true;
    this._setLiveViewClass('is-recording', true);
    this._setLiveStatus('recording', 'Listening…');
    const hint = $('live-ptt-hint');
    if (hint) hint.textContent = 'Release to send';
    const timer = $('live-ptt-timer');
    if (timer) {
      timer.hidden = false;
      timer.textContent = '0:00';
    }
    const started = Date.now();
    if (this._liveHoldTimer) clearInterval(this._liveHoldTimer);
    this._liveHoldTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - started) / 1000);
      if (timer) timer.textContent = `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
    }, 250);
  }

  _cancelLiveHold() {
    this._liveHoldActive = false;
    this._liveRecorder?.cancelHold();
    this._clearLiveHoldUi();
  }

  _finishLiveHold() {
    if (!this._liveHoldActive) return;
    this._liveHoldActive = false;
    const captured = this._liveRecorder.stopHold();
    this._clearLiveHoldUi();
    if (!captured || (!captured.wavB64 && !captured.fallbackTranscript)) {
      this._setLiveStatus('ready', "Didn't catch that — hold center while talking");
      return;
    }
    this._liveUtteranceSeq += 1;
    const uid = `rc-${this._liveUtteranceSeq}`;
    this._setLiveStatus('thinking', 'Transcribing…');
    this._setLiveViewClass('is-thinking', true);
    this._send({
      type: 'live_voice_utterance',
      utterance_id: uid,
      wav_b64: captured.wavB64 || '',
      client_transcript: captured.fallbackTranscript || '',
      speak_on_host: false,
    });
  }

  _clearLiveHoldUi() {
    this._setLiveViewClass('is-recording', false);
    if (this._liveHoldTimer) {
      clearInterval(this._liveHoldTimer);
      this._liveHoldTimer = null;
    }
    const timer = $('live-ptt-timer');
    if (timer) timer.hidden = true;
    const hint = $('live-ptt-hint');
    if (hint) hint.textContent = 'Press and hold center to talk · Release to send';
    const view = $('view-live');
    if (view) view.style.setProperty('--live-level', '0');
  }

  _onLiveVoiceStage(msg) {
    const stage = String(msg.stage || '');
    const detail = String(msg.detail || stage || 'Ready');
    this._setLiveViewClass('is-thinking', stage === 'thinking' || stage === 'transcribing');
    this._setLiveStatus(stage || 'ready', detail);
    if (stage === 'empty' || stage === 'idle' || stage === 'busy') {
      this._setLiveViewClass('is-thinking', false);
    }
  }

  _onLiveVoiceTranscript(msg) {
    this._setLiveCaption('user', msg.text || '');
  }

  _onLiveTtsChunk(msg) {
    this._setLiveCaption('assistant', msg.text || '');
    this._liveTts?.enqueue({ wavB64: msg.wav_b64 || '', text: msg.text || '' });
  }

  _onLiveTtsDone(msg) {
    if (msg.text) this._setLiveCaption('assistant', msg.text);
    this._setLiveViewClass('is-thinking', false);
  }

  _toggleLiveAudioMute() {
    if (!this._liveTts) return;
    this._liveTts.muted = !this._liveTts.muted;
    if (this._liveTts.muted) this._liveTts.stop();
    const btn = $('btn-live-audio-toggle');
    const lbl = $('live-audio-lbl');
    const on = !this._liveTts.muted;
    btn?.classList.toggle('active', on);
    btn?.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (lbl) lbl.textContent = on ? 'Voice' : 'Muted';
  }

  _toggleLiveScreen() {
    this._liveScreenOn = !this._liveScreenOn;
    const btn = $('btn-live-screen-toggle');
    const card = $('live-screen-card');
    btn?.classList.toggle('active', this._liveScreenOn);
    btn?.setAttribute('aria-pressed', this._liveScreenOn ? 'true' : 'false');
    if (card) card.hidden = !this._liveScreenOn;
    $('view-live')?.classList.toggle('has-screen', this._liveScreenOn);
    if (this._liveScreenOn) {
      this._send({ type: 'live_screen_subscribe', fps: 4 });
    } else {
      this._send({ type: 'live_screen_unsubscribe' });
    }
  }

  _onLiveScreenFrame(msg) {
    const img = $('live-screen-img');
    const empty = $('live-screen-empty');
    const meta = $('live-screen-meta');
    if (!img) return;
    const b64 = String(msg.jpeg_b64 || '');
    if (!b64) return;
    img.src = `data:image/jpeg;base64,${b64}`;
    img.hidden = false;
    if (empty) empty.hidden = true;
    if (meta) {
      const w = msg.width || '?';
      const h = msg.height || '?';
      meta.textContent = `${w}×${h}`;
    }
    img.dataset.screenW = String(msg.width || '');
    img.dataset.screenH = String(msg.height || '');
  }

  _onLiveScreenUnavailable(msg) {
    const img = $('live-screen-img');
    const empty = $('live-screen-empty');
    const emptyText = $('live-screen-empty-text');
    if (img) img.hidden = true;
    if (empty) empty.hidden = false;
    if (emptyText) {
      emptyText.textContent = msg.vision_armed
        ? 'Screen capture returned no frame. Try Arm PipeWire ScreenCast.'
        : 'Waiting for live desktop frame…';
    }
  }

  _onLiveScreenTap(ev) {
    const img = $('live-screen-img');
    if (!img || img.hidden) return;
    const rect = img.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) return;
    const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / rect.height));
    const mode = this._livePtrMode || 'click';
    let input;
    if (mode === 'scroll_up') input = { action: 'scroll', x: nx, y: ny, scroll_y: 4 };
    else if (mode === 'scroll_down') input = { action: 'scroll', x: nx, y: ny, scroll_y: -4 };
    else input = { action: mode, x: nx, y: ny };
    this._send({ type: 'live_screen_input', input });
    const ripple = $('live-tap-ripple');
    if (ripple) {
      ripple.hidden = false;
      ripple.style.left = `${ev.clientX - rect.left}px`;
      ripple.style.top = `${ev.clientY - rect.top}px`;
      setTimeout(() => { ripple.hidden = true; }, 420);
    }
  }

  _initRcVoice() {
    const btn = $('btn-voice-rc');
    if (!btn) return;
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    this._rcVoiceReplyPending = false;
    this._rcListening = false;

    if (!SpeechRec) {
      btn.title = 'Voice input unavailable in this browser';
      btn.style.opacity = '0.45';
      btn.addEventListener('click', () => {
        showToast('SpeechRecognition is not supported in this browser (try Chrome / Safari over HTTPS).', 'warn');
      });
      return;
    }

    const rec = new SpeechRec();
    rec.lang = navigator.language || 'en-US';
    rec.interimResults = true;
    rec.continuous = false;

    rec.onstart = () => {
      this._rcListening = true;
      btn.classList.add('voice-active');
      showToast('Listening… speak your command', 'info');
    };
    rec.onend = () => {
      this._rcListening = false;
      btn.classList.remove('voice-active');
    };
    rec.onerror = (ev) => {
      this._rcListening = false;
      btn.classList.remove('voice-active');
      if (ev.error && ev.error !== 'no-speech' && ev.error !== 'aborted') {
        showToast(`Voice error: ${ev.error}`, 'error');
      }
    };
    rec.onresult = (ev) => {
      let finalTxt = '';
      let interimTxt = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const t = ev.results[i][0].transcript;
        if (ev.results[i].isFinal) finalTxt += t;
        else interimTxt += t;
      }
      const input = $('prompt-input');
      input.value = (finalTxt || interimTxt).trim();
      this._syncSend?.();
      if (finalTxt.trim() && !this.state.busy) {
        this._rcVoiceReplyPending = true;
        this._submitComposer();
      }
    };

    btn.addEventListener('click', () => {
      if (window.speechSynthesis) window.speechSynthesis.cancel();
      if (this._rcListening) {
        rec.stop();
      } else {
        try {
          rec.start();
        } catch (_) {}
      }
    });
  }

  _speakRcReply(rawText) {
    if (!window.speechSynthesis) return;
    const clean = String(rawText || '')
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/[#*_~>\[\]]/g, '')
      .replace(/https?:\/\/\S+/g, '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 320);
    if (!clean) return;
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(clean);
      utt.rate = 1.04;
      window.speechSynthesis.speak(utt);
    } catch (_) {}
  }
}

window.addEventListener('DOMContentLoaded', () => {
  const app = new TchikoRCApp();
  app.init();
});
