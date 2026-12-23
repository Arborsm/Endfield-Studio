/** Left outline panel for Workshop: Parts (LOD0 + visible filter + readable slot names) / Bones / Added Effects. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Input, Switch, Text } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import { normalizeScenePartKey } from '../../viewer/workshopOverlay';
import {
  countWorkshopEffects,
  type WorkshopInspectResult,
  type WorkshopOutlineTab,
  type WorkshopSpec,
} from './types';

function boneLeaf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() || path;
}

export function WorkshopOutlinePanel({
  info,
  spec,
  selectedPartId,
  selectedBone,
  partVisibility,
  onSelectPart,
  onTogglePartVisible,
  onSelectBone,
  onJumpTab,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedPartId: string;
  selectedBone: string;
  partVisibility: Record<string, boolean>;
  onSelectPart: (partId: string) => void;
  onTogglePartVisible: (sceneName: string, visible: boolean) => void;
  onSelectBone: (boneName: string) => void;
  onJumpTab: (tab: 'material' | 'glow' | 'interact' | 'surface' | 'physics' | 'audioSwitch') => void;
}) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<WorkshopOutlineTab>('parts');
  const [query, setQuery] = useState('');
  const [onlyVisible, setOnlyVisible] = useState(true);

  const q = query.trim().toLowerCase();

  const lod0Parts = useMemo(
    () => (info?.parts ?? []).filter((p) => (p.lodLevel ?? 0) === 0),
    [info?.parts],
  );

  const isPartVisible = (partId: string, sceneName?: string): boolean => {
    const key = sceneName || normalizeScenePartKey(partId);
    if (key in partVisibility) return Boolean(partVisibility[key]);
    if (partId in partVisibility) return Boolean(partVisibility[partId]);
    return true;
  };

  const filteredParts = useMemo(() => {
    const base = lod0Parts.length > 0 ? lod0Parts : (info?.parts ?? []);
    return base.filter((p) => {
      if (onlyVisible && Object.keys(partVisibility).length > 0 && !isPartVisible(p.id, p.sceneName)) {
        return false;
      }
      if (!q) return true;
      return (
        p.id.toLowerCase().includes(q) ||
        (p.displayLabel || '').toLowerCase().includes(q) ||
        p.targetAsset.toLowerCase().includes(q) ||
        p.materialId.toLowerCase().includes(q)
      );
    });
  }, [lod0Parts, info?.parts, onlyVisible, partVisibility, q]);

  const filteredBones = useMemo(() => {
    const list = info?.bones ?? [];
    if (!q) return list;
    return list.filter((b) => b.toLowerCase().includes(q));
  }, [info?.bones, q]);

  const landmarks = info?.boneLandmarks;
  const quickBones = useMemo(() => {
    if (!landmarks) return [];
    const pairs: Array<[string, string]> = [];
    if (landmarks.head) pairs.push([t('workshop.bone.head', '头部'), boneLeaf(landmarks.head)]);
    if (landmarks.neck) pairs.push([t('workshop.bone.neck', '颈部'), boneLeaf(landmarks.neck)]);
    if (landmarks.spine2) pairs.push([t('workshop.bone.spine2', '胸椎'), boneLeaf(landmarks.spine2)]);
    if (landmarks.chestL) pairs.push([t('workshop.bone.chestL', '左胸'), boneLeaf(landmarks.chestL)]);
    if (landmarks.chestR) pairs.push([t('workshop.bone.chestR', '右胸'), boneLeaf(landmarks.chestR)]);
    if (landmarks.pelvis) pairs.push([t('workshop.bone.pelvis', '骨盆'), boneLeaf(landmarks.pelvis)]);
    if (landmarks.thighL) pairs.push([t('workshop.bone.thighL', '左大腿'), boneLeaf(landmarks.thighL)]);
    if (landmarks.thighR) pairs.push([t('workshop.bone.thighR', '右大腿'), boneLeaf(landmarks.thighR)]);
    return pairs;
  }, [landmarks, t]);

  const effectCount = countWorkshopEffects(spec);

  return (
    <aside className="ws-outline">
      <div className="ws-outline-tabs">
        <button
          type="button"
          className="ws-seg-tab"
          data-active={tab === 'parts' ? '1' : undefined}
          onClick={() => setTab('parts')}
        >
          {t('workshop.outline.parts', '部件')} ({filteredParts.length})
        </button>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={tab === 'bones' ? '1' : undefined}
          onClick={() => setTab('bones')}
        >
          {t('workshop.outline.bones', '骨骼')} ({info?.bones.length ?? 0})
        </button>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={tab === 'effects' ? '1' : undefined}
          onClick={() => setTab('effects')}
        >
          {t('workshop.outline.effects', '已加效果')} ({effectCount})
        </button>
      </div>

      {tab !== 'effects' ? (
        <div style={{ padding: '8px 10px 4px', display: 'flex', flexDirection: 'column', gap: 5 }}>
          <Input
            size="small"
            style={{ width: '100%' }}
            value={query}
            placeholder={
              tab === 'parts'
                ? t('workshop.outline.searchParts', '搜索部件 / 材质 / 目标槽…')
                : t('workshop.outline.searchBones', '搜索骨骼名…')
            }
            onChange={(_e, d) => setQuery(d.value)}
          />
          {tab === 'parts' && lod0Parts.length > 0 ? (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '0 2px' }}>
              <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                {t('workshop.outline.onlyVisible', '仅显示当前可见部件')}
              </Text>
              <Switch checked={onlyVisible} onChange={(_e, d) => setOnlyVisible(d.checked)} />
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="ws-outline-body">
        {!info ? (
          <div className="ws-empty-hint">
            {t('workshop.outline.noMod', '请先在顶部选择一个 EFF 模组包')}
          </div>
        ) : tab === 'parts' ? (
          filteredParts.length === 0 ? (
            <div className="ws-empty-hint">
              {t('workshop.outline.noMatchingParts', '当前筛选下无部件，可关闭「仅显示可见」查看全部')}
            </div>
          ) : (
            filteredParts.map((part) => {
              const sceneKey = part.sceneName || normalizeScenePartKey(part.id);
              const active = part.id === selectedPartId;
              const visible = isPartVisible(part.id, sceneKey);
              const hasMatOv = spec.materialOverrides.some((m) => m.partId === part.id);
              const hasGlow = spec.glowFlows.some((g) => g.partId === part.id);
              const titleText =
                part.displayLabel && part.displayLabel !== sceneKey
                  ? `${part.displayLabel} · ${part.triangles > 0 ? `${(part.triangles / 1000).toFixed(1)}k` : sceneKey.slice(0, 12)}`
                  : part.id;
              return (
                <div
                  key={part.id}
                  className="ws-outline-row"
                  data-selected={active ? '1' : undefined}
                  onClick={() => onSelectPart(part.id)}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="ws-row-title" title={part.id}>
                      {titleText}
                    </div>
                    <div className="ws-row-sub" title={`${part.id} (${part.targetAsset || part.materialId})`}>
                      {part.id}
                    </div>
                    {(part.isOfficialBase || hasMatOv || hasGlow) ? (
                      <div style={{ display: 'flex', gap: 4, marginTop: 3, flexWrap: 'wrap' }}>
                        {part.isOfficialBase ? (
                          <StatusPill tone="neutral" style={{ height: 17, fontSize: 10, padding: '0 6px' }}>
                            {t('workshop.tag.officialBase', '原版')}
                          </StatusPill>
                        ) : null}
                        {hasMatOv ? (
                          <StatusPill tone="info" style={{ height: 17, fontSize: 10, padding: '0 6px' }}>
                            {t('workshop.tag.mat', '材质')}
                          </StatusPill>
                        ) : null}
                        {hasGlow ? (
                          <StatusPill tone="accent" style={{ height: 17, fontSize: 10, padding: '0 6px' }}>
                            {t('workshop.tag.glow', '流光')}
                          </StatusPill>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                  <div onClick={(e) => e.stopPropagation()}>
                    <Switch
                      checked={visible}
                      onChange={(_e, d) => onTogglePartVisible(sceneKey, d.checked)}
                    />
                  </div>
                </div>
              );
            })
          )
        ) : tab === 'bones' ? (
          <>
            {quickBones.length > 0 ? (
              <div style={{ padding: '4px 2px 8px', display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                {quickBones.map(([label, leaf]) => (
                  <button
                    key={`${label}-${leaf}`}
                    type="button"
                    className="studio-lod-chip"
                    data-active={selectedBone === leaf ? '1' : undefined}
                    onClick={() => onSelectBone(leaf)}
                    title={leaf}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}
            {filteredBones.map((b) => {
              const leaf = boneLeaf(b);
              const active = selectedBone === leaf || selectedBone === b;
              return (
                <div
                  key={b}
                  className="ws-outline-row"
                  data-selected={active ? '1' : undefined}
                  onClick={() => onSelectBone(leaf)}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="ws-row-title" title={b}>
                      {leaf}
                    </div>
                    <div className="ws-row-sub" title={b}>
                      {b}
                    </div>
                  </div>
                </div>
              );
            })}
          </>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {effectCount === 0 ? (
              <div className="ws-empty-hint">
                {t('workshop.outline.noEffects', '尚未添加任何工坊效果，可在右侧配方或面板添加')}
              </div>
            ) : null}
            {spec.materialOverrides.map((m) => (
              <div key={`mat-${m.partId}`} className="ws-outline-row" onClick={() => { onSelectPart(m.partId); onJumpTab('material'); }}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{m.partId}</div>
                  <div className="ws-row-sub">
                    {Object.keys(m.staticEdits).length} static · {m.liveControls.length} Ins sliders
                  </div>
                </div>
                <StatusPill tone="info">{t('workshop.tag.mat', '材质')}</StatusPill>
              </div>
            ))}
            {spec.glowFlows.map((g) => (
              <div key={`glow-${g.id}`} className="ws-outline-row" onClick={() => onJumpTab('glow')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{g.label || g.id}</div>
                  <div className="ws-row-sub">{g.mode} · {g.partId || '—'}</div>
                </div>
                <StatusPill tone="accent">{t('workshop.tag.glow', '流光')}</StatusPill>
              </div>
            ))}
            {spec.interacts.map((it) => (
              <div key={`int-${it.id}`} className="ws-outline-row" onClick={() => onJumpTab('interact')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{it.label || it.id}</div>
                  <div className="ws-row-sub">{it.bone} · r={it.radius}m</div>
                </div>
                <StatusPill tone="success">3D</StatusPill>
              </div>
            ))}
            {spec.lookAts.map((la) => (
              <div key={`la-${la.id}`} className="ws-outline-row" onClick={() => onJumpTab('interact')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{la.label || la.id}</div>
                  <div className="ws-row-sub">{la.targetBone} → {la.source}</div>
                </div>
                <StatusPill tone="info">LookAt</StatusPill>
              </div>
            ))}
            {spec.springs.map((sp) => (
              <div key={`sp-${sp.id}`} className="ws-outline-row" onClick={() => onJumpTab('interact')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{sp.label || sp.id}</div>
                  <div className="ws-row-sub">{sp.variable}</div>
                </div>
                <StatusPill tone="neutral">Spring</StatusPill>
              </div>
            ))}
            {spec.dissolve.enabled ? (
              <div className="ws-outline-row" onClick={() => onJumpTab('surface')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{t('workshop.surface.dissolveTitle', '换装消融过渡')}</div>
                  <div className="ws-row-sub">{spec.dissolve.seconds}s · {spec.dissolve.edgeColor}</div>
                </div>
                <StatusPill tone="accent">VFX</StatusPill>
              </div>
            ) : null}
            {spec.weather.enabled ? (
              <div className="ws-outline-row" onClick={() => onJumpTab('surface')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{t('workshop.surface.weatherTitle', '表面雨雪湿润')}</div>
                  <div className="ws-row-sub">wet={spec.weather.wetness} · rain={spec.weather.rain} · snow={spec.weather.snow}</div>
                </div>
                <StatusPill tone="info">Weather</StatusPill>
              </div>
            ) : null}
            {spec.physicsProfiles.map((p) => (
              <div key={`ph-${p.id}`} className="ws-outline-row" onClick={() => onJumpTab('physics')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{p.label || p.id}</div>
                  <div className="ws-row-sub">{p.matchBones.join(', ')}</div>
                </div>
                <StatusPill tone="warning">Logic</StatusPill>
              </div>
            ))}
            {spec.audioLinks.map((a) => (
              <div key={`au-${a.id}`} className="ws-outline-row" onClick={() => onJumpTab('audioSwitch')}>
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div className="ws-row-title">{a.id}</div>
                  <div className="ws-row-sub">{a.trigger}({a.triggerTarget})</div>
                </div>
                <StatusPill tone="neutral">Audio</StatusPill>
              </div>
            ))}
            <Text size={100} style={{ color: 'var(--studio-text-muted)', padding: '6px 4px' }}>
              {t('workshop.outline.existingHint', '原包已有: {{rules}} 规则 · {{interacts}} 拖拽 · {{springs}} 弹簧', {
                rules: info?.existingCounts.rules ?? 0,
                interacts: info?.existingCounts.interacts ?? 0,
                springs: info?.existingCounts.springs ?? 0,
              })}
            </Text>
          </div>
        )}
      </div>
    </aside>
  );
}
