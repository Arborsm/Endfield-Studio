/**
 * Batch cover generation: consumes a `coverBatchRequest` staged by the Mod
 * Library, then loads each coverless package in turn, frames it with the
 * dedicated 4:3 cover shot and saves the capture through `viewer.savePreview`.
 *
 * Pose determinism: stopClip() restores every bone to its stored rest pose, so
 * captures are reproducible even when a default clip auto-plays during load.
 * The camera is frozen for the whole batch so a stray drag cannot ruin a
 * capture mid-run, and restored afterwards.
 *
 * Re-entry: effect re-runs must never kill an in-flight batch (clearing the
 * store request at the end of a run re-fires this effect, so a cleanup-based
 * kill switch would murder the run it belongs to). Instead the request nonce
 * guards re-entry — StrictMode double-invokes and store-write re-renders both
 * degrade to a no-op — and the only abort signals are the Cancel button and
 * viewer unmount, tracked in refs the loop checks between steps.
 */
import { type RefObject, useCallback, useEffect, useRef, useState } from 'react';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import type { EffSceneHandle } from '../../viewer/EffScene';
import type { DescribePackageParams, PackageModel, ViewerLoadProgress } from './types';

export interface CoverBatchProgress {
  phase: 'running' | 'done' | 'canceled';
  index: number;
  total: number;
  currentName: string;
  succeeded: number;
  failed: string[];
}

const delay = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));

export function useCoverBatch({
  sceneHandle,
  loadPackage,
  loadProgress,
  backdropCss,
  cameraFrozen,
  freezeView,
}: {
  sceneHandle: RefObject<EffSceneHandle | null>;
  loadPackage: (
    params: DescribePackageParams,
    texSizeOverride?: number,
  ) => Promise<PackageModel | null | undefined>;
  loadProgress: ViewerLoadProgress;
  backdropCss: string;
  cameraFrozen: boolean;
  freezeView: (frozen: boolean) => void;
}) {
  const batchRequest = useAppStore((s) => s.coverBatchRequest);
  const setCoverBatchRequest = useAppStore((s) => s.setCoverBatchRequest);
  const [progress, setProgress] = useState<CoverBatchProgress | null>(null);
  const [returnTo, setReturnTo] = useState('/library');

  const runningNonceRef = useRef(0);
  const userCancelRef = useRef(false);
  const mountedRef = useRef(true);
  const cameraFrozenRef = useRef(cameraFrozen);
  cameraFrozenRef.current = cameraFrozen;
  const loadProgressRef = useRef(loadProgress);
  loadProgressRef.current = loadProgress;

  useEffect(() => {
    // StrictMode runs the cleanup once during mount, so the setup must restore
    // the flag — otherwise `mountedRef` stays false forever and every isDead()
    // check in the batch loop turns into a silent kill switch.
    mountedRef.current = true;
    return () => {
      // Navigating away mid-batch aborts the loop; the in-flight load finishes
      // harmlessly against the unmounted viewer.
      mountedRef.current = false;
    };
  }, []);

  const cancel = useCallback(() => {
    userCancelRef.current = true;
  }, []);

  const dismiss = useCallback(() => setProgress(null), []);

  useEffect(() => {
    if (!batchRequest || batchRequest.items.length === 0) {
      if (batchRequest) {
        setCoverBatchRequest(null);
      }
      return;
    }
    if (runningNonceRef.current === batchRequest.nonce) {
      // StrictMode replay or a re-render caused by the batch's own progress
      // writes — the loop for this request is already running.
      return;
    }
    runningNonceRef.current = batchRequest.nonce;
    userCancelRef.current = false;
    const items = batchRequest.items;
    setReturnTo(batchRequest.returnTo || '/library');
    const wasFrozen = cameraFrozenRef.current;
    const isDead = () => !mountedRef.current || userCancelRef.current;

    const settleScene = async () => {
      // Meshes mount and the first frames render within a few hundred ms of
      // loadPackage resolving; texture decodes are awaited inside the material
      // chain, so the progress counters only need a stability cross-check.
      const deadline = performance.now() + 8000;
      const minWait = performance.now() + 900;
      let stableReads = 0;
      while (performance.now() < deadline) {
        if (isDead()) {
          return;
        }
        const lp = loadProgressRef.current;
        const settled = lp.phase !== 'materials' || lp.done >= lp.total;
        if (settled && performance.now() >= minWait) {
          stableReads += 1;
          if (stableReads >= 2) {
            return;
          }
        } else {
          stableReads = 0;
        }
        await delay(240);
      }
    };

    const run = async () => {
      // Suppress clip autoplay for the whole batch: loadActorMotionAndFace
      // reads this flag when the package load starts, and a clip starting
      // after stopClip() would poison the capture with a random combat frame.
      let prevAutoPlay: string | null = null;
      try {
        prevAutoPlay = window.localStorage.getItem('viewer.autoPlayDefaultClip');
        window.localStorage.setItem('viewer.autoPlayDefaultClip', '0');
      } catch {
        // localStorage unavailable — captures may rarely catch a motion frame.
      }
      const failed: string[] = [];
      let succeeded = 0;
      const publish = (index: number, currentName: string) => {
        if (!isDead()) {
          setProgress({
            phase: 'running',
            index,
            total: items.length,
            currentName,
            succeeded,
            failed: [...failed],
          });
        }
      };
      try {
        // Yield once before touching the scene: useViewerPackage's unmount
        // cleanup bumps packageRequestRef, and React StrictMode replays that
        // cleanup during the very mount flush this effect runs in. Starting
        // the first load inside the flush guarantees it is superseded when the
        // describe RPC returns, so the loop must begin after the flush.
        await delay(0);
        if (isDead()) {
          return;
        }
        freezeView(true);
        for (let i = 0; i < items.length; i++) {
          if (isDead()) {
            break;
          }
          const item = items[i];
          publish(i, item.name);
          try {
            const params: DescribePackageParams = item.folder
              ? { folder: item.folder, inMods: item.inMods ?? true }
              : {
                  path: item.path ?? '',
                  ...(item.ecosystem ? { ecosystem: item.ecosystem } : {}),
                };
            // 1K textures are plenty for a 768px cover and skip multi-hundred-MB
            // 4K/8K decode chains, which dominates per-mod batch time.
            const model = await loadPackage(params, 1024);
            if (!model) {
              throw new Error('package load failed');
            }
            if (isDead()) {
              break;
            }
            await settleScene();
            if (isDead()) {
              break;
            }
            sceneHandle.current?.stopClip();
            sceneHandle.current?.frameCoverShot();
            await delay(450);
            const dataUrl = sceneHandle.current?.screenshot(backdropCss, 1);
            if (!dataUrl) {
              throw new Error('capture failed');
            }
            const targetDir = model.sourceDir || model.sourceFile || model.packageDir;
            if (!targetDir) {
              throw new Error('no package dir');
            }
            await call('viewer.savePreview', { packageDir: targetDir, dataUrl });
            succeeded += 1;
          } catch (err) {
            // The batch must not stop for one bad apple, but the reason matters
            // — surface it in the console so a systematic failure mode is
            // distinguishable from a single corrupt package.
            console.warn(`[coverBatch] ${item.name} failed:`, err);
            failed.push(item.name);
          }
        }
      } finally {
        freezeView(wasFrozen);
        try {
          if (prevAutoPlay === null) {
            window.localStorage.removeItem('viewer.autoPlayDefaultClip');
          } else {
            window.localStorage.setItem('viewer.autoPlayDefaultClip', prevAutoPlay);
          }
        } catch {
          // ignore — autoplay preference restore is best-effort
        }
        setCoverBatchRequest(null);
        runningNonceRef.current = 0;
      }
      if (!mountedRef.current) {
        return;
      }
      setProgress({
        phase: userCancelRef.current ? 'canceled' : 'done',
        index: items.length,
        total: items.length,
        currentName: '',
        succeeded,
        failed,
      });
    };

    void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batchRequest, setCoverBatchRequest]);

  return { progress, returnTo, cancel, dismiss };
}
