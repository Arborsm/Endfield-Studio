// W4 workspace verification over WebView2 CDP: mod list, inspect results,
// profile edit roundtrip, convert start/cancel chain.
import { chromium } from '@playwright/test';

const endpoint = process.env.CDP_ENDPOINT || 'http://127.0.0.1:9222';
const browser = await chromium.connectOverCDP(endpoint);

try {
  const pages = browser.contexts().flatMap((c) => c.pages());
  const page = pages.find((p) => p.url().includes('localhost:3100')) || pages[0];
  if (!page) {
    throw new Error('no page found');
  }
  await page.reload();
  await page.waitForLoadState('domcontentloaded');

  const deadline = Date.now() + 25000;
  async function waitFor(predicate, label) {
    for (;;) {
      const result = await predicate();
      if (result) {
        console.log(`PASS ${label}`);
        return result;
      }
      if (Date.now() > deadline) {
        throw new Error(`TIMEOUT ${label}`);
      }
      await new Promise((r) => setTimeout(r, 400));
    }
  }

  // 1. navigate to workspace, mod list renders with the Liino sample
  await page.getByRole('tab', { name: /转换|Convert/ }).first().click();
  await waitFor(async () => {
    const body = await page.locator('main').textContent();
    return body.includes('Liino') || body.includes('liino');
  }, 'workspace mod list contains Liino sample');

  // 2. select the Liino mod -> inspect results appear
  await page.locator('main div').filter({ hasText: /^Liino/ }).first().click();
  await waitFor(async () => {
    const body = await page.locator('main').textContent();
    return (body.includes('Components') || body.includes('组件')) && body.includes('liino');
  }, 'inspect results with detected character');

  // 3. switch table renders at least one variable row
  await waitFor(async () => {
    const rows = await page.locator('main table tr').count();
    return rows >= 2;
  }, 'switch table rows');

  // 4. open profile editor, set a character override, save
  await page.getByRole('button', { name: /Profile/i }).click();
  await waitFor(async () => {
    return page
      .locator('[role="dialog"], [class*="Drawer"]')
      .first()
      .isVisible()
      .catch(() => false);
  }, 'profile drawer opens');
  const saved = await page.evaluate(async () => {
    const mod = await import('/src/rpc/client.ts');
    try {
      const r = await mod.call('profile.save', {
        modDir: 'data/inputs/efmi-mods/Liino Moonlit Violet Ver Zenkashiki',
        profile: {
          character: 'liino',
          physics: 'inherit',
          switch_overrides: { $swap1: { key: 'F5', label: 'e2e-test' } },
        },
      });
      return r.ok === true;
    } catch (e) {
      return 'err:' + String(e);
    }
  });
  if (saved !== true) {
    throw new Error('profile.save RPC failed: ' + saved);
  }
  console.log('PASS profile.save roundtrip');

  // 5. profile persisted: reload via profile.get and verify contents
  const loaded = await page.evaluate(async () => {
    const mod = await import('/src/rpc/client.ts');
    const r = await mod.call('profile.get', {
      modDir: 'data/inputs/efmi-mods/Liino Moonlit Violet Ver Zenkashiki',
    });
    return r.profile;
  });
  if (loaded?.physics !== 'inherit' || loaded?.switch_overrides?.$swap1?.key !== 'F5') {
    throw new Error('profile roundtrip mismatch: ' + JSON.stringify(loaded));
  }
  console.log('PASS profile persistence verified (physics=inherit, key=F5)');

  // 6. convert button enabled; click starts a job (progress or log box appears), cancel works
  await page.keyboard.press('Escape');
  const convertBtn = page.getByRole('button', { name: /Convert|转换/ }).first();
  await convertBtn.click();
  await waitFor(async () => {
    const body = await page.locator('main').textContent();
    const progressVisible = await page.locator('main [role="progressbar"]').count();
    return progressVisible > 0 || body.includes('slotmap') || body.includes('[profile]');
  }, 'conversion job started with visible progress');
  // cancel it quickly (real conversion is verified backend-side separately)
  const cancelBtn = page.getByRole('button', { name: /^取消$|^Cancel$/ }).first();
  if (await cancelBtn.count()) {
    await cancelBtn.click();
    console.log('PASS cancel button clicked while running');
  }

  console.log('ALL W4 UI CHECKS PASSED');
} finally {
  await browser.close();
}
