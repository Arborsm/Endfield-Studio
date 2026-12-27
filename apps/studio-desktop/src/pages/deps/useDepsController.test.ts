// @vitest-environment jsdom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import * as rpc from '../../rpc/client';
import type { DepProbeEntry, ModuleUpdateInfo } from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import { useDepsController } from './useDepsController';

interface TestedControls {
  deps: Record<string, DepProbeEntry> | null;
  installJobs: Record<string, string>;
  updatesByKey: Record<string, ModuleUpdateInfo>;
  runAction: (key: string, action: string) => Promise<void>;
  installAll: () => Promise<void>;
  probe: () => Promise<void>;
}

let ctl: TestedControls;
let finish: (event: unknown) => void;
let unmount: () => void;
let pending: Array<(value: unknown) => void>;
let updates: Array<(value: unknown) => void>;
let onDisk: boolean;

function Controls() {
  ctl = useDepsController();
  return null;
}

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: vi.fn() });
  useAppStore.setState({ activeEcosystem: 'eff', updateReport: null, dropToast: null });
  pending = [];
  updates = [];
  onDisk = false;
  vi.spyOn(rpc, 'onNotification').mockImplementation((method, handler) => {
    if (method === 'job.done') finish = handler;
    return vi.fn();
  });
  // Deferred responses exercise out-of-order RPC delivery on the ES2022 target.
  vi.spyOn(rpc, 'call').mockImplementation(async (method, params) => {
    if (method === 'deps.list') {
      if (params && typeof params === 'object' && 'force' in params && params.force) {
        return { deps: { shared_tools: { ok: onDisk } } };
      }
      return new Promise((resolve) => pending.push(resolve));
    }
    if (method === 'app.checkUpdates') return new Promise((resolve) => updates.push(resolve));
    if (method === 'deps.install') return { jobId: 'installer' };
    return {};
  });
  const root = createRoot(document.createElement('div'));
  unmount = () => act(() => root.unmount());
  await act(async () => { root.render(createElement(Controls)); });
});

afterEach(() => {
  unmount();
  useAppStore.setState(useAppStore.getInitialState(), true);
  useJobStore.setState(useJobStore.getInitialState(), true);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('applies the verified install immediately despite unrelated progress and a late startup probe', async () => {
  await act(async () => { await ctl.runAction('shared_tools', 'install-shared-tools'); });
  act(() => {
    finish({ kind: 'convert', jobId: 'another', status: 'done' });
    finish({ kind: 'deps', jobId: 'installer', status: 'done' });
    useJobStore.getState().upsertJob({ jobId: 'other', status: 'running', progress: { percent: 24 } });
  });
  expect(pending).toHaveLength(2);
  await act(async () => { pending[1]({ deps: { shared_tools: { ok: true } } }); });
  expect(ctl.deps?.shared_tools.ok).toBe(true);
  expect(ctl.installJobs.shared_tools).toBeUndefined();
  await act(async () => { pending[0]({ deps: { shared_tools: { ok: false } } }); });
  expect(ctl.deps?.shared_tools.ok).toBe(true);
});

it('manual probing sees a new disk install and discards the old update report', async () => {
  await act(async () => { pending[0]({ deps: { shared_tools: { ok: false } } }); });
  onDisk = true;
  await act(async () => { await ctl.probe(); });
  expect(ctl.deps?.shared_tools.ok).toBe(true);
  await act(async () => { updates[1]({ modules: [{ key: 'shared_tools', has_update: false }] }); });
  await act(async () => { updates[0]({ modules: [{ key: 'shared_tools', has_update: true }] }); });
  expect(ctl.updatesByKey.shared_tools.has_update).toBe(false);
});

it('refreshes every affected card after a batch failure and shows the verification reason', async () => {
  await act(async () => { pending[0]({ deps: { shared_tools: { ok: false }, blender: { ok: false } } }); });
  await act(async () => { await ctl.installAll(); });
  expect(ctl.installJobs.shared_tools).toBe('installer');
  act(() => finish({ jobId: 'installer', kind: 'deps', status: 'error', error: 'Missing nativepack' }));
  await act(async () => { pending[1]({ deps: { shared_tools: { ok: false }, blender: { ok: true } } }); });
  expect(ctl.installJobs).toEqual({});
  expect(ctl.deps?.blender.ok).toBe(true);
  expect(ctl.deps?.shared_tools.ok).toBe(false);
  expect(useAppStore.getState().dropToast?.message).toContain('Missing nativepack');
});

it('refreshes on cancellation even when the install started before the page mounted', async () => {
  act(() => finish({ jobId: 'previous', kind: 'deps', status: 'cancelled' }));
  await act(async () => { pending[1]({ deps: { eff_addon: { ok: true } } }); });
  expect(ctl.deps?.eff_addon.ok).toBe(true);
  expect(useAppStore.getState().dropToast).toBeNull();
});
