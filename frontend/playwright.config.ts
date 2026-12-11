import fs from "node:fs";
import path from "node:path";
import { chromium, defineConfig, devices } from "@playwright/test";

function resolveExecutablePath(): string | undefined {
  if (process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH) {
    return process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH;
  }
  const defaultExe = chromium.executablePath();
  if (defaultExe && fs.existsSync(defaultExe)) {
    return undefined;
  }
  const localAppData = process.env.LOCALAPPDATA;
  if (localAppData) {
    const msPw = path.join(localAppData, "ms-playwright");
    if (fs.existsSync(msPw)) {
      const entries = fs.readdirSync(msPw).filter((e) => e.startsWith("chromium_headless_shell-"));
      for (const entry of entries.sort().reverse()) {
        const candidate = path.join(msPw, entry, "chrome-headless-shell-win64", "chrome-headless-shell.exe");
        if (fs.existsSync(candidate)) {
          return candidate;
        }
      }
    }
  }
  const systemChrome = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
  if (fs.existsSync(systemChrome)) {
    return systemChrome;
  }
  return undefined;
}

const resolvedExecutablePath = resolveExecutablePath();

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 60_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    launchOptions: {
      ...(resolvedExecutablePath ? { executablePath: resolvedExecutablePath } : {}),
      args: ["--proxy-bypass-list=<-loopback>;localhost;127.0.0.1"],
    },
  },
  projects: [
    {
      name: "chromium-desktop",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
