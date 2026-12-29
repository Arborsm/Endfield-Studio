/** Target UV preview renderer and Fluent Dialog interactive atlas region selector. */
import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CropIcon, RotateCcwIcon } from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TextureFrame, TextureRule } from '../../rpc/schema';

export function TargetPreview({ src, rule, alt }: { src: string; rule: TextureRule; alt: string }) {
  const { t } = useTranslation();
  const values = rule.uv?.split(',').map(Number);
  if (!values || values.length !== 4 || !values.every(Number.isFinite)) {
    return <img className="tx-preview-media" src={src} alt={alt} />;
  }
  const [u, v, w, h] = values;
  // Unity uses the bottom left as the UV origin. Negative dimensions flip the sample.
  const x = Math.min(u, u + w) * rule.width;
  const y = (1 - Math.max(v, v + h)) * rule.height;
  const width = Math.abs(w) * rule.width;
  const height = Math.abs(h) * rule.height;
  return (
    <svg
      className="tx-preview-media"
      role="img"
      aria-label={`${alt} · ${t('textures.uvVisibleArea', 'UV 可见区域')}`}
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
  buttonLabel,
}: {
  id: string;
  frame: TextureFrame;
  sheet?: { preview: string; width: number; height: number };
  apply: (region?: TextureFrame['region']) => void;
  buttonLabel?: string;
}) {
  const { t } = useTranslation();
  const origin = useRef<number[] | null>(null);
  const [open, setOpen] = useState(false);
  const [src, setSrc] = useState('');
  const [error, setError] = useState('');
  const { width, height } = frame;
  const [rect, setRect] = useState<number[]>([]);
  const [rotation, setRotation] = useState(0);
  const [offset, setOffset] = useState([0, 0]);

  const swapped = rotation === 90 || rotation === 270;
  const [x, y, w, h] = rect;
  const valid =
    rect.length === 4 &&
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
    setSrc('');
    setError('');
    setRect(frame.region?.rect ?? [0, 0, sheet?.width ?? width, sheet?.height ?? height]);
    setOffset(frame.region?.offset ?? [0, 0]);
    setRotation(frame.region?.rotation ?? 0);
    if (sheet) {
      setSrc(sheet.preview);
    } else {
      void call('textures.preview', { id, frame: { ...frame, region: undefined }, limit: 1440 })
        .then((value) => {
          if (live) setSrc(value);
        })
        .catch((e) => {
          if (live) setError(String(e));
        });
    }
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
    const [a, b] = origin.current;
    const [c, d] = point(e);
    setRect([Math.min(a, c), Math.min(b, d), Math.abs(a - c), Math.abs(b - d)]);
  }

  const resetSelection = () => {
    setRect([0, 0, sheet?.width ?? width, sheet?.height ?? height]);
    setRotation(0);
    setOffset([0, 0]);
  };

  return (
    <>
      <Button
        size="small"
        appearance={frame.region ? 'primary' : 'secondary'}
        icon={<CropIcon size={13} />}
        onClick={() => setOpen(true)}
      >
        {buttonLabel ??
          (frame.region
            ? t('textures.atlas.editRegion', '编辑选区')
            : t('textures.atlas.pickRegion', '框选区域'))}
      </Button>

      <Dialog
        open={open}
        onOpenChange={(_, data) => {
          if (!data.open) setOpen(false);
        }}
      >
        <DialogSurface className="tx-dialog-surface tx-dialog-lg">
          <DialogBody>
            <DialogTitle>
              <div className="tx-row">
                <span>{t('textures.atlas.title', '图集区域选取')}</span>
                <StatusPill tone="neutral">
                  {frame.name} · {width} × {height}
                </StatusPill>
              </div>
            </DialogTitle>
            <DialogContent className="tx-dialog-body">
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {t('textures.atlas.hint', '在画布上拖拽框选，或直接输入原图像素坐标（左上角为原点）。')}
              </Text>

              {src ? (
                <svg
                  className="tx-atlas-svg tx-checker"
                  viewBox={`0 0 ${width} ${height}`}
                  style={{ width: `min(100%, ${(50 * width) / Math.max(1, height)}vh)` }}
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
                  {valid ? <rect x={x} y={y} width={w} height={h} className="tx-outline" /> : null}
                </svg>
              ) : error ? (
                <StudioCard tone="warn" padding="12px">
                  <Text size={200}>{error}</Text>
                </StudioCard>
              ) : (
                <div className="tx-empty-state">
                  <Spinner size="small" />
                  <Text size={200}>{t('textures.atlas.loading', '正在读取图集预览…')}</Text>
                </div>
              )}

              <div className="tx-row" style={{ gap: 10 }}>
                {[
                  t('textures.atlas.x', 'X'),
                  t('textures.atlas.y', 'Y'),
                  t('textures.atlas.width', '宽'),
                  t('textures.atlas.height', '高'),
                ].map((label, i) => (
                  <label key={label} className="tx-field" style={{ width: 82 }}>
                    <span className="tx-field-label">{label}</span>
                    <input
                      type="number"
                      className="tx-num-input"
                      style={{ width: '100%' }}
                      min={i < 2 ? 0 : 1}
                      value={rect[i] ?? ''}
                      onChange={(e) =>
                        setRect(rect.map((n, j) => (i === j ? Number(e.target.value) : n)))
                      }
                    />
                  </label>
                ))}
                <div className="tx-field" style={{ width: 112 }}>
                  <span className="tx-field-label">{t('textures.atlas.rotation', '逆时针旋转')}</span>
                  <StudioSelect
                    ariaLabel={t('textures.atlas.rotation', '逆时针旋转')}
                    value={String(rotation)}
                    onChange={(v) => setRotation(Number(v))}
                    options={[0, 90, 180, 270].map((n) => ({ value: String(n), label: `${n}°` }))}
                  />
                </div>
                <div className="tx-spacer" />
                <Button
                  size="small"
                  appearance="subtle"
                  icon={<RotateCcwIcon size={13} />}
                  onClick={resetSelection}
                >
                  {t('textures.atlas.reset', '重置')}
                </Button>
              </div>

              {sheet ? (
                <StudioCard padding="10px 12px">
                  <div className="tx-row" style={{ gap: 12 }}>
                    <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                      {t('textures.atlas.restoreCanvas', '还原到 {{w}} × {{h}} 透明画布', {
                        w: sheet.width,
                        h: sheet.height,
                      })}
                    </Text>
                    {[
                      t('textures.atlas.offsetLeft', '左边距'),
                      t('textures.atlas.offsetTop', '上边距'),
                    ].map((label, i) => (
                      <label key={label} className="tx-row" style={{ gap: 6 }}>
                        <span className="tx-field-label">{label}</span>
                        <input
                          type="number"
                          className="tx-num-input"
                          min={0}
                          value={offset[i]}
                          onChange={(e) =>
                            setOffset(offset.map((v, j) => (i === j ? Number(e.target.value) : v)))
                          }
                        />
                      </label>
                    ))}
                  </div>
                </StudioCard>
              ) : null}

              {!valid ? (
                <StudioCard tone="warn" padding="9px 12px">
                  <Text size={200} role="alert">
                    {t(
                      'textures.atlas.invalidArea',
                      '请选取图内有效整数区域，单边不超过 8192 像素，总面积不超过 16777216 像素。',
                    )}
                  </Text>
                </StudioCard>
              ) : null}
            </DialogContent>
            <DialogActions>
              <Button onClick={() => setOpen(false)}>{t('common.cancel', '取消')}</Button>
              {!sheet ? (
                <Button
                  onClick={() => {
                    setOpen(false);
                    apply(undefined);
                  }}
                >
                  {t('textures.atlas.useWhole', '使用整图')}
                </Button>
              ) : null}
              <Button
                appearance="primary"
                disabled={!valid || !src}
                onClick={() => {
                  setOpen(false);
                  apply({ rect, rotation, ...(sheet ? { offset } : {}) });
                }}
              >
                {t('textures.atlas.apply', '应用选区')}
              </Button>
            </DialogActions>
          </DialogBody>
        </DialogSurface>
      </Dialog>
    </>
  );
}
