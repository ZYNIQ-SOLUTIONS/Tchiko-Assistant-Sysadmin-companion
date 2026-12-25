// Home-screen install helpers for Android Chrome and iOS Safari.
// Registration stays same-origin so the RC content-security policy can allow it.

const DISMISS_KEY = "tchiko_rc_install_dismissed";

function isStandalone() {
  return Boolean(
    window.matchMedia("(display-mode: standalone)").matches ||
    window.matchMedia("(display-mode: fullscreen)").matches ||
    window.navigator.standalone
  );
}

function isIos() {
  const ua = window.navigator.userAgent || "";
  const iPhone = /iPad|iPhone|iPod/.test(ua);
  const iPadOs = window.navigator.platform === "MacIntel" && window.navigator.maxTouchPoints > 1;
  return iPhone || iPadOs;
}

function isPhoneViewport() {
  return isIos() || window.matchMedia("(max-width: 767px)").matches;
}

function dismissed() {
  try {
    return localStorage.getItem(DISMISS_KEY) === "1";
  } catch {
    return false;
  }
}

function rememberDismissed() {
  try {
    localStorage.setItem(DISMISS_KEY, "1");
  } catch {}
}

function clearDismissed() {
  try {
    localStorage.removeItem(DISMISS_KEY);
  } catch {}
}

function setCopy(text) {
  const copy = document.getElementById("install-copy");
  const settingsCopy = document.getElementById("settings-install-copy");
  if (copy) copy.textContent = text;
  if (settingsCopy) settingsCopy.textContent = text;
}

function setHidden(id, hidden) {
  const el = document.getElementById(id);
  if (el) el.hidden = hidden;
}

function hideInstallCards() {
  setHidden("install-card", true);
  setHidden("settings-install-card", true);
}

function showPairInstallCard() {
  setHidden("install-card", false);
}

function showSettingsInstallCard() {
  if (isPhoneViewport()) setHidden("settings-install-card", false);
}

/**
 * Register the RC service worker and wire the Add to Home Screen controls.
 * Safe to call before pairing; install UI stays hidden once the app is already standalone.
 */
export function initHomeScreenInstall() {
  if (isStandalone()) {
    document.documentElement.classList.add("standalone-app");
    hideInstallCards();
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {});
  }

  let deferredPrompt = null;
  const installButtons = [
    document.getElementById("btn-install-app"),
    document.getElementById("btn-settings-install"),
  ].filter(Boolean);

  const refreshCopy = () => {
    if (isIos()) {
      setCopy("On iPhone or iPad, tap Share, then Add to Home Screen. The Tchiko icon opens this remote as an app.");
      installButtons.forEach((btn) => { btn.hidden = true; });
    } else if (deferredPrompt) {
      setCopy("Install Tchiko on this phone. The home-screen icon opens the encrypted remote without browser chrome.");
      installButtons.forEach((btn) => { btn.hidden = false; });
    } else {
      setCopy("In Chrome, open the menu and choose Install app or Add to Home screen. The Tchiko icon uses this phone’s home screen.");
      installButtons.forEach((btn) => { btn.hidden = true; });
    }
  };

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    if (!isStandalone() && !dismissed()) {
      showPairInstallCard();
      showSettingsInstallCard();
    }
    refreshCopy();
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    hideInstallCards();
    clearDismissed();
  });

  const runInstall = async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    try {
      await deferredPrompt.userChoice;
    } catch {}
    deferredPrompt = null;
    refreshCopy();
  };

  installButtons.forEach((btn) => btn.addEventListener("click", runInstall));

  const dismiss = () => {
    rememberDismissed();
    hideInstallCards();
  };
  document.getElementById("btn-install-dismiss")?.addEventListener("click", dismiss);

  if (!isStandalone() && !dismissed() && isPhoneViewport()) {
    showPairInstallCard();
    showSettingsInstallCard();
  }
  refreshCopy();
}
