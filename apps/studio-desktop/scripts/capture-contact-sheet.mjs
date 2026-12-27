// Automated 6-tile (3x2) viewer Contact Sheet + Switch Effect Probe over WebView2 CDP.
//
// Requires: vite dev server on :3100 and studio-desktop.exe started with
// WEBVIEW2_USER_DATA_FOLDER=data/work/scratch/cdp-profile
// WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222
//
// Single package mode:
//   node apps/studio-desktop/scripts/capture-contact-sheet.mjs \
//     --package "E:/path/to/mod-eff" \
//     --out "E:/path/to/contact.png" \
//     [--preview "E:/path/to/original_preview.jpg"] \
//     [--meta "E:/path/to/contact.json"] \
//     [--switch-sheet "E:/path/to/switches.png"] \
//     [--max-switches 12] \
//     [--clip-time 1.2]
//
// Batch mode:
//   node apps/studio-desktop/scripts/capture-contact-sheet.mjs \
//     --batch "E:/path/to/batch.json" \
//     --out-dir "E:/path/to/contact-sheets"
//   where batch.json is an array of { id, packageDir, previewPath? } objects.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, dirname, extname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const sheetsDir = fileURLToPath(new URL('../../../data/work/scratch/contact-sheets/', import.meta.url));

function parseArgs(argv) {
  const out = { clipTime: 1.2, timeoutMs: 90000, maxSwitches: 12, probeSwitches: true };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--package') {
      out.packageDir = argv[++i];
    } else if (k === '--out') {
      out.outPng = argv[++i];
    } else if (k === '--preview') {
      out.previewPath = argv[++i];
    } else if (k === '--meta') {
      out.metaPath = argv[++i];
    } else if (k === '--switch-sheet') {
      out.switchSheet = argv[++i];
    } else if (k === '--batch') {
      out.batchPath = argv[++i];
    } else if (k === '--out-dir') {
      out.outDir = argv[++i];
    } else if (k === '--clip-time') {
      out.clipTime = Number(argv[++i]) || 1.2;
    } else if (k === '--timeout') {
      out.timeoutMs = Number(argv[++i]) || 90000;
    } else if (k === '--max-switches') {
      out.maxSwitches = Number(argv[++i]);
    } else if (k === '--no-probe-switches') {
      out.probeSwitches = false;
    } else if (k === '--all-switch-values') {
      out.allSwitchValues = true;
    }
  }
  return out;
}

function fileToDataUrl(filePath) {
  if (!filePath || !existsSync(filePath)) {
    return null;
  }
  const ext = extname(filePath).toLowerCase();
  const mime =
    ext === '.png'
      ? 'image/png'
      : ext === '.webp'
        ? 'image/webp'
        : ext === '.gif'
          ? 'image/gif'
          : 'image/jpeg';
  const b64 = readFileSync(filePath).toString('base64');
  return `data:${mime};base64,${b64}`;
}

async function waitFrames(page, count = 3) {
  await page.evaluate(
    (n) =>
      new Promise((resolveFrame) => {
        let left = n;
        const tick = () => {
          if (--left <= 0) {
            resolveFrame();
          } else {
            requestAnimationFrame(tick);
          }
        };
        requestAnimationFrame(tick);
      }),
    count,
  );
}

async function waitForViewerBridge(page, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const header = await page.locator('header').textContent().catch(() => '');
    if (/就绪|ready/i.test(header || '')) {
      break;
    }
    if (Date.now() > deadline) {
      break;
    }
    await page.waitForTimeout(300);
  }

  const alreadyMounted = await page.evaluate(() => Boolean(window.__studioViewer));
  if (!alreadyMounted) {
    await page.keyboard.press('Escape').catch(() => {});
    const tab = page.getByRole('tab', { name: /查看器|Viewer/ }).first();
    try {
      await tab.click({ timeout: 2500 });
    } catch {
      // Sidebar-nav shells (no tablist): click the viewer nav button instead.
      const navBtn = page.locator('button', { hasText: /3D 查看器|查看器|Viewer/ }).first();
      await navBtn.click({ timeout: 5000 });
    }
  }

  for (;;) {
    const ready = await page.evaluate(() => Boolean(window.__studioViewer));
    if (ready) {
      return;
    }
    if (Date.now() > deadline) {
      throw new Error('Timed out waiting for window.__studioViewer');
    }
    await page.waitForTimeout(250);
  }
}

function pickPreferredClip(state) {
  const featured = [];
  for (const grp of state.featuredClips || []) {
    for (const item of grp.items || []) {
      featured.push(item);
    }
  }
  const all = state.clips || [];
  const patterns = [/overview.*loop/i, /overview/i, /idle/i, /stand/i, /show/i, /loop/i];
  for (const re of patterns) {
    const hitF = featured.find((c) => re.test(`${c.label || ''} ${c.file || ''}`));
    if (hitF) {
      return { file: hitF.file, label: hitF.label || hitF.file };
    }
    const hitA = all.find((c) => re.test(`${c.name || ''} ${c.file || ''}`));
    if (hitA) {
      return { file: hitA.file, label: hitA.name || hitA.file };
    }
  }
  if (featured.length) {
    return { file: featured[0].file, label: featured[0].label || featured[0].file };
  }
  if (all.length) {
    return { file: all[0].file, label: all[0].name || all[0].file };
  }
  return null;
}

function listTestableSwitches(state, maxSwitches) {
  const vars = state.variables || {};
  const switches = state.switches || [];
  const seen = new Set();
  const out = [];
  for (const sw of switches) {
    const rawName = String(sw.variable || sw.var || sw.name || '').replace(/^\$/, '');
    if (!rawName || seen.has(rawName)) {
      continue;
    }
    seen.add(rawName);
    const cur = Number(vars[rawName] ?? sw.defaultValue ?? 0);
    const vals = Array.isArray(sw.values) ? sw.values.map(Number).filter(Number.isFinite) : [];
    const alts = vals.filter((v) => v !== cur);
    if (!alts.length) {
      alts.push(cur === 0 ? 1 : 0);
    }
    out.push({
      variable: rawName,
      label: String(sw.label || sw.name || rawName),
      defaultValue: cur,
      testedValue: alts[0],
      allValues: vals.length ? vals : [cur, alts[0]],
    });
  }
  if (!out.length) {
    for (const [rawKey, info] of Object.entries(state.constants || {})) {
      const name = rawKey.replace(/^\$/, '');
      if (!name || seen.has(name) || /lod|active|initialized/i.test(name)) {
        continue;
      }
      seen.add(name);
      const cur = Number(vars[name] ?? info?.value ?? 0);
      const alt = cur === 0 ? 1 : 0;
      out.push({
        variable: name,
        label: name,
        defaultValue: cur,
        testedValue: alt,
        allValues: [cur, alt],
      });
    }
  }
  if (maxSwitches > 0 && out.length > maxSwitches) {
    return out.slice(0, maxSwitches);
  }
  return out;
}

async function computePixelDiffPct(page, dataUrlA, dataUrlB) {
  if (!dataUrlA || !dataUrlB) {
    return 0;
  }
  return await page.evaluate(
    async ({ a, b }) => {
      const load = (src) =>
        new Promise((res) => {
          const img = new Image();
          img.onload = () => res(img);
          img.onerror = () => res(null);
          img.src = src;
        });
      const [ia, ib] = await Promise.all([load(a), load(b)]);
      if (!ia || !ib) {
        return 0;
      }
      const w = 256;
      const h = Math.max(1, Math.round((ia.height / Math.max(1, ia.width)) * w));
      const ca = document.createElement('canvas');
      const cb = document.createElement('canvas');
      ca.width = cb.width = w;
      ca.height = cb.height = h;
      const xa = ca.getContext('2d', { willReadFrequently: true });
      const xb = cb.getContext('2d', { willReadFrequently: true });
      xa.drawImage(ia, 0, 0, w, h);
      xb.drawImage(ib, 0, 0, w, h);
      const da = xa.getImageData(0, 0, w, h).data;
      const db = xb.getImageData(0, 0, w, h).data;
      let changed = 0;
      const total = w * h;
      for (let i = 0; i < da.length; i += 4) {
        const dr = Math.abs(da[i] - db[i]);
        const dg = Math.abs(da[i + 1] - db[i + 1]);
        const dbv = Math.abs(da[i + 2] - db[i + 2]);
        if (dr + dg + dbv > 18) {
          changed++;
        }
      }
      return Number(((changed / total) * 100).toFixed(3));
    },
    { a: dataUrlA, b: dataUrlB },
  );
}

async function compositeGrid(
  page,
  headerText,
  subHeaderText,
  hasError,
  tiles,
  cols = 3,
  tileW = 640,
  tileH = 603,
) {
  return await page.evaluate(
    async ({ header, subHeader, errorFlag, items, cCount, tw, th }) => {
      const colsN = Math.max(1, cCount);
      const rowsN = Math.max(1, Math.ceil(items.length / colsN));
      const headerH = 74;
      const canvas = document.createElement('canvas');
      canvas.width = colsN * tw;
      canvas.height = headerH + rowsN * th;
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#11151d';
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      ctx.fillStyle = errorFlag ? '#4a1b22' : '#181e2a';
      ctx.fillRect(0, 0, canvas.width, headerH);
      ctx.fillStyle = '#f3f6fc';
      ctx.font = '600 22px "Segoe UI", system-ui, sans-serif';
      ctx.fillText(header, 20, 32, canvas.width - 40);
      ctx.fillStyle = errorFlag ? '#ffb4bd' : '#9fb0c8';
      ctx.font = '400 15px "Segoe UI", system-ui, sans-serif';
      ctx.fillText(subHeader, 20, 58, canvas.width - 40);

      const loadImg = (url) =>
        new Promise((res) => {
          if (!url) {
            return res(null);
          }
          const img = new Image();
          img.onload = () => res(img);
          img.onerror = () => res(null);
          img.src = url;
        });

      for (let i = 0; i < items.length; i++) {
        const item = items[i];
        const col = i % colsN;
        const row = Math.floor(i / colsN);
        const x = col * tw;
        const y = headerH + row * th;

        ctx.fillStyle = '#1a202c';
        ctx.fillRect(x + 2, y + 2, tw - 4, th - 4);

        const img = await loadImg(item.dataUrl);
        if (img) {
          const pad = 4;
          const boxW = tw - pad * 2;
          const boxH = th - pad * 2;
          const scale = Math.min(boxW / img.width, boxH / img.height);
          const dw = Math.round(img.width * scale);
          const dh = Math.round(img.height * scale);
          const dx = x + pad + Math.round((boxW - dw) / 2);
          const dy = y + pad + Math.round((boxH - dh) / 2);
          ctx.drawImage(img, dx, dy, dw, dh);
        } else {
          ctx.fillStyle = '#8b9ab0';
          ctx.font = '500 18px "Segoe UI", system-ui, sans-serif';
          ctx.fillText('(capture unavailable)', x + 24, y + th / 2);
        }

        const label = item.label || `Tile ${i + 1}`;
        ctx.font = '600 15px "Segoe UI", system-ui, sans-serif';
        const textW = ctx.measureText(label).width;
        ctx.fillStyle = item.warn ? 'rgba(130, 24, 38, 0.88)' : 'rgba(13, 17, 24, 0.78)';
        ctx.fillRect(x + 12, y + 12, Math.min(tw - 24, textW + 22), 30);
        ctx.fillStyle = item.warn ? '#ffd7dc' : '#eef3fc';
        ctx.fillText(label, x + 23, y + 32, tw - 44);
      }

      return canvas.toDataURL('image/png');
    },
    {
      header: headerText,
      subHeader: subHeaderText,
      errorFlag: hasError,
      items: tiles,
      cCount: cols,
      tw: tileW,
      th: tileH,
    },
  );
}

async function captureOne(page, spec, opts) {
  const started = Date.now();
  const pkgPath = resolve(spec.packageDir);
  const outPng = resolve(spec.outPng);
  const metaPath = resolve(spec.metaPath || outPng.replace(/\.png$/i, '') + '.json');
  mkdirSync(dirname(outPng), { recursive: true });
  mkdirSync(dirname(metaPath), { recursive: true });

  const pageErrors = [];
  const onPageErr = (err) => pageErrors.push(String(err));
  page.on('pageerror', onPageErr);

  try {
    await page.evaluate(() => {
      try {
        window.localStorage.setItem('viewer.autoPlayDefaultClip', '0');
      } catch {
        // Ignore storage errors.
      }
      window.__studioViewer.setHudVisible(false);
      window.__studioViewer.setTurntable(false);
      window.__studioViewer.setCameraFrozen(false);
    });

    await page.evaluate(
      async ({ p, timeoutMs }) => {
        await Promise.race([
          window.__studioViewer.loadPackage({ path: p }),
          new Promise((res) => setTimeout(res, timeoutMs)),
        ]);
      },
      { p: pkgPath, timeoutMs: opts.timeoutMs },
    );

    const loadDeadline = Date.now() + 15000;
    let state = null;
    for (;;) {
      state = await page.evaluate(() => window.__studioViewer.getState());
      const matsDone =
        state.loadProgress.phase === '' ||
        (state.loadProgress.total > 0 && state.loadProgress.done >= state.loadProgress.total);
      if (!state.loading && matsDone) {
        break;
      }
      if (Date.now() > loadDeadline) {
        break;
      }
      await page.waitForTimeout(200);
    }
    await waitFrames(page, 6);
    await page.evaluate(() => window.__studioViewer.resetVariables());
    await waitFrames(page, 3);

    const captureTile = async (label, actionFn, arg) => {
      if (actionFn) {
        await page.evaluate(actionFn, arg);
        await waitFrames(page, 4);
      }
      const dataUrl = await page.evaluate(() => window.__studioViewer.capturePng(1));
      return { label, dataUrl };
    };

    const tiles = [];
    // 1. Front Rest
    const frontTile = await captureTile('1. Front (Rest)', () => {
      window.__studioViewer.stopClip();
      window.__studioViewer.setCameraPreset('full', false);
    });
    tiles.push(frontTile);
    const baselineState = await page.evaluate(() => window.__studioViewer.getState());

    // 2. Back Rest
    tiles.push(
      await captureTile('2. Back (Rest)', () => {
        window.__studioViewer.setCameraPreset('back', false);
      }),
    );

    // 3. Face / Upper Closeup
    tiles.push(
      await captureTile('3. Face Closeup', () => {
        window.__studioViewer.setCameraPreset('face', false);
      }),
    );

    // 4. Animated Mid-Frame
    const clipCatDeadline = Date.now() + 15000;
    for (;;) {
      state = await page.evaluate(() => window.__studioViewer.getState());
      if (
        (!state.loadingClips && state.clips && state.clips.length > 0) ||
        (!state.loadingClips && !state.matchedCharacter) ||
        Date.now() > clipCatDeadline
      ) {
        break;
      }
      await page.waitForTimeout(250);
    }
    const chosenClip = pickPreferredClip(state);
    let usedClipLabel = 'none';
    if (chosenClip) {
      usedClipLabel = chosenClip.label;
      await page.evaluate((file) => {
        void window.__studioViewer.selectClip(file);
      }, chosenClip.file);
      const clipDeadline = Date.now() + 25000;
      await page.waitForTimeout(200);
      for (;;) {
        const st = await page.evaluate(() => window.__studioViewer.getState());
        if (!st.loadingClipFile && (st.playback?.active || st.clipStatus?.startsWith('clip error'))) {
          break;
        }
        if (Date.now() > clipDeadline) {
          break;
        }
        await page.waitForTimeout(250);
      }
      const stAfterClip = await page.evaluate(() => window.__studioViewer.getState());
      const dur = Number(stAfterClip.playback?.duration || 2.5);
      const seekSec = Math.min(opts.clipTime, Math.max(0.2, dur * 0.4));
      tiles.push(
        await captureTile(
          `4. Anim (${chosenClip.label} @ ${seekSec.toFixed(2)}s)`,
          (sec) => {
            window.__studioViewer.seekClip(sec, true);
            window.__studioViewer.setCameraPreset('full', false);
          },
          seekSec,
        ),
      );
      await page.evaluate(() => window.__studioViewer.stopClip());
      await waitFrames(page, 2);
    } else {
      tiles.push(
        await captureTile('4. Left (No Clips)', () => {
          window.__studioViewer.setCameraPreset('left', false);
        }),
      );
    }

    // 5. Switch Effect Probe
    const testableSwitches = opts.probeSwitches
      ? listTestableSwitches(baselineState, opts.maxSwitches)
      : [];
    const switchProbe = [];
    const switchGridTiles = [];
    let bestSwitchTile = null;
    let bestSwitchScore = -1;

    if (testableSwitches.length) {
      await page.evaluate(() => {
        window.__studioViewer.stopClip();
        window.__studioViewer.resetVariables();
        window.__studioViewer.setCameraPreset('full', false);
      });
      await waitFrames(page, 3);

      const probeBaseline = await page.evaluate(() => ({
        state: window.__studioViewer.getState(),
        png: window.__studioViewer.capturePng(1),
      }));
      const beforeNames = new Set(probeBaseline.state.visiblePartNames);
      const probes = opts.allSwitchValues
        ? testableSwitches.flatMap((sw) =>
            [...new Set(sw.allValues)]
              .filter((value) => value !== sw.defaultValue)
              .map((testedValue) => ({ ...sw, testedValue })),
          )
        : testableSwitches;
      for (const sw of probes) {
        await page.evaluate(
          ({ variable, value }) => {
            window.__studioViewer.stopClip();
            window.__studioViewer.resetAndSetVariable(variable, value);
            window.__studioViewer.setCameraPreset('full', false);
          },
          { variable: sw.variable, value: sw.testedValue },
        );
        await waitFrames(page, 3);
        const swState = await page.evaluate(() => window.__studioViewer.getState());
        const swUrl = await page.evaluate(() => window.__studioViewer.capturePng(1));
        const pixelDiffPct = await computePixelDiffPct(page, probeBaseline.png, swUrl);
        const hasNames =
          Array.isArray(probeBaseline.state.visiblePartNames) &&
          Array.isArray(swState.visiblePartNames);
        const afterNames = new Set(swState.visiblePartNames);
        const added = hasNames ? [...afterNames].filter((name) => !beforeNames.has(name)) : [];
        const removed = hasNames ? [...beforeNames].filter((name) => !afterNames.has(name)) : [];
        const before = hasNames ? beforeNames.size : probeBaseline.state.visiblePartsCount;
        const after = hasNames ? afterNames.size : swState.visiblePartsCount;
        const visDelta = Math.abs(after - before);
        const effective =
          added.length > 0 || removed.length > 0 || visDelta > 0 || pixelDiffPct >= 0.05;
        const entry = {
          variable: sw.variable,
          label: sw.label,
          defaultValue: sw.defaultValue,
          testedValue: sw.testedValue,
          visiblePartsBefore: before,
          visiblePartsAfter: after,
          visiblePartsAdded: hasNames ? added : null,
          visiblePartsRemoved: hasNames ? removed : null,
          visiblePartsDelta: visDelta,
          pixelDiffPct,
          effective,
        };
        switchProbe.push(entry);
        switchGridTiles.push({
          label: `${sw.label}=${sw.testedValue} (${effective ? `diff ${pixelDiffPct}%` : 'NO-OP'})`,
          dataUrl: swUrl,
          warn: !effective,
        });
        const score = pixelDiffPct + visDelta * 2;
        if (score > bestSwitchScore) {
          bestSwitchScore = score;
          bestSwitchTile = {
            label: effective
              ? `5. Switch: ${sw.label}=${sw.testedValue} (diff ${pixelDiffPct}%)`
              : `5. Switch NO-OP: ${sw.label}=${sw.testedValue}`,
            dataUrl: swUrl,
            warn: !effective,
          };
        }
      }
      await page.evaluate(() => window.__studioViewer.resetVariables());
      await waitFrames(page, 2);
    }

    if (bestSwitchTile) {
      tiles.push(bestSwitchTile);
    } else {
      tiles.push(
        await captureTile('5. Left Side', () => {
          window.__studioViewer.setCameraPreset('left', false);
        }),
      );
    }

    // 6. Source Preview or Right Side
    const previewDataUrl = fileToDataUrl(spec.previewPath);
    if (previewDataUrl) {
      tiles.push({ label: '6. Original Mod Preview', dataUrl: previewDataUrl });
    } else {
      tiles.push(
        await captureTile('6. Right Side', () => {
          window.__studioViewer.setCameraPreset('right', false);
        }),
      );
    }

    const effectiveSwitches = switchProbe.filter((s) => s.effective).length;
    const noopSwitches = switchProbe.filter((s) => !s.effective).length;
    const finalState = await page.evaluate(() => window.__studioViewer.getState());
    const perf = finalState.perfStats || {};
    const headerText = `${spec.id || basename(pkgPath)}   [char: ${finalState.matchedCharacter || 'unknown'}]`;
    const switchSummary = switchProbe.length
      ? `switches: ${effectiveSwitches}/${switchProbe.length} effective` +
        (noopSwitches ? ` (${noopSwitches} NO-OP)` : '')
      : `switches: ${(finalState.switches || []).length}`;
    const subHeaderText = finalState.error
      ? `ERROR: ${finalState.error}`
      : `parts: ${finalState.visiblePartsCount}/${finalState.partsCount}  |  tris: ${perf.triangles ?? '?'}  |  draws: ${perf.drawCalls ?? '?'}  |  tex: ${perf.textures ?? '?'}  |  ${switchSummary}  |  clip: ${usedClipLabel}`;

    const sheetUrl = await compositeGrid(
      page,
      headerText,
      subHeaderText,
      Boolean(finalState.error) || (switchProbe.length > 0 && effectiveSwitches === 0),
      tiles,
      3,
      640,
      603,
    );
    const pngBuf = Buffer.from(sheetUrl.replace(/^data:image\/png;base64,/, ''), 'base64');
    writeFileSync(outPng, pngBuf);

    let switchSheetOut = null;
    if (spec.switchSheet && switchGridTiles.length) {
      switchSheetOut = resolve(spec.switchSheet);
      mkdirSync(dirname(switchSheetOut), { recursive: true });
      const swCols = Math.min(4, Math.max(2, Math.ceil(Math.sqrt(switchGridTiles.length))));
      const swSheetUrl = await compositeGrid(
        page,
        `${spec.id || basename(pkgPath)} - Switch Matrix (${effectiveSwitches}/${switchProbe.length} effective)`,
        'Baseline front compared against each switch toggled to its alternate state',
        noopSwitches > 0 && effectiveSwitches === 0,
        switchGridTiles,
        swCols,
        480,
        452,
      );
      writeFileSync(
        switchSheetOut,
        Buffer.from(swSheetUrl.replace(/^data:image\/png;base64,/, ''), 'base64'),
      );
    }

    const meta = {
      id: spec.id || basename(pkgPath),
      packageDir: pkgPath,
      outPng,
      switchSheet: switchSheetOut,
      previewPath: spec.previewPath || null,
      elapsedMs: Date.now() - started,
      error: finalState.error || '',
      matchedCharacter: finalState.matchedCharacter || '',
      partsCount: finalState.partsCount,
      visiblePartsCount: finalState.visiblePartsCount,
      switchesCount: (finalState.switches || []).length,
      probedSwitchesCount: new Set(switchProbe.map((s) => s.variable)).size,
      effectiveSwitchesCount: new Set(
        switchProbe.filter((s) => s.effective).map((s) => s.variable),
      ).size,
      noopSwitchesCount: testableSwitches.filter(
        (sw) =>
          switchProbe.some((s) => s.variable === sw.variable) &&
          !switchProbe.some((s) => s.variable === sw.variable && s.effective),
      ).length,
      probedStatesCount: switchProbe.length,
      effectiveStatesCount: effectiveSwitches,
      noopStatesCount: noopSwitches,
      switchProbe,
      clipsCount: (finalState.clips || []).length,
      usedClip: usedClipLabel,
      perfStats: perf,
      tiles: tiles.map((t) => ({ label: t.label, ok: Boolean(t.dataUrl), warn: Boolean(t.warn) })),
      pageErrors,
    };
    writeFileSync(metaPath, JSON.stringify(meta, null, 2), 'utf-8');
    console.log(
      `CAPTURED ${meta.id} -> ${outPng} (${meta.elapsedMs}ms, parts=${meta.visiblePartsCount}/${meta.partsCount}, tris=${perf.triangles ?? '?'}, switches=${effectiveSwitches}/${switchProbe.length} effective)`,
    );
    return meta;
  } finally {
    page.off('pageerror', onPageErr);
  }
}

const args = parseArgs(process.argv.slice(2));
if (!args.packageDir && !args.batchPath) {
  console.error(
    'Usage: node capture-contact-sheet.mjs --package <dir> --out <png> | --batch <json> --out-dir <dir>',
  );
  process.exit(2);
}

const endpoint = process.env.CDP_ENDPOINT || 'http://127.0.0.1:9222';
const browser = await chromium.connectOverCDP(endpoint);
const contexts = browser.contexts();
const page =
  contexts.flatMap((c) => c.pages()).find((p) => p.url().includes('localhost:3100')) ||
  contexts[0]?.pages()[0];

if (!page) {
  console.error('FAIL no Studio Desktop page found on CDP endpoint', endpoint);
  process.exit(1);
}

try {
  await page.setViewportSize({ width: 1360, height: 860 }).catch(() => {});
  await waitForViewerBridge(page, 25000);

  if (args.batchPath) {
    const entries = JSON.parse(readFileSync(resolve(args.batchPath), 'utf-8'));
    const outDir = resolve(args.outDir || sheetsDir);
    mkdirSync(outDir, { recursive: true });
    const summary = [];
    for (const item of entries) {
      const id = item.id || basename(item.packageDir);
      const meta = await captureOne(
        page,
        {
          id,
          packageDir: item.packageDir,
          previewPath: item.previewPath,
          outPng: resolve(outDir, `${id}.png`),
          metaPath: resolve(outDir, `${id}.json`),
          switchSheet: item.switchSheet ? resolve(outDir, `${id}_switches.png`) : undefined,
        },
        args,
      );
      summary.push(meta);
    }
    writeFileSync(resolve(outDir, '_batch_summary.json'), JSON.stringify(summary, null, 2), 'utf-8');
    console.log(`BATCH_DONE count=${summary.length}`);
  } else {
    await captureOne(
      page,
      {
        id: basename(args.packageDir),
        packageDir: args.packageDir,
        previewPath: args.previewPath,
        outPng: args.outPng || resolve(sheetsDir, `${basename(args.packageDir)}.png`),
        metaPath: args.metaPath,
        switchSheet: args.switchSheet,
      },
      args,
    );
  }
} finally {
  await browser.close();
}
