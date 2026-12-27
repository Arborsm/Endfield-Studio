import { type MutableRefObject, useEffect, useState } from 'react';
import type { PerfStats } from '../../viewer/EffScene';

export interface ViewerPerfHudProps {
  firstRenderMs: number | null;
  report: MutableRefObject<((value: PerfStats) => void) | null>;
}

export function ViewerPerfHud({ firstRenderMs, report }: ViewerPerfHudProps) {
  const [perfStats, setPerfStats] = useState<PerfStats | null>(null);

  useEffect(() => {
    report.current = setPerfStats;
    return () => {
      report.current = null;
    };
  }, [report]);

  if (!perfStats) {
    return null;
  }

  return (
    <div
      className="wf-glass wf-perf"
      style={{
        borderRadius: 8,
        padding: '9px 12px',
        fontFamily: 'Consolas, "Cascadia Mono", monospace',
        fontSize: 11,
        lineHeight: 1.5,
        minWidth: 208,
      }}
    >
      <div style={{ display: 'grid', gridTemplateColumns: '64px 1fr', gap: '0 8px' }}>
        <span style={{ opacity: 0.6 }}>frame</span>
        <span>
          {perfStats.frameAvgMs.toFixed(1)} avg · {perfStats.frameP95Ms.toFixed(1)} p95 ms
        </span>
        <span style={{ opacity: 0.6 }}>fps</span>
        <span>{perfStats.fps}</span>
        <span style={{ opacity: 0.6 }}>cpu</span>
        <span>{perfStats.cpuMs.toFixed(1)} ms</span>
        <span style={{ opacity: 0.6 }}>gpu</span>
        <span>{perfStats.gpuMs === null ? 'N/A' : `${perfStats.gpuMs.toFixed(1)} ms`}</span>
        <span style={{ opacity: 0.6 }}>draws</span>
        <span>
          {perfStats.drawCalls} · {(perfStats.triangles / 1000).toFixed(1)} k tris
        </span>
        <span style={{ opacity: 0.6 }}>memory</span>
        <span>
          {perfStats.geometries} geo · {perfStats.textures} tex · {perfStats.programs} prog
        </span>
        <span style={{ opacity: 0.6 }}>canvas</span>
        <span>
          {perfStats.width}×{perfStats.height} @{perfStats.dpr.toFixed(1)}x
        </span>
        <span style={{ opacity: 0.6 }}>load</span>
        <span>{firstRenderMs != null ? `${(firstRenderMs / 1000).toFixed(2)} s` : '—'}</span>
      </div>
    </div>
  );
}
