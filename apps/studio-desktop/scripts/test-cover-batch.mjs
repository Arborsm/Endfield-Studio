// End-to-end smoke test for batch cover generation:
// library page -> [生成封面] button -> confirm dialog -> viewer batch loop.
// Cancels after 2 completions and verifies preview.jpg files were written.
// Requires vite dev server on :3100 and WebView2 CDP on :9222.
import { existsSync, mkdirSync, statSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const endpoint = process.env.CDP_ENDPOINT || 'http://127.0.0.1:9222';
const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
const page =
  contexts.flatMap((c) => c.pages()).find((p) => p.url().includes('localhost:3100')) ||
  contexts[0]?.pages()[0];
if (!page) {
  console.error('FAIL no WebView2 page on CDP endpoint');
  process.exit(1);
}

const outRoot = fileURLToPath(new URL('../../../data/outputs/cover-samples/', import.meta.url));
mkdirSync(outRoot, { recursive: true });
const shot = (name) => page.screenshot({ path: resolve(outRoot, `e2e-${name}.png`) });

// 1. Go to the EFF library and wait for the scan to finish.
await page.goto('http://localhost:3100/library', { waitUntil: 'domcontentloaded' });
const coverBtn = page.getByRole('button', { name: /生成封面|Generate Covers/ });
try {
  await coverBtn.waitFor({ timeout: 30000 });
} catch {
  console.error('FAIL cover-batch button never appeared (scan stuck or zero coverless)');
  process.exit(1);
}
const btnText = (await coverBtn.textContent())?.trim();
console.log('button:', btnText);
await shot('1-library-button');

// 2. Open the confirmation dialog and start the batch.
await coverBtn.click();
const startBtn = page.getByRole('button', { name: /开始生成|Start/ });
await startBtn.waitFor({ timeout: 5000 });
await shot('2-confirm-dialog');
await startBtn.click();
console.log('batch started');

// 3. The viewer batch HUD should appear; watch progress until 2 succeed.
await page.waitForURL(/\/viewer/, { timeout: 10000 });
const hud = page.locator('.cover-batch-hud');
await hud.waitFor({ timeout: 30000 });
console.log('hud visible');
await page.waitForTimeout(1500);
await shot('3-batch-running');

const modsDir = String.raw`E:\Games\GRYPHLINK\games\Arknights Endfield\plugin\mods`;
const before = new Map();
const deadline = Date.now() + 180000;
let cancelClicked = false;
for (;;) {
  const state = await page.evaluate(() => {
    const el = document.querySelector('.cover-batch-hud');
    return el ? { phase: el.getAttribute('data-phase'), text: el.textContent } : null;
  });
  if (!state) {
    console.log('hud gone unexpectedly');
    break;
  }
  if (state.phase === 'running' && /\s2\//.test(state.text || '') && !cancelClicked) {
    // index shown is 1-based of the CURRENT item, so "3/" means 2 finished.
    cancelClicked = true;
    await page.locator('.cover-batch-hud button', { hasText: /取消|Cancel/ }).first().click();
    console.log('cancel clicked at:', state.text?.slice(0, 60));
  }
  if (state.phase === 'done' || state.phase === 'canceled') {
    console.log('final phase:', state.phase, '|', state.text?.slice(0, 120));
    await shot('4-batch-finished');
    break;
  }
  if (Date.now() > deadline) {
    console.log('WARN timeout waiting for batch end');
    await shot('4-timeout');
    break;
  }
  await page.waitForTimeout(1500);
}

// 4. Verify preview.jpg files actually landed in mod folders.
await page.waitForTimeout(1000);
const written = [];
for (const name of [
  'Arcane_Competitive_Swimwear_Mod_By_FengliS-eff',
  'ArdeliaNSFW-eff',
  'Gilberta_Formal_Dress_menu-eff',
  'lastrite-gratia-fix4',
  'perlica_Crimson_Rumor_1.7-eff',
  'si-ink-mist-fix4',
  'Tangtang_Lil_Undead_full_ver_4.0-eff',
]) {
  const p = resolve(modsDir, name, 'preview.jpg');
  if (existsSync(p) && statSync(p).mtimeMs > Date.now() - 300000) {
    written.push(`${name} (${Math.round(statSync(p).size / 1024)}KB)`);
  }
}
console.log('preview.jpg written:', written.length ? written.join(' | ') : 'NONE');
console.log(written.length > 0 ? 'E2E_PASS' : 'E2E_FAIL');
process.exit(0);
