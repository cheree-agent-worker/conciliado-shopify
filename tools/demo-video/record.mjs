// Shared recorder for the submission videos.
// Records a 1280x720 browser session to out/<name>/ and overlays captions,
// so the jury can follow the CoDi flow without narration.
import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { chromium } from "playwright";

const SIZE = { width: 1280, height: 720 };

export async function startRecording(name, { headless = false, slowMo = 250 } = {}) {
  const dir = join(import.meta.dirname, "out", name);
  await mkdir(dir, { recursive: true });
  const browser = await chromium.launch({ headless, slowMo });
  const context = await browser.newContext({
    viewport: SIZE,
    recordVideo: { dir, size: SIZE },
    locale: "es-MX",
  });
  const page = await context.newPage();

  async function caption(text) {
    await page.evaluate((t) => {
      let el = document.getElementById("__demo_caption");
      if (!el) {
        el = document.createElement("div");
        el.id = "__demo_caption";
        el.style.cssText =
          "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:2147483647;" +
          "background:rgba(0,0,0,.82);color:#fff;font:600 20px/1.35 system-ui,sans-serif;" +
          "padding:10px 18px;border-radius:10px;max-width:90%;text-align:center;pointer-events:none";
        document.body.appendChild(el);
      }
      el.textContent = t;
    }, text);
  }

  // Captions disappear on navigation; re-apply the last one after each load.
  let last = "";
  page.on("load", () => last && caption(last).catch(() => {}));

  return {
    browser,
    context,
    page,
    dir,
    async caption(text, holdMs = 2500) {
      last = text;
      await caption(text);
      await page.waitForTimeout(holdMs);
    },
    // Polls until check() resolves truthy (e.g. the webhook marked the order paid).
    // The payment itself is made by a person from a real bank app, so this waits.
    async waitFor(check, { timeoutMs = 10 * 60_000, everyMs = 2000 } = {}) {
      const end = Date.now() + timeoutMs;
      while (Date.now() < end) {
        if (await check().catch(() => false)) return true;
        await page.waitForTimeout(everyMs);
      }
      throw new Error("Timed out waiting for the payment confirmation");
    },
    async finish() {
      const video = page.video();
      await context.close();
      await browser.close();
      const path = video ? await video.path() : null;
      console.log(path ? `Video saved: ${path}` : "No video recorded");
      return path;
    },
  };
}

// Reads required settings from the environment and fails with a clear list.
export function requireEnv(names) {
  const missing = names.filter((n) => !process.env[n]);
  if (missing.length) {
    console.error(`Missing environment variables: ${missing.join(", ")}`);
    process.exit(2);
  }
  return Object.fromEntries(names.map((n) => [n, process.env[n]]));
}
