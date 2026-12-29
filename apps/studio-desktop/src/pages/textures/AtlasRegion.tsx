import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { call } from '../../rpc/client';
import type { TextureFrame, TextureRule } from '../../rpc/schema';

export function TargetPreview({ src, rule, alt }: { src: string; rule: TextureRule; alt: string }) {
  const values = rule.uv?.split(',').map(Number);
  if (!values || values.length !== 4 || !values.every(Number.isFinite))
    return <img className="tx-preview" src={src} alt={alt} />;
  const [u, v, w, h] = values;
  // Unity uses the bottom left as the UV origin. Negative dimensions flip the sample.
  const x = Math.min(u, u + w) * rule.width;
  const y = (1 - Math.max(v, v + h)) * rule.height;
  const width = Math.abs(w) * rule.width,
    height = Math.abs(h) * rule.height;
  return (
    <svg
      className="tx-preview"
      role="img"
      aria-label={`${alt} · UV 可见区域`}
      viewBox={`0 0 ${rule.width} ${rule.height}`}
    >
      <image href={src} width={rule.width} height={rule.height} preserveAspectRatio="none" />
      <svg width={rule.width} height={rule.height} overflow="hidden">
        <rect x={x} y={y} width={width} height={height} className="tx-outline" />
      </svg>
    </svg>
  );
}

export function AtlasRegion({
  id,
  frame,
  apply,
  sheet,
}: {
  id: string;
  frame: TextureFrame;
  sheet?: { preview: string; width: number; height: number };
  apply: (region?: TextureFrame['region']) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const origin = useRef<number[] | null>(null);
  const [open, show] = useState(false);
  const [src, set] = useState('');
  const [error, fail] = useState('');
  const { width, height } = frame;
  const [rect, select] = useState<number[]>([]);
  const [rotation, rotate] = useState(0);
  const [offset, move] = useState([0, 0]);
  const swapped = rotation === 90 || rotation === 270;
  const [x, y, w, h] = rect;
  const valid =
    rect.every(Number.isInteger) &&
    x >= 0 &&
    y >= 0 &&
    w > 0 &&
    h > 0 &&
    x + w <= width &&
    y + h <= height &&
    (!sheet ||
      (offset.every((n) => Number.isInteger(n) && n >= 0) &&
        offset[0] + (swapped ? h : w) <= sheet.width &&
        offset[1] + (swapped ? w : h) <= sheet.height)) &&
    w <= 8192 &&
    h <= 8192 &&
    w * h <= 16777216;
  useEffect(() => {
    if (!open) return;
    let live = true;
    set('');
    fail('');
    select(frame.region?.rect ?? [0, 0, sheet?.width ?? width, sheet?.height ?? height]);
    move([0, 0]);
    rotate(frame.region?.rotation ?? 0);
    dialog.current?.showModal();
    if (sheet) set(sheet.preview);
    else
      void call('textures.preview', { id, frame: { ...frame, region: undefined }, limit: 1440 })
        .then((value) => {
          if (live) set(value);
        })
        .catch((e) => {
          if (live) fail(String(e));
        });
    return () => {
      live = false;
      origin.current = null;
    };
  }, [id, frame, open, width, height, sheet]);
  function point(e: PointerEvent<SVGSVGElement>) {
    const bounds = e.currentTarget.getBoundingClientRect();
    return [
      Math.round(width * Math.max(0, Math.min(1, (e.clientX - bounds.left) / bounds.width))),
      Math.round(height * Math.max(0, Math.min(1, (e.clientY - bounds.top) / bounds.height))),
    ];
  }
  function drag(e: PointerEvent<SVGSVGElement>) {
    if (!origin.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    const [a, b] = origin.current,
      [c, d] = point(e);
    select([Math.min(a, c), Math.min(b, d), Math.abs(a - c), Math.abs(b - d)]);
  }
  return (
    <>
      <button onClick={() => show(true)}>框选区域</button>
      <dialog ref={dialog} className="tx-atlas" aria-label="图集区域" onClose={() => show(false)}>
        <strong>
          {frame.name} · {width} × {height}
        </strong>
        <p>拖动框选，或输入原图像素坐标。左上角为原点。</p>
        {src ? (
          <svg
            viewBox={`0 0 ${width} ${height}`}
            style={{ width: `min(100%, ${(54 * width) / height}vh)` }}
            onPointerDown={(e) => {
              if (!e.isPrimary || e.button !== 0) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              origin.current = point(e);
            }}
            onPointerMove={drag}
            onPointerUp={(e) => {
              drag(e);
              origin.current = null;
            }}
            onPointerCancel={() => {
              origin.current = null;
            }}
          >
            <image href={src} width={width} height={height} preserveAspectRatio="none" />
            {valid && <rect x={x} y={y} width={w} height={h} className="tx-outline" />}
          </svg>
        ) : (
          <p>{error || '正在读取图集…'}</p>
        )}
        <div className="tx-line">
          {['X', 'Y', '宽', '高'].map((label, i) => (
            <label key={label}>
              {label}{' '}
              <input
                type="number"
                min={i < 2 ? 0 : 1}
                value={rect[i] ?? ''}
                onChange={(e) => select(rect.map((n, j) => (i === j ? Number(e.target.value) : n)))}
              />
            </label>
          ))}
          <label>
            逆时针{' '}
            <select value={rotation} onChange={(e) => rotate(Number(e.target.value))}>
              {[0, 90, 180, 270].map((n) => (
                <option key={n} value={n}>
                  {n}°
                </option>
              ))}
            </select>
          </label>
        </div>
        {sheet && (
          <div className="tx-line">
            还原到 {sheet.width} × {sheet.height} 透明画布
            {['左边距', '上边距'].map((label, i) => (
              <label key={label}>
                {label}
                <input
                  type="number"
                  min={0}
                  value={offset[i]}
                  onChange={(e) =>
                    move(offset.map((v, j) => (i === j ? Number(e.target.value) : v)))
                  }
                />
              </label>
            ))}
          </div>
        )}
        {!valid && (
          <p role="alert">请选取图内有效区域，单边不超过 8192 像素，总面积不超过 16777216 像素。</p>
        )}
        <div className="tx-line">
          <button onClick={() => dialog.current?.close()}>取消</button>
          {!sheet && (
            <button
              onClick={() => {
                show(false);
                dialog.current?.close();
                apply();
              }}
            >
              使用整图
            </button>
          )}
          <button
            className="tx-primary"
            disabled={!valid || !src}
            onClick={() => {
              show(false);
              dialog.current?.close();
              apply({ rect, rotation, ...(sheet ? { offset } : {}) });
            }}
          >
            应用选区
          </button>
        </div>
      </dialog>
    </>
  );
}
