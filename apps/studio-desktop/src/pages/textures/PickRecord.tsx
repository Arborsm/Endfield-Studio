/** In-game picked control record card with candidate lookup, preview, export, and binding. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Spinner, Text } from '@fluentui/react-components';
import { CopyIcon, DownloadIcon, SearchIcon, TrashIcon } from '../../components/Icons';
import { StatusPill, StudioCard } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TextureAsset, TextureDetail, TextureRule } from '../../rpc/schema';
import { useJobStore } from '../../stores/jobStore';
import { atlasCandidate } from './geometry';
import { ConfirmDialog, type ConfirmDialogState } from './TextureDialogs';

export function PickRecord({
  pick,
  bind,
  remove,
}: {
  pick: TextureRule;
  bind: (target: TextureRule, original?: string) => void;
  remove: () => void;
}) {
  const { t } = useTranslation();
  const [rows, setRows] = useState<TextureAsset[]>([]);
  const [detail, setDetail] = useState<TextureDetail>();
  const [busy, setBusy] = useState(false);
  const [more, setMore] = useState(false);
  const [message, setMessage] = useState('');
  const [confirmState, setConfirmState] = useState<ConfirmDialogState | null>(null);
  const packed = pick.type === 'Sprite' && pick.texture === '';

  async function query(offset = 0, asset?: TextureAsset, save = false) {
    setBusy(true);
    setMessage('');
    if (!save) setDetail(undefined);
    try {
      const output = save ? (await call('app.pickDirectory', {})).path : undefined;
      if (save && !output) return;
      if (packed && asset) {
        const { assetId, version } = asset;
        const candidate = await call('textures.detail', { assetId, version, limit: 512 });
        if (!atlasCandidate(pick, candidate)) {
          throw new Error(
            t('textures.pick.candidateMismatch', '候选与拾取的名称、尺寸或几何信息不符。'),
          );
        }
        if (save && output) {
          const row = rows.find((r) => r.assetId === assetId && r.version === version);
          if (!row) {
            throw new Error(t('textures.pick.candidateStale', '候选已变化，请重新查找原图。'));
          }
          const job = await call('textures.batch', { assets: [row], output });
          useJobStore.getState().upsertJob({
            ...job,
            label: t('textures.pick.exportSpriteJob', '导出已选 Sprite'),
            kind: 'textures',
          });
          setMessage(
            t('textures.pick.submittedExport', '已提交 {{id}}.png，请在任务中心查看导出结果。', {
              id: assetId,
            }),
          );
        } else {
          setDetail(candidate);
        }
        return;
      }
      const result = await call(
        'textures.pick',
        asset
          ? {
              id: pick.id,
              assetId: asset.assetId,
              version: asset.version,
              output: output || undefined,
            }
          : { id: pick.id, offset },
      );
      if (Array.isArray(result)) {
        setRows(offset ? [...rows, ...result] : result);
        setMore(result.length === 20);
        if (!result.length && !offset) {
          setMessage(
            t('textures.pick.notFound', '未找到对应原图，可保留记录并直接绑定此控件。'),
          );
        }
      } else if ('path' in result) {
        setMessage(t('textures.pick.exportedPath', '原图已导出：{{path}}', { path: result.path }));
      } else {
        setDetail(result);
      }
    } catch (e) {
      setMessage(String(e));
    } finally {
      setBusy(false);
    }
  }

  function commitTarget(all: boolean) {
    const target = {
      ...pick,
      ...(detail
        ? {
            assetId: detail.assetId,
            version: detail.version,
            target: detail.target,
            border: detail.border ?? pick.border,
            pivot: detail.pivot ?? pick.pivot,
            ppu: detail.ppu ?? pick.ppu,
          }
        : {}),
    };
    bind(
      all ? { ...target, control: undefined, page: undefined, scope: 'resource', all: 1 } : target,
      detail?.preview,
    );
  }

  function requestTarget(all = false) {
    if (all) {
      setConfirmState({
        title: t('textures.pick.bindAllTitle', '确认绑定到所有匹配位置'),
        description: t(
          'textures.pick.bindAllConfirm',
          '资源范围将作用于游戏中所有同名且属性一致的控件。如果只替换当前页面上的这一个控件，请改用「仅绑定此控件」。',
        ),
        confirmLabel: t('textures.pick.bindAllBtn', '确认全部位置'),
        tone: 'warn',
        onConfirm: () => commitTarget(true),
      });
      return;
    }
    commitTarget(false);
  }

  return (
    <div className="tx-subcard">
      <div className="tx-row-between">
        <Text weight="semibold" size={200} className="tx-ellipsis" title={pick.name}>
          {pick.name}
        </Text>
        <StatusPill tone={pick.dynamic ? 'warning' : 'neutral'}>
          {pick.type} · {pick.width}×{pick.height}
        </StatusPill>
      </div>

      <div className="tx-muted">
        {pick.page ? `${pick.page} / ` : ''}
        {pick.control}
      </div>

      <div className="tx-muted tx-mono" style={{ fontSize: 11 }}>
        {packed ? t('textures.pick.inGameAtlas', '游戏内图集') : pick.texture}
        {pick.textureWidth ? ` (${pick.textureWidth}×${pick.textureHeight})` : ''}
        {pick.rect ? ` · rect ${pick.rect}` : pick.uv ? ` · uv ${pick.uv}` : ''}
      </div>

      {pick.border ? (
        <div className="tx-muted tx-tabular" style={{ fontSize: 11 }}>
          {t('textures.borderLabel', '边框（左、下、右、上）')}：{pick.border}
        </div>
      ) : null}

      {pick.pivot ? (
        <div className="tx-muted tx-tabular" style={{ fontSize: 11 }}>
          {t('textures.pick.pivotPpu', '轴心 {{pivot}} · PPU {{ppu}}', {
            pivot: pick.pivot.join(', '),
            ppu: pick.ppu ?? '—',
          })}
        </div>
      ) : null}

      {pick.dynamic ? (
        <StudioCard tone="warn" padding="7px 9px">
          <Text size={200}>
            {t('textures.pick.dynamicUnsupported', '动态纹理，来源不稳定，无法绑定或导出。')}
          </Text>
        </StudioCard>
      ) : (
        <>
          {pick.exportRequested ? (
            <StatusPill tone="info">
              {t('textures.pick.exportRequested', '游戏内请求导出，请先查找并确认原图')}
            </StatusPill>
          ) : null}

          <div className="tx-row" style={{ gap: 5 }}>
            <Button
              size="small"
              icon={<SearchIcon size={12} />}
              disabled={busy}
              onClick={() => void query()}
            >
              {t('textures.pick.findSource', '查找原图')}
            </Button>
            <Button
              size="small"
              appearance="primary"
              disabled={busy}
              onClick={() => requestTarget(false)}
            >
              {detail
                ? packed
                  ? t('textures.pick.bindCandidate', '绑定候选')
                  : t('textures.pick.bindSource', '确认并绑定')
                : t('textures.pick.bindControlOnly', '绑定控件')}
            </Button>
            <Button size="small" disabled={busy} onClick={() => requestTarget(true)}>
              {t('textures.pick.allLocations', '全部位置')}
            </Button>
          </div>

          {rows.length > 0 ? (
            <details className="tx-pkg-details" open>
              <summary>
                {t('textures.pick.candidatesCount', '候选原图 ({{count}}) · 点击核对', {
                  count: rows.length,
                })}
              </summary>
              <div className="tx-stack-sm" style={{ marginTop: 6 }}>
                {rows.map((r) => (
                  <button
                    key={r.assetId}
                    type="button"
                    className={
                      r.assetId === detail?.assetId
                        ? 'studio-rail-btn studio-rail-btn-active'
                        : 'studio-rail-btn'
                    }
                    disabled={busy}
                    title={r.target}
                    onClick={() => void query(0, r)}
                  >
                    <div className="tx-result-info">
                      <span className="tx-result-name" style={{ fontSize: 11.5 }}>
                        {r.target}
                      </span>
                      <span className="tx-result-meta">{r.pathId}</span>
                    </div>
                  </button>
                ))}
                {more ? (
                  <Button size="small" disabled={busy} onClick={() => void query(rows.length)}>
                    {t('textures.pick.moreCandidates', '更多候选')}
                  </Button>
                ) : null}
              </div>
            </details>
          ) : null}

          {detail ? (
            <div className="tx-stack-sm">
              {packed ? (
                <Text size={200} className="tx-muted">
                  {t(
                    'textures.pick.packedNote',
                    '游戏内图集与资源文件不同。请核对候选图和路径，绑定时保留游戏内坐标。',
                  )}
                </Text>
              ) : null}
              <img
                className="tx-preview-single tx-checker"
                style={{ height: 132 }}
                alt={t('textures.pick.sourcePreviewAlt', '拾取原图')}
                src={detail.preview}
              />
              <Button
                size="small"
                icon={<DownloadIcon size={12} />}
                disabled={busy}
                onClick={() => void query(0, detail, true)}
              >
                {packed
                  ? t('textures.pick.exportCandidate', '确认导出此候选图')
                  : t('textures.pick.exportSource', '确认导出原图')}
              </Button>
            </div>
          ) : null}
        </>
      )}

      <div className="tx-row" style={{ gap: 5 }}>
        <Button
          size="small"
          appearance="subtle"
          icon={<CopyIcon size={12} />}
          onClick={() =>
            navigator.clipboard
              .writeText(pick.name)
              .then(() => setMessage(t('textures.copied', '已复制名称')))
              .catch((e) => setMessage(String(e)))
          }
        >
          {t('textures.pick.copyName', '复制名称')}
        </Button>
        <Button
          size="small"
          appearance="subtle"
          icon={<TrashIcon size={12} />}
          disabled={busy}
          onClick={remove}
        >
          {t('textures.pick.deleteRecord', '删除')}
        </Button>
      </div>

      {busy ? (
        <div className="tx-loading-inline">
          <Spinner size="tiny" />
          <Text size={200}>{t('textures.pick.checking', '正在核对原图…')}</Text>
        </div>
      ) : null}
      {message ? (
        <Text size={200} role="status" className="tx-muted">
          {message}
        </Text>
      ) : null}

      <ConfirmDialog state={confirmState} onClose={() => setConfirmState(null)} />
    </div>
  );
}
