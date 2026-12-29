/** Reuse target bindings from another saved draft for EFMI conversion workflows. */
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Spinner, Text } from '@fluentui/react-components';
import { ChevronDownIcon, ChevronRightIcon } from '../../components/Icons';
import { StatusPill, StudioCard, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { TextureDraft, TextureFrame, TextureRule } from '../../rpc/schema';
import { compatibleGeometry } from './geometry';

// Reuse a user-selected target only. Never inherit a source path or a condition from another project.
export function MappingReview({
  draft,
  projects,
  draftMeta,
  apply,
}: {
  draft: TextureDraft;
  projects: string[];
  draftMeta?: Record<string, { name?: string; version?: string; rulesCount?: number; rowsCount?: number }>;
  apply: (rule: TextureRule, original: string) => void;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const [project, setProject] = useState('');
  const [saved, setSaved] = useState<TextureDraft>();
  const [binding, setBinding] = useState('');
  const [source, setSource] = useState('');
  const [fit, setFit] = useState<NonNullable<TextureFrame['fit']>>('contain');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [pair, setPair] = useState<{ original: string; replacement: string }>();

  const rule = saved?.rules.find((r) => r.id === binding);
  const frame = draft.rows.find((r) => r.id === source && !r.excluded && !r.error);

  useEffect(() => {
    if (!project) return;
    let live = true;
    void call('textures.load', { id: project })
      .then((value) => {
        if (live) setSaved(value);
      })
      .catch((e) => {
        if (live) setError(String(e));
      });
    return () => {
      live = false;
    };
  }, [project]);

  useEffect(() => {
    let live = true;
    setPair(undefined);
    setError('');
    if (!rule || !frame) {
      setLoading(false);
      return;
    }
    const { assetId, version, width, height } = rule;
    if (assetId == null || !version) {
      setError(
        t('textures.mapping.missingVersion', '缺少可核对的资源版本，请重新选择资源或拾取控件。'),
      );
      return;
    }
    setLoading(true);
    async function review(
      target: TextureRule,
      material: TextureFrame,
      targetAssetId: number,
      targetVersion: string,
    ) {
      const versions = await call('textures.versions');
      if (!versions.some((v) => v.current && v.version === targetVersion)) {
        throw new Error(t('textures.mapping.indexChanged', '游戏索引已变化，请重新选择资源。'));
      }
      const detail = await call('textures.detail', {
        assetId: targetAssetId,
        version: targetVersion,
      });
      if (
        detail.target !== target.target ||
        detail.name !== target.name ||
        detail.width !== width ||
        detail.height !== height ||
        detail.texture !== target.texture ||
        detail.rect !== target.rect ||
        !compatibleGeometry(target, { ...detail, uv: target.uv }) ||
        (detail.kind === 'Sprite') !== (target.type === 'Sprite')
      ) {
        throw new Error(t('textures.mapping.targetChanged', '目标信息已变化，请重新选择资源。'));
      }
      const replacement = await call('textures.preview', {
        id: draft.id,
        frame: { ...material, fit },
        size: [width, height],
      });
      if (live) setPair({ original: detail.preview, replacement });
    }
    void review(rule, frame, assetId, version)
      .catch((e) => {
        if (live) setError(String(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [rule, frame, fit, draft.id, t]);

  function accept() {
    if (!pair || !frame || !rule) return;
    const {
      assetId,
      version,
      width,
      height,
      name,
      target,
      type,
      texture,
      rect,
      border,
      scope,
      page,
      control,
      uv,
      all,
    } = rule;
    apply(
      {
        id: crypto.randomUUID(),
        assetId,
        version,
        width,
        height,
        name,
        target,
        type,
        texture,
        rect,
        border,
        textureWidth: rule.textureWidth,
        textureHeight: rule.textureHeight,
        pivot: rule.pivot,
        ppu: rule.ppu,
        scope,
        page,
        control,
        uv,
        all,
        frames: [{ ...frame, fit }],
      },
      pair.original,
    );
    setSource('');
    setPair(undefined);
  }

  const projectOptions = useMemo(
    () =>
      projects.map((k) => {
        const meta = draftMeta?.[k];
        return {
          value: k,
          label: meta?.name ? `${meta.name} (${meta.rulesCount ?? 0})` : k,
          title: k,
        };
      }),
    [projects, draftMeta],
  );

  const bindingOptions = useMemo(
    () =>
      (saved?.rules ?? []).map((r) => ({
        value: r.id,
        label: `${r.name} · ${r.page || r.target || ''} · ${r.width}×${r.height}`,
      })),
    [saved],
  );

  const sourceOptions = useMemo(
    () =>
      draft.rows
        .filter((f) => !f.error && !f.excluded)
        .map((f) => ({
          value: f.id,
          label: `${f.name}${f.section ? ` · ${f.section}` : ''}${f.condition ? ` ${f.condition}` : ''}`,
        })),
    [draft.rows],
  );

  const fitOptions = useMemo(
    () => [
      { value: 'contain', label: t('textures.fit.contain', '透明补边') },
      { value: 'crop', label: t('textures.fit.crop', '等比裁切') },
      { value: 'stretch', label: t('textures.fit.stretch', '拉伸') },
    ],
    [t],
  );

  return (
    <StudioCard padding="10px 12px">
      <div
        className="tx-row-between"
        style={{ cursor: 'pointer', userSelect: 'none' }}
        onClick={() => setExpanded((v) => !v)}
      >
        <div className="tx-row" style={{ gap: 6 }}>
          {expanded ? <ChevronDownIcon size={14} /> : <ChevronRightIcon size={14} />}
          <Text weight="semibold" size={200}>
            {t('textures.mapping.title', '从已保存草稿复用目标绑定')}
          </Text>
          <StatusPill tone="neutral">
            {t('textures.mapping.draftCount', '{{count}} 个草稿', { count: projects.length })}
          </StatusPill>
        </div>
        <Text size={200} className="tx-muted">
          {expanded ? t('textures.plugin.collapse', '收起') : t('textures.expand', '展开')}
        </Text>
      </div>

      {expanded ? (
        <div className="tx-stack" style={{ marginTop: 10 }}>
          <Text size={200} className="tx-muted">
            {t(
              'textures.mapping.desc',
              '选择已有草稿中的目标绑定，并指定当前工作单的替换素材。仅复用目标位置，播放与条件方案由当前工程独立管理。',
            )}
          </Text>

          <div className="tx-row">
            <div style={{ flex: '1 1 160px', minWidth: 140 }}>
              <StudioSelect
                ariaLabel={t('textures.mapping.sourceDraft', '映射来源草稿')}
                value={project}
                placeholder={t('textures.mapping.pickDraft', '选择来源草稿…')}
                options={projectOptions}
                onChange={(val) => {
                  setProject(val);
                  setBinding('');
                  setSaved(undefined);
                  setPair(undefined);
                  setError('');
                }}
              />
            </div>

            {saved ? (
              <div style={{ flex: '1.2 1 180px', minWidth: 160 }}>
                <StudioSelect
                  ariaLabel={t('textures.mapping.savedBinding', '已保存的绑定')}
                  value={binding}
                  placeholder={t('textures.mapping.pickBinding', '选择已确认目标…')}
                  options={bindingOptions}
                  onChange={(val) => {
                    setBinding(val);
                    setPair(undefined);
                  }}
                />
              </div>
            ) : null}

            <div style={{ flex: '1.2 1 180px', minWidth: 160 }}>
              <StudioSelect
                ariaLabel={t('textures.mapping.sourceMaterial', '映射替换素材')}
                value={source}
                placeholder={t('textures.mapping.pickMaterial', '选择本次素材…')}
                options={sourceOptions}
                onChange={(val) => {
                  setSource(val);
                  setPair(undefined);
                }}
              />
            </div>

            <div style={{ width: 112 }}>
              <StudioSelect
                ariaLabel={t('textures.mapping.fitPolicy', '尺寸策略')}
                value={fit}
                options={fitOptions}
                onChange={(val) => {
                  setFit(val as NonNullable<TextureFrame['fit']>);
                  setPair(undefined);
                }}
              />
            </div>
          </div>

          {loading ? (
            <div className="tx-loading-inline">
              <Spinner size="tiny" />
              <Text size={200}>{t('textures.mapping.verifying', '正在核对目标版本并生成预览…')}</Text>
            </div>
          ) : null}

          {error ? (
            <StudioCard tone="warn" padding="8px 10px">
              <Text size={200} role="alert">
                {error}
              </Text>
            </StudioCard>
          ) : null}

          {pair && rule && frame ? (
            <div className="tx-stack-sm">
              <div className="tx-muted tx-mono">
                {rule.target} · {rule.version}
              </div>
              <div className="tx-preview-pair">
                <div className="tx-stage-card">
                  <div className="tx-stage-label">
                    <span>{t('textures.originalRef', '原图参考')}</span>
                    <span className="tx-tabular">
                      {rule.width} × {rule.height}
                    </span>
                  </div>
                  <div className="tx-stage-viewport tx-checker">
                    <img
                      className="tx-preview-media"
                      src={pair.original}
                      alt={t('textures.mapping.originalAlt', '映射原图')}
                    />
                  </div>
                </div>
                <div className="tx-stage-card">
                  <div className="tx-stage-label">
                    <span>{t('textures.replacementPreview', '替换预览')}</span>
                    <span className="tx-ellipsis">{frame.name}</span>
                  </div>
                  <div className="tx-stage-viewport tx-checker">
                    <img
                      className="tx-preview-media"
                      src={pair.replacement}
                      alt={t('textures.mapping.replacementAlt', '映射替换预览')}
                    />
                  </div>
                </div>
              </div>
              <div className="tx-row">
                <Button appearance="primary" size="small" onClick={accept}>
                  {t('textures.mapping.confirmAdd', '确认新增绑定 · {{scope}}', {
                    scope:
                      rule.scope === 'resource'
                        ? t('textures.scopeAll', '所有匹配位置')
                        : rule.control || t('textures.scopeControl', '单控件'),
                  })}
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </StudioCard>
  );
}
