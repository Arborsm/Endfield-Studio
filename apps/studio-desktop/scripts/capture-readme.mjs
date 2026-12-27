// Bilingual README screenshot capture over WebView2 CDP + Edge headless installer capture.
// Captures English shots to docs/screenshots/*.png and Simplified Chinese shots to docs/screenshots/zh/*.png.
// Requires: vite dev server on :3100, studio-desktop.exe with WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222,
// and optional INSTALLER_URL=http://127.0.0.1:3200 for 14-installer.png.
import { existsSync, mkdirSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const enDir = resolve(repo, 'docs', 'screenshots');
const zhDir = resolve(repo, 'docs', 'screenshots', 'zh');
mkdirSync(enDir, { recursive: true });
mkdirSync(zhDir, { recursive: true });

const endpoint = process.env.CDP_ENDPOINT || 'http://127.0.0.1:9222';
const installerUrl = process.env.INSTALLER_URL || '';
const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
const page =
  contexts.flatMap((c) => c.pages()).find((p) => p.url().includes('localhost:3100')) ||
  contexts[0]?.pages()[0];

if (!page) {
  console.error('FAIL no WebView2 page found on CDP endpoint', endpoint);
  process.exit(1);
}

await page.setViewportSize({ width: 1360, height: 860 });

const TOP_NAV = {
  library: /^Mods$|^模组$/,
  queue: /^Convert$|^转换$/,
  viewer: /^3D Viewer$|^3D 预览$/,
  gamebanana: /^GameBanana$/,
  settings: /^Settings$|^设置$/,
};

let rpcSeq = 90000;

async function fireRpc(method, params = {}) {
  const id = rpcSeq++;
  await page
    .evaluate(
      async ({ reqId, m, p }) => {
        const tauri = window.__TAURI_INTERNALS__;
        if (!tauri?.invoke) return;
        await tauri.invoke('studio_invoke', {
          message: { jsonrpc: '2.0', id: reqId, method: m, params: p },
        });
      },
      { reqId: id, m: method, p: params },
    )
    .catch(() => {});
}

async function waitCondition(predicate, label, timeout = 25000, interval = 300) {
  const deadline = Date.now() + timeout;
  for (;;) {
    const ok = await predicate().catch(() => false);
    if (ok) return true;
    if (Date.now() > deadline) {
      console.log(`WARN timeout waiting for ${label}, continuing`);
      return false;
    }
    await page.waitForTimeout(interval);
  }
}

async function waitVisibleImages(selector, minCount = 1, timeout = 25000) {
  return waitCondition(
    async () =>
      page.evaluate(
        ({ sel, min }) => {
          const imgs = Array.from(document.querySelectorAll(sel)).filter((el) => {
            const rect = el.getBoundingClientRect();
            return rect.width > 8 && rect.height > 8 && rect.bottom > 0 && rect.top < 860;
          });
          if (imgs.length < min) return false;
          return imgs.every(
            (img) => img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0,
          );
        },
        { sel: selector, min: minCount },
      ),
    `images(${selector})`,
    timeout,
  );
}

async function dismissOverlays() {
  const popover = page.locator('[data-testid="download-center"]');
  if (await popover.isVisible().catch(() => false)) {
    await page.keyboard.press('Escape').catch(() => {});
    await page.mouse.click(240, 420).catch(() => {});
    await waitCondition(
      async () => !(await popover.isVisible().catch(() => false)),
      'popover closed',
      4000,
      150,
    );
  }
  await page.keyboard.press('Escape').catch(() => {});
}

async function nav(key) {
  await dismissOverlays();
  await page.waitForTimeout(120);
  const btn = page
    .locator('[data-testid="studio-titlebar"] nav button')
    .filter({ hasText: TOP_NAV[key] })
    .first();
  await btn.click({ timeout: 8000 });
  await page.waitForTimeout(350);
}

async function navigateSpa(urlPath) {
  await dismissOverlays();
  await page.evaluate((target) => {
    window.history.pushState(null, '', target);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, urlPath);
  await page.waitForTimeout(350);
}

async function switchUiLocale(lang) {
  // Navigate to Settings -> Appearance and click the real language button (persists via settings.set).
  await navigateSpa('/deps?tab=theme');
  await waitCondition(
    async () => (await page.locator('main .studio-preset-card').count()) >= 8,
    'appearance page ready for locale switch',
    15000,
  );
  // Ensure Light + Default Gold (obsidian) for consistent README shots.
  const lightBtn = page
    .locator('main button.studio-seg-btn')
    .filter({ hasText: /^浅色$|^Light$/ })
    .first();
  if (await lightBtn.isVisible().catch(() => false)) {
    await lightBtn.click().catch(() => {});
  }
  const obsidianCard = page.locator('main .studio-preset-card').first();
  if (await obsidianCard.isVisible().catch(() => false)) {
    await obsidianCard.click().catch(() => {});
  }
  const langLabel = lang === 'en' ? /^English$/ : /^简体中文$/;
  const langBtn = page.locator('main button.studio-seg-btn').filter({ hasText: langLabel }).first();
  await langBtn.click({ timeout: 8000 });
  await waitCondition(
    async () => {
      const tb = (await page.locator('[data-testid="studio-titlebar"]').textContent().catch(() => '')) || '';
      return lang === 'en' ? /Mods/.test(tb) && /Settings/.test(tb) : /模组/.test(tb) && /设置/.test(tb);
    },
    `locale switched to ${lang}`,
    10000,
  );
  await page.waitForTimeout(450);
}

async function stageDemoQueueItems() {
  const efmiDir = resolve(repo, 'data', 'inputs', 'efmi-mods');
  if (!existsSync(efmiDir)) return false;
  const skipRe = /nsfw|bikini|比基尼|swimwear|泳装|bunny|sugar/i;
  const candidates = readdirSync(efmiDir, { withFileTypes: true })
    .filter((d) => d.isDirectory() && !skipRe.test(d.name))
    .map((d) => join(efmiDir, d.name))
    .slice(0, 3);
  for (const modPath of candidates) {
    await fireRpc('queue.add', { modDir: modPath, targetEcosystem: 'eff' });
    await page.waitForTimeout(200);
  }
  return candidates.length > 0;
}

async function captureDesktopSuite(lang, targetDir) {
  const shot = async (name) => {
    await page.screenshot({ path: resolve(targetDir, name) });
    console.log(`SHOT [${lang}] ${name}`);
  };

  await switchUiLocale(lang);

  // ── 06-appearance.png (already on /deps?tab=theme!) ──
  await page.waitForTimeout(300);
  await shot('06-appearance.png');

  // ── 05-dependencies.png: Settings -> Ecosystems & Dependencies ──
  await navigateSpa('/deps?tab=eco');
  await waitCondition(
    async () => {
      const text = (await page.locator('main').textContent().catch(() => '')) || '';
      const spinners = await page.locator('main [role="progressbar"]').count();
      return spinners === 0 && /Blender|EFF/i.test(text);
    },
    'settings eco tab ready',
    25000,
  );
  // Re-probe so backend-localized dependency badges match the freshly switched UI locale.
  const probeBtn = page
    .locator('main button')
    .filter({ hasText: /^Probe again$|^重新检测$/ })
    .first();
  if (await probeBtn.isVisible().catch(() => false)) {
    await probeBtn.click().catch(() => {});
    await page.waitForTimeout(400);
    await waitCondition(
      async () => (await page.locator('main [role="progressbar"]').count()) === 0,
      'settings eco re-probe settled',
      20000,
    );
  }
  await page.waitForTimeout(450);
  await shot('05-dependencies.png');

  // ── 01-home.png & 04-mod-library.png: Unified Mod Library ──
  await nav('library');
  await waitCondition(
    async () => (await page.locator('main .lib-card').count()) > 0,
    'library cards rendered',
    25000,
  );
  const vramBtn = page.locator('main .lib-texdiag-entry').first();
  await waitCondition(
    async () => (await page.locator('main .lib-texdiag-metric').count()) > 0,
    'vram entry metric ready',
    25000,
  );
  await waitVisibleImages('main .lib-cover-img', 6, 20000);
  await page.waitForTimeout(450);
  await shot('01-home.png');
  await shot('04-mod-library.png');

  // ── 02-vram-optimizer.png: VRAM Diagnostics & Batch Optimization Workbench ──
  await vramBtn.click();
  await waitCondition(
    async () => (await page.locator('.texdiag-workbench .texdiag-row').count()) > 0,
    'vram workbench rows visible',
    20000,
  );
  await page.waitForTimeout(400);
  await shot('02-vram-optimizer.png');
  await page.keyboard.press('Escape');
  await page.waitForTimeout(250);

  // ── 03-batch-queue.png: 3-Column Conversion Queue Workbench ──
  await nav('queue');
  const hadItems = (await page.locator('main .studio-queue-card').count()) > 0;
  let staged = false;
  if (!hadItems) {
    staged = await stageDemoQueueItems();
  }
  await waitCondition(
    async () => (await page.locator('main .studio-queue-card').count()) > 0,
    'queue workbench cards rendered',
    12000,
  );
  // Click first item so config pane & 8-stage execution deck are populated.
  const firstCard = page.locator('main .studio-queue-card').first();
  if (await firstCard.isVisible().catch(() => false)) {
    await firstCard.click().catch(() => {});
  }
  await page.waitForTimeout(500);
  await shot('03-batch-queue.png');
  if (staged) {
    await fireRpc('queue.clear', {});
    await page.waitForTimeout(250);
  }

  // ── 07-gamebanana.png: GameBanana Feed (SFW, Most Liked, high-DPI operator portraits) ──
  await nav('gamebanana');
  await waitCondition(
    async () => (await page.locator('main aside .studio-op-tile, main aside .studio-rail-btn').count()) >= 8,
    'gamebanana operator rail ready',
    25000,
  );
  const mostLikedBtn = page.locator('main [aria-label="Sort"] button, main [aria-label="排序"] button').nth(2);
  if (await mostLikedBtn.isVisible().catch(() => false)) {
    await mostLikedBtn.click();
    await page.waitForTimeout(350);
  }
  await waitCondition(
    async () =>
      page.evaluate(() => {
        const main = document.querySelector('main');
        if (!main) return false;
        const spinners = main.querySelectorAll('[role="progressbar"]').length;
        return spinners === 0 && main.querySelectorAll('.studio-mod-card').length >= 6;
      }),
    'gamebanana feed loaded',
    25000,
  );
  await page.evaluate(() => {
    for (const img of document.querySelectorAll('main img')) {
      if (img instanceof HTMLImageElement) img.loading = 'eager';
    }
  });
  await waitVisibleImages('main .studio-cover-img', 6, 35000);
  await page.waitForTimeout(450);
  await shot('07-gamebanana.png');

  // ── 08-gb-detail.png & 09-gb-comments.png ──
  await navigateSpa('/gamebanana/745876?model=Mod');
  await waitCondition(
    async () => {
      const text = (await page.locator('main').textContent().catch(() => '')) || '';
      const spinners = await page.locator('main [role="progressbar"]').count();
      return spinners === 0 && /Overview|介绍|Deploy to EFF|部署到 EFF/i.test(text);
    },
    'gb detail 745876 loaded',
    25000,
  );
  await waitVisibleImages('main img', 2, 20000);
  await page.waitForTimeout(450);
  await shot('08-gb-detail.png');

  const commentsTab = page
    .locator('main button')
    .filter({ hasText: /^Comments|^评论/i })
    .first();
  if (await commentsTab.isVisible().catch(() => false)) {
    await commentsTab.click();
    await waitCondition(
      async () => {
        const comments = await page.locator('main .gb-rich-comment').count();
        const spinners = await page.locator('main [role="progressbar"]').count();
        return comments > 0 && spinners === 0;
      },
      'gb comments loaded',
      20000,
    );
    await page.waitForTimeout(400);
    await shot('09-gb-comments.png');
  }

  // ── 10-download-center.png: Unified Title-Bar Tasks & Downloads Center ──
  await nav('library');
  await page.waitForTimeout(350);
  const jobsBtn = page.locator('[data-testid="studio-titlebar"] .studio-jobcenter-btn').first();
  await jobsBtn.click();
  await waitCondition(
    async () => page.locator('[data-testid="download-center"]').isVisible(),
    'titlebar tasks & downloads popover open',
    8000,
  );
  await page.waitForTimeout(350);
  await shot('10-download-center.png');
  await dismissOverlays();

  // ── 11-viewer.png & 04-viewer-lod.png: Offline 3D Studio Viewer & LOD Studio ──
  await nav('viewer');
  await waitCondition(
    async () => page.evaluate(() => Boolean(window.__studioViewer)),
    'viewer debug bridge',
    15000,
  );

  // Close LOD panel if it was left open from previous locale pass.
  const lodBtn = page.locator('.wf-inspector-bar button').filter({ hasText: /LOD/i }).first();
  if ((await lodBtn.getAttribute('aria-pressed').catch(() => null)) === 'true') {
    await lodBtn.click().catch(() => {});
    await page.waitForTimeout(250);
  }

  const stateBefore = await page.evaluate(() => window.__studioViewer?.getState?.());
  if (!stateBefore || stateBefore.partsCount < 5 || !String(stateBefore.packageId || '').includes('ardelia')) {
    const clickedPortrait = await page.evaluate(() => {
      const buttons = Array.from(document.querySelectorAll('.wf-portrait'));
      const ardeliaBtn = buttons.find((b) =>
        /Ardelia|艾尔黛拉/i.test(b.getAttribute('aria-label') || b.textContent || ''),
      );
      if (ardeliaBtn instanceof HTMLElement) {
        ardeliaBtn.click();
        return true;
      }
      return false;
    });
    if (!clickedPortrait) {
      await page.evaluate(async (effPath) => {
        await window.__studioViewer?.loadPackage?.({ path: effPath });
      }, resolve(repo, 'data', 'inputs', 'eff-character-sources', 'chr_0025_ardelia_postmodel.eff'));
    }
  }

  await waitCondition(
    async () =>
      page.evaluate(() => {
        const st = window.__studioViewer?.getState?.();
        if (!st || st.loading || st.partsCount < 5) return false;
        const hasCompanion = (st.partNames || []).some((n) => n.startsWith('companion'));
        return hasCompanion && !st.loadingClipFile && Boolean(st.selectedClip) && Boolean(st.playback?.active);
      }),
    'ardelia + companion + overview clip ready',
    45000,
    500,
  );

  await page.evaluate(async () => {
    const bridge = window.__studioViewer;
    const st = bridge?.getState?.();
    if (bridge && st && st.selectedClip !== '@overview') {
      await bridge.selectClip('@overview');
    }
  });
  await waitCondition(
    async () =>
      page.evaluate(() => {
        const st = window.__studioViewer?.getState?.();
        return Boolean(st && !st.loadingClipFile && st.playback?.active);
      }),
    'overview clip active',
    25000,
  );
  await page.evaluate(() => {
    const bridge = window.__studioViewer;
    const st = bridge?.getState?.();
    const dur = st?.playback?.duration ?? 0;
    const targetSec = dur > 11.2 ? 11.2 : dur > 1.0 ? Math.min(9.9, dur * 0.8) : 0.6;
    bridge?.seekClip?.(targetSec, false);
  });
  await page.waitForTimeout(850);
  await shot('11-viewer.png');

  if (await lodBtn.isVisible().catch(() => false)) {
    await lodBtn.click();
    await page.waitForTimeout(600);
    await shot('04-viewer-lod.png');
    await lodBtn.click().catch(() => {});
  }
}

async function captureInstallerShots() {
  if (!installerUrl) return;
  const headless = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    for (const [lang, locale, outPath] of [
      ['en', 'en-US', resolve(enDir, '14-installer.png')],
      ['zh', 'zh-CN', resolve(zhDir, '14-installer.png')],
    ]) {
      const ctx = await headless.newContext({ viewport: { width: 860, height: 600 }, deviceScaleFactor: 2 });
      const instPage = await ctx.newPage();
      await instPage.addInitScript((loc) => {
        window.localStorage.setItem('endfield.studio.installer.language', loc);
        window.localStorage.setItem('endfield.studio.installer.theme', 'light');
        window.localStorage.setItem('endfield.studio.installer.preset', 'obsidian');
      }, locale);
      await instPage.goto(installerUrl, { waitUntil: 'networkidle' });
      await instPage.waitForTimeout(250);
      const langLabel = locale === 'en-US' ? /^English$/ : /^简体中文$/;
      const langBtn = instPage.locator('button').filter({ hasText: langLabel }).first();
      if (await langBtn.isVisible().catch(() => false)) {
        await langBtn.click();
      }
      await instPage.waitForTimeout(300);
      await instPage.screenshot({ path: outPath });
      console.log(`SHOT [${lang}] 14-installer.png`);
      await ctx.close();
    }
  } finally {
    await headless.close();
  }
}

try {
  await waitCondition(
    async () => (await page.locator('[data-testid="studio-titlebar"]').count()) > 0,
    'titlebar mounted',
    20000,
  );
  await page.evaluate(() => {
    window.localStorage.setItem('gb.nsfwMode', 'hide');
    window.localStorage.setItem('viewer.preferences.showPerf', 'false');
    window.localStorage.setItem('viewer.preferences.showProps', 'true');
    window.localStorage.setItem('viewer.preferences.useCameraTracks', 'true');
    window.localStorage.setItem('viewer.preferences.motionOpen', 'true');
    window.localStorage.setItem('viewer.preferences.muted', 'true');
    window.localStorage.setItem('viewer.preferences.backdropId', '"studio-light"');
  });

  // Capture English suite first -> docs/screenshots/*.png
  await captureDesktopSuite('en', enDir);
  // Capture Simplified Chinese suite second -> docs/screenshots/zh/*.png (also leaves app in zh-CN!)
  await captureDesktopSuite('zh', zhDir);
  // Capture redesigned v1.2.0 Windows Custom Installer in both EN & ZH.
  await captureInstallerShots();

  console.log('DONE');
} finally {
  await browser.close();
}
