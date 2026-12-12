const { app, BrowserWindow, dialog } = require("electron");
const { autoUpdater } = require("electron-updater");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");

app.setName("Venus Browser");
const APP_ICON = fs.existsSync(path.join(__dirname, "../backend/venus_icon.png"))
  ? path.join(__dirname, "../backend/venus_icon.png")
  : path.join(__dirname, "build/icon.ico");
if (process.platform === "darwin" && app.dock && fs.existsSync(APP_ICON)) {
  app.dock.setIcon(APP_ICON);
}

const IS_WIN = process.platform === "win32";
const BASE_DIR = path.join(app.getPath("appData"), "VenusBrowser");
const BIN_NAME = IS_WIN ? "venus-backend.exe" : "venus-backend";
const BUNDLED_BIN = path.join(process.resourcesPath, BIN_NAME);
const VENV_PY = IS_WIN
  ? path.join(BASE_DIR, "venv", "Scripts", "python.exe")
  : path.join(BASE_DIR, "venv", "bin", "python");

const HOST = "127.0.0.1";
const PORT = 8090;
const BASE_URL = `http://${HOST}:${PORT}`;

let mainWindow = null;
let backendProc = null;
const profileWindows = new Map();

function checkServer() {
  return new Promise((resolve) => {
    const req = http.get(`${BASE_URL}/api/state`, { timeout: 1000 }, (res) => resolve(res.statusCode === 200));
    req.on("error", () => resolve(false));
    req.on("timeout", () => { req.destroy(); resolve(false); });
  });
}

async function startBackend() {
  if (await checkServer()) return;
  fs.mkdirSync(BASE_DIR, { recursive: true });
  const logStream = fs.openSync(path.join(BASE_DIR, "backend_electron.log"), "a");
  const env = {
    ...process.env,
    VENUS_DATA_DIR: BASE_DIR,
    PATH: IS_WIN ? process.env.PATH : `/opt/homebrew/bin:/usr/local/bin:${process.env.PATH || ""}`,
  };

  const spawnFallback = () => {
    if (!fs.existsSync(VENV_PY)) return;
    backendProc = spawn(VENV_PY, ["-m", "uvicorn", "app:app", "--host", HOST, "--port", String(PORT)], {
      cwd: BASE_DIR, env, stdio: ["ignore", logStream, logStream], windowsHide: true,
    });
  };

  if (fs.existsSync(BUNDLED_BIN)) {
    backendProc = spawn(BUNDLED_BIN, [], {
      cwd: BASE_DIR, env, stdio: ["ignore", logStream, logStream], windowsHide: true,
    });
    backendProc.on("exit", (code) => { if (code !== 0) spawnFallback(); });
    backendProc.on("error", spawnFallback);
  } else {
    spawnFallback();
  }
}

function stopBackend() {
  if (backendProc && !backendProc.killed) {
    try { backendProc.kill(); } catch (e) {}
  }
}

function setupAutoUpdater() {
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.on("update-downloaded", async (info) => {
    const res = await dialog.showMessageBox(mainWindow, {
      type: "info",
      title: "Venus Browser Update Ready",
      message: `Version ${info.version} has been downloaded.`,
      detail: "Your profiles, cookies, and proxies will be preserved automatically. Restart now to install?",
      buttons: ["Restart & Install", "Later"],
      defaultId: 0,
    });
    if (res.response === 0) {
      stopBackend();
      autoUpdater.quitAndInstall();
    }
  });
  autoUpdater.on("error", () => {});
  setTimeout(() => { autoUpdater.checkForUpdatesAndNotify().catch(() => {}); }, 4000);
}

function stopProfile(pid, port) {
  return new Promise((resolve) => {
    const endpoint = pid
      ? `${BASE_URL}/api/profiles/${encodeURIComponent(pid)}/stop`
      : (port && /^\d+$/.test(String(port)) ? `${BASE_URL}/api/profiles/stop-by-port/${port}` : null);
    if (!endpoint) return resolve();
    const req = http.request(endpoint, { method: "POST" }, (res) => {
      res.on("data", () => {});
      res.on("end", resolve);
    });
    req.on("error", resolve);
    req.end();
  });
}

function openProfilePopup(targetUrl, title = "Isolated Browser") {
  const [rawBase, rawHash] = targetUrl.replace("localhost", "127.0.0.1").split("#");
  const cleanUrl = rawBase;
  if (rawHash) title = decodeURIComponent(rawHash);
  const portMatch = cleanUrl.match(/:(\d+)/);
  const port = portMatch ? portMatch[1] : cleanUrl;

  if (profileWindows.has(port)) {
    const existing = profileWindows.get(port);
    if (!existing.isDestroyed()) { existing.focus(); return; }
  }

  const pidMatch = title.match(/\(([a-zA-Z0-9_-]+)\)\s*$/);
  const pid = pidMatch ? pidMatch[1] : "";

  const win = new BrowserWindow({
    icon: APP_ICON,
    width: 1280, height: 840, title, backgroundColor: "#0b132b",
    webPreferences: { nodeIntegration: false, contextIsolation: true },
  });

  profileWindows.set(port, win);
  win.on("page-title-updated", (e) => { e.preventDefault(); win.setTitle(title); });
  win.webContents.on("did-finish-load", () => { if (!win.isDestroyed()) win.setTitle(title); });
  win.webContents.on("did-fail-load", () => {
    if (!win.isDestroyed()) setTimeout(() => { if (!win.isDestroyed()) win.loadURL(cleanUrl); }, 500);
  });
  win.loadURL(cleanUrl);

  win.on("closed", () => {
    profileWindows.delete(port);
    stopProfile(pid, port).then(() => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.executeJavaScript("if(typeof loadState==='function')loadState()");
      }
    });
  });
}

function createMainWindow() {
  mainWindow = new BrowserWindow({
    icon: APP_ICON,
    width: 1360, height: 860, minWidth: 1024, minHeight: 680,
    title: "Venus Browser", backgroundColor: "#0b132b",
    webPreferences: { nodeIntegration: false, contextIsolation: true },
  });

  mainWindow.webContents.on("did-fail-load", () => {
    if (!mainWindow.isDestroyed()) setTimeout(() => { if (!mainWindow.isDestroyed()) mainWindow.loadURL(BASE_URL); }, 400);
  });
  mainWindow.webContents.session.clearCache().then(() => mainWindow.loadURL(BASE_URL));

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    openProfilePopup(url);
    return { action: "deny" };
  });

  app.focus({ steal: true });
  mainWindow.show();
  mainWindow.focus();
  mainWindow.on("closed", () => { mainWindow = null; });
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      app.focus({ steal: true }); mainWindow.show(); mainWindow.focus();
    }
  });
  app.whenReady().then(() => { startBackend(); createMainWindow(); setupAutoUpdater(); });
}

app.on("before-quit", () => { stopBackend(); });
app.on("window-all-closed", () => { if (!IS_WIN) app.quit(); });
app.on("activate", () => { if (BrowserWindow.getAllWindows().length === 0) createMainWindow(); });
