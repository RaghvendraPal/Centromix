const { app, BrowserWindow, dialog } = require("electron");
const { spawn } = require("node:child_process");
const path = require("node:path");

const services = [];
let stopping = false;
const hasInstanceLock = app.requestSingleInstanceLock();

function servicePath() {
  return app.isPackaged
    ? path.join(process.resourcesPath, "service", "verge-service.exe")
    : path.join(__dirname, "build", "verge-service", "verge-service.exe");
}

function startService(mode, dataDir) {
  const child = spawn(servicePath(), ["--service", mode], {
    env: { ...process.env, APP_DATA_DIR: dataDir },
    windowsHide: true,
    stdio: "ignore",
  });
  services.push(child);
  child.once("error", (error) => {
    if (!stopping) {
      dialog.showErrorBox("Centromix failed to start", `Could not launch the ${mode} service: ${error.message}`);
      app.quit();
    }
  });
  child.once("exit", (code) => {
    if (!stopping && code !== 0) {
      dialog.showErrorBox("Centromix stopped", `The ${mode} service exited unexpectedly (code ${code ?? "unknown"}).`);
      app.quit();
    }
  });
  return child;
}

async function waitForUi(child) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error("The UI service exited before it became ready.");
    }
    try {
      const response = await fetch("http://127.0.0.1:8501/_stcore/health");
      if (response.ok) return;
    } catch {
      // The service is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error("The local UI did not become ready within 90 seconds.");
}

async function waitForApi(child) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error("The API service exited before it became ready.");
    }
    try {
      const response = await fetch("http://127.0.0.1:8000/healthz");
      if (response.ok) return;
    } catch {
      // The service is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error("The local API did not become ready within 90 seconds.");
}

async function createWindow() {
  const dataDir = path.join(app.getPath("userData"), "data");
  const api = startService("api", dataDir);
  await waitForApi(api);
  const ui = startService("ui", dataDir);
  await waitForUi(ui);

  const window = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: 980,
    minHeight: 700,
    title: "Centromix",
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  await window.loadURL("http://127.0.0.1:8501");
}

app.whenReady().then(async () => {
  if (!hasInstanceLock) {
    app.quit();
    return;
  }
  try {
    await createWindow();
  } catch (error) {
    dialog.showErrorBox("Centromix failed to start", error.message);
    app.quit();
  }
});

app.on("before-quit", () => {
  stopping = true;
  for (const child of services) {
    if (!child.killed) child.kill();
  }
});

app.on("window-all-closed", () => app.quit());
