// Cover capture sampler: drives the viewer through WebView2 CDP and produces
// candidate cover shots for EFF library mods without writing anything into
// mod folders. Output lands in outputs/cover-samples/<mod>/<variant>.png plus
// a `-card.jpg` sibling simulating the viewer.savePreview 4:3 crop+resize.
//
// Requires: vite dev server on :3100 and studio-desktop.exe started with
// WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const outRoot = resolve(repo, 'outputs', 'cover-samples');
mkdirSync(outRoot, { recursive: true });

// Mods to sample: [folder, inMods]
const TARGETS = [
  ['Gilberta_Formal_Dress_menu-eff', true],
  ['perlica_Crimson_Rumor_1.7-eff', true],
  ['capitano_sword-eff', false],
];

const endpoint = process.env.CDP_ENDPOINT || 'http://127.0.0.1:9222';
const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
const page =
  contexts.flatMap((c) => c.pages()).find((p) => p.url().includes('localhost:3100')) ||
  contexts[0]?.pages()[0];

if (!page) {
  console.error('FAIL no WebView2 page found on CDP endpoint', endpoint);
  process.exit(1);
}

// The WebView2 instance may sit on chrome-error:// when the vite server was
// (re)started after the app — navigate it back to the dev URL explicitly.
if (!page.url().includes('localhost:3100')) {
  await page.goto('http://localhost:3100/', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2000);
}

async function waitFor(predicate, label, timeout = 30000, interval = 350) {
  const deadline = Date.now() + timeout;
  for (;;) {
    const ok = await predicate().catch(() => false);
    if (ok) return true;
    if (Date.now() > deadline) {
      console.log(`WARN timeout waiting for ${label}`);
      return false;
    }
    await page.waitForTimeout(interval);
  }
}

// 1. Normalize viewer preferences for clean captures, then reload.
await page.evaluate(() => {
  window.localStorage.setItem('viewer.preferences.showAxes', 'false');
  window.localStorage.setItem('viewer.preferences.showPerf', 'false');
  window.localStorage.setItem('viewer.preferences.muted', 'true');
  window.localStorage.setItem('viewer.preferences.motionOpen', 'false');
  window.localStorage.setItem('viewer.preferences.showProps', 'true');
});
await page.reload();
await page.waitForLoadState('domcontentloaded');
await page.waitForTimeout(2500);

// 2. Navigate to /viewer via SPA pushState.
await page.evaluate(() => {
  window.history.pushState(null, '', '/viewer');
  window.dispatchEvent(new PopStateEvent('popstate'));
});
await waitFor(
  () => page.evaluate(() => Boolean(window.__studioViewer)),
  'viewer debug bridge',
  20000,
);

const saveDataUrl = async (dataUrl, file) => {
  const b64 = dataUrl.split(',', 2)[1] || '';
  writeFileSync(file, Buffer.from(b64, 'base64'));
  console.log('SHOT', file);
};

async function capture(variantFile) {
  const dataUrl = await page.evaluate(() => window.__studioViewer.capturePng(1));
  if (!dataUrl || !dataUrl.startsWith('data:image/png')) {
    console.log('WARN capturePng returned no png for', variantFile);
    return false;
  }
  await saveDataUrl(dataUrl, variantFile);
  return true;
}

for (const [folder, inMods] of TARGETS) {
  const modDir = resolve(outRoot, folder);
  mkdirSync(modDir, { recursive: true });
  console.log('LOAD', folder);
  await page.evaluate(
    ({ folder: f, inMods: m }) => window.__studioViewer.loadPackage({ folder: f, inMods: m }),
    { folder, inMods },
  );
  const loaded = await waitFor(
    () =>
      page.evaluate(() => {
        const st = window.__studioViewer.getState();
        return !st.loading && st.partsCount > 0 && !st.error;
      }),
    `package ${folder} loaded`,
    90000,
    500,
  );
  if (!loaded) {
    const st = await page.evaluate(() => window.__studioViewer.getState());
    console.log('SKIP load failed', folder, JSON.stringify(st.error || st.loadProgress));
    continue;
  }
  // Give async texture decoding a moment to settle; covers are visual, so err on the safe side.
  await page.waitForTimeout(3500);

  // Variant A: autoplay pose (if a default clip started) with cover framing.
  await page.evaluate(() => window.__studioViewer.frameCover());
  await page.waitForTimeout(700);
  await capture(resolve(modDir, 'e-idle-cover.png'));

  // Variant B: deterministic rest pose with cover framing.
  await page.evaluate(() => window.__studioViewer.stopClip());
  await page.waitForTimeout(400);
  await page.evaluate(() => window.__studioViewer.frameCover());
  await page.waitForTimeout(500);
  await capture(resolve(modDir, 'f-rest-cover.png'));
}

console.log('DONE');
process.exit(0);
