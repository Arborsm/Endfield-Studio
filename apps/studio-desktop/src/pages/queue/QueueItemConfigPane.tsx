/** Per-mod detailed conversion configurator pane for EFF and BEM queue items, with live CLI preview and ProfileEditor integration. */
import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Drawer,
  DrawerBody,
  DrawerHeader,
  DrawerHeaderTitle,
  Input,
  Spinner,
  Switch,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, FolderIcon, PlayIcon } from '../../components/Icons';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type { CharacterEntry, QueueItemRecord } from '../../rpc/schema';
import { ProfileEditor } from '../workspace/ProfileEditor';
import type { InspectResult, ModProfile } from '../workspace/types';

type CfgTab = 'basic' | 'switches' | 'paths' | 'engine';

export function countItemOverrides(item: QueueItemRecord): number {
  let n = 0;
  if ((item.lods || '0,1,2,3') !== '0,1,2,3') n++;
  if (Number(item.maxTextureSize || 0) !== 0) n++;
  if (item.bodyBase === false) n++;
  if (item.bakeShapes || item.shapeProbe) n++;
  if (item.physics === 'inherit') n++;
  if (item.switches === false) n++;
  if (item.colors === false) n++;
  if (item.ttl === false) n++;
  if (item.ttlMaterialToken?.trim()) n++;
  if (item.dropParts?.length) n += item.dropParts.length;
  if (item.collapseSwitches?.length) n += item.collapseSwitches.length;
  if (item.switchKeys?.length) n += item.switchKeys.length;
  if (item.switchLabels?.length) n += item.switchLabels.length;
  if (item.out?.trim()) n++;
  if (item.eff?.trim()) n++;
  if (item.regenerateSource) n++;
  if (item.backend && item.backend !== 'blender-exe') n++;
  if (item.legacyMultiprocess) n++;
  if (item.audit) n++;
  if (item.keepBlends) n++;
  if (item.allowDownload === false) n++;
  if (item.staticOnly) n++;
  if (item.bemName?.trim()) n++;
  if (item.bemAuthor?.trim()) n++;
  return n;
}

export function buildCliPreview(item: QueueItemRecord, targetEco: 'eff' | 'bem'): string {
  if (targetEco === 'bem') {
    const a = ['convert-bem', `--mod "${item.modDir || item.name}"`];
    if (item.character) a.push(`--character ${item.character}`);
    if (item.bemName?.trim()) a.push(`--name "${item.bemName.trim()}"`);
    if (item.bemAuthor?.trim()) a.push(`--author "${item.bemAuthor.trim()}"`);
    if (item.deploy !== false) a.push('--deploy');
    if (item.autoEnable) a.push('--auto-enable');
    if (item.staticOnly) a.push('--static-only');
    if (item.out?.trim()) a.push(`--out "${item.out.trim()}"`);
    if (item.bemDir?.trim()) a.push(`--bem-dir "${item.bemDir.trim()}"`);
    if (item.allowDownload === false) a.push('--no-download');
    return a.join(' ');
  }
  const a = ['efmi2eff-cli', `--mod "${item.modDir || item.name}"`];
  if (item.character) a.push(`--character ${item.character}`);
  if ((item.lods || '0,1,2,3') !== '0,1,2,3') a.push(`--lods ${item.lods}`);
  if (Number(item.maxTextureSize || 0) !== 0) a.push(`--max-texture-size ${item.maxTextureSize}`);
  if (item.bodyBase === false) a.push('--no-body-base');
  if (item.bakeShapes) a.push('--bake-shapes');
  if (item.shapeProbe) a.push('--shape-probe');
  if (item.physics === 'inherit') a.push('--physics inherit');
  if (item.switches === false) a.push('--no-switches');
  if (item.colors === false) a.push('--no-colors');
  if (item.ttl === false) a.push('--no-ttl');
  if (item.ttlMaterialToken?.trim()) a.push(`--ttl-material-token ${item.ttlMaterialToken.trim()}`);
  for (const s of item.collapseSwitches ?? []) a.push(`--collapse-switch ${s}`);
  for (const s of item.switchKeys ?? []) a.push(`--switch-key ${s}`);
  for (const s of item.switchLabels ?? []) a.push(`--switch-label "${s}"`);
  for (const g of item.dropParts ?? []) a.push(`--drop-part "${g}"`);
  if (item.installDir?.trim()) a.push(`--install "${item.installDir.trim()}"`);
  if (item.out?.trim()) a.push(`--out "${item.out.trim()}"`);
  if (item.eff?.trim()) a.push(`--eff "${item.eff.trim()}"`);
  if (item.regenerateSource) a.push('--regenerate-source');
  if (item.backend && item.backend !== 'blender-exe') a.push(`--backend ${item.backend}`);
  if (item.legacyMultiprocess) a.push('--legacy-multiprocess');
  if (item.audit) a.push('--audit');
  if (item.keepBlends) a.push('--keep-blends');
  if (item.allowDownload === false) a.push('--no-download');
  return a.join(' ');
}

export function QueueItemConfigPane({
  item,
  targetEco,
  chars,
  globalInstallDir,
  busy,
  onPatch,
  onResetDefaults,
  onSyncAll,
  onRunSingle,
  onToast,
}: {
  item: QueueItemRecord;
  targetEco: 'eff' | 'bem';
  chars: CharacterEntry[];
  globalInstallDir: string;
  busy: boolean;
  onPatch: (patch: Record<string, unknown>) => void;
  onResetDefaults: () => void;
  onSyncAll: () => void;
  onRunSingle: () => void;
  onToast: (msg: string) => void;
}) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<CfgTab>('basic');
  const [newGlob, setNewGlob] = useState('');
  const [newCollapse, setNewCollapse] = useState('');
  const [inspecting, setInspecting] = useState(false);
  const [inspectData, setInspectData] = useState<InspectResult | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);

  useEffect(() => {
    setInspectData(null);
    setProfileOpen(false);
  }, [item.queueId]);

  const lodList = useMemo(
    () =>
      (item.lods || '0,1,2,3')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    [item.lods],
  );
  const isLocked = item.status === 'running';
  const overrides = countItemOverrides(item);
  const cli = useMemo(() => buildCliPreview(item, targetEco), [item, targetEco]);

  const toggleLod = (lod: string) => {
    const next = lodList.includes(lod)
      ? lodList.filter((x) => x !== lod)
      : [...lodList, lod].sort();
    if (next.length > 0) {
      onPatch({ lods: next.join(',') });
    }
  };

  const openProfileDrawer = async () => {
    setInspecting(true);
    try {
      const res = await call('efmi.inspect', { modDir: item.modDir });
      setInspectData(res as unknown as InspectResult);
      setProfileOpen(true);
    } catch (err) {
      onToast(String(err));
    } finally {
      setInspecting(false);
    }
  };

  const saveProfile = async (profile: ModProfile) => {
    try {
      await call('profile.save', { modDir: item.modDir, profile });
      setProfileOpen(false);
      onToast(t('workspace.profileSaved', '已保存 .efmi-profile.json'));
    } catch (err) {
      onToast(String(err));
    }
  };

  const pickDirFor = async (field: 'installDir' | 'out' | 'eff' | 'bemDir', cur: string) => {
    const picked = await call('app.pickDirectory', {
      title: t('common.browse', '选择目录'),
      initialDir: cur || undefined,
    }).catch(() => ({ path: '' }));
    if (picked.path) {
      onPatch({ [field]: picked.path });
    }
  };

  const rowBox: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
    padding: '9px 11px',
    borderRadius: 'var(--studio-r-ctl)',
    border: '1px solid var(--studio-border)',
    background: 'var(--studio-card-subtle)',
  };

  const charOptions = useMemo(
    () => [
      {
        value: '',
        label: item.detectedCharacter
          ? `${t('queue.autoChar', '自动识别')} (${item.detectedCharacter})`
          : t('queue.autoChar', '自动识别'),
      },
      ...chars.map((c) => ({ value: c.id, label: `${c.display_name} (${c.id})` })),
    ],
    [chars, item.detectedCharacter, t],
  );

  const shapeMode = item.bakeShapes ? 'bake' : item.shapeProbe ? 'probe' : 'auto';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* Header */}
      <div
        className="cfg-header"
        style={{
          padding: '12px 18px',
          borderBottom: '1px solid var(--studio-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
          flexShrink: 0,
        }}
      >
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong style={{ fontSize: 14.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {item.name}
            </strong>
            {overrides > 0 ? (
              <StatusPill tone="accent">
                {t('queue.customCount', '已定制 {{count}} 项', { count: overrides })}
              </StatusPill>
            ) : null}
          </div>
          <div
            style={{
              fontFamily: 'Consolas, monospace',
              fontSize: 11.5,
              color: 'var(--studio-text-muted)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              marginTop: 2,
            }}
            title={item.modDir}
          >
            {item.modDir}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {targetEco === 'eff' ? (
            <Button
              size="small"
              disabled={inspecting}
              onClick={() => void openProfileDrawer()}
            >
              {inspecting ? <Spinner size="extra-small" /> : t('workspace.editProfile', '编辑 Profile')}
            </Button>
          ) : null}
          <Button size="small" appearance="subtle" disabled={isLocked} onClick={onResetDefaults}>
            {t('deps.dataRootReset', '恢复默认')}
          </Button>
          <Button size="small" disabled={isLocked} onClick={onSyncAll}>
            {t('queue.syncAll', '同步至全部')}
          </Button>
          <Button
            size="small"
            appearance="primary"
            icon={<PlayIcon size={12} />}
            disabled={busy || isLocked}
            onClick={onRunSingle}
          >
            {t('queue.runSingle', '仅转此项')}
          </Button>
        </div>
      </div>

      {/* Sub-tabs for EFF */}
      {targetEco === 'eff' ? (
        <div
          className="cfg-tabs"
          style={{
            padding: '6px 18px 0',
            borderBottom: '1px solid var(--studio-border)',
            display: 'flex',
            gap: 4,
            flexShrink: 0,
          }}
        >
          {(
            [
              ['basic', t('queue.tabBasic', '基础与网格')],
              ['switches', t('queue.tabSwitches', '开关与剪枝')],
              ['paths', t('queue.tabPaths', '输出路径')],
              ['engine', t('queue.tabEngine', '引擎与调试')],
            ] as [CfgTab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              style={{
                padding: '7px 12px',
                border: 'none',
                borderBottom: tab === id ? '2px solid var(--studio-accent)' : '2px solid transparent',
                background: 'transparent',
                color: tab === id ? 'var(--studio-text)' : 'var(--studio-text-muted)',
                fontSize: 12.5,
                fontWeight: 600,
                fontFamily: 'inherit',
                cursor: 'pointer',
              }}
            >
              {label}
            </button>
          ))}
        </div>
      ) : null}

      {/* Scrollable Body */}
      <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '14px 18px', display: 'flex', flexDirection: 'column', gap: 14 }}>
        {targetEco === 'bem' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
              <div>
                <Text size={200} weight="semibold" block style={{ marginBottom: 4 }}>
                  {t('queue.character', '目标角色 (--character)')}
                </Text>
                <StudioSelect
                  value={item.character || ''}
                  disabled={isLocked}
                  onChange={(v) => onPatch({ character: v })}
                  options={charOptions}
                />
              </div>
              <div>
                <Text size={200} weight="semibold" block style={{ marginBottom: 4 }}>
                  {t('bem.displayName', '显示名称 (--name)')}
                </Text>
                <Input
                  size="small"
                  style={{ width: '100%' }}
                  disabled={isLocked}
                  value={item.bemName || ''}
                  placeholder={item.name}
                  onChange={(_e, d) => onPatch({ bemName: d.value })}
                />
              </div>
              <div>
                <Text size={200} weight="semibold" block style={{ marginBottom: 4 }}>
                  {t('bem.author', '作者 (--author)')}
                </Text>
                <Input
                  size="small"
                  style={{ width: '100%' }}
                  disabled={isLocked}
                  value={item.bemAuthor || ''}
                  onChange={(_e, d) => onPatch({ bemAuthor: d.value })}
                />
              </div>
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('bem.deploy', '转换后部署至 Better Endfield (--deploy)')}</strong>
              <Switch checked={item.deploy !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ deploy: d.checked })} />
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('bem.autoEnable', '部署后自动启用 (--auto-enable)')}</strong>
              <Switch checked={Boolean(item.autoEnable)} disabled={isLocked} onChange={(_e, d) => onPatch({ autoEnable: d.checked })} />
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('bem.staticOnly', '强制静态 BEM 1.0 (--static-only)')}</strong>
              <Switch checked={Boolean(item.staticOnly)} disabled={isLocked} onChange={(_e, d) => onPatch({ staticOnly: d.checked })} />
            </div>
          </div>
        ) : tab === 'basic' ? (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <strong style={{ fontSize: 12.5 }}>{t('queue.sectionBasic', '基本设置')}</strong>
                {item.detectionReason ? <StatusPill tone="neutral">{item.detectionReason}</StatusPill> : null}
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
                <div>
                  <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                    {t('queue.character', '目标角色 / 武器 (--character)')}
                  </Text>
                  <StudioSelect
                    value={item.character || ''}
                    disabled={isLocked}
                    onChange={(v) => onPatch({ character: v })}
                    options={charOptions}
                  />
                </div>
                <div>
                  <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                    {t('workspace.maxTextureSize', '纹理尺寸上限 (--max-texture-size)')}
                  </Text>
                  <StudioSelect
                    value={String(item.maxTextureSize ?? 0)}
                    disabled={isLocked}
                    onChange={(v) => onPatch({ maxTextureSize: Number(v) })}
                    options={[
                      { value: '0', label: t('workspace.texOriginal', '保持原始尺寸 (0)') },
                      { value: '4096', label: '4096 (4K)' },
                      { value: '-1', label: t('workspace.texHalfOver2k', '超 2K 减半 (-1)') },
                      { value: '2048', label: '2048 (2K)' },
                      { value: '1024', label: '1024 (1K)' },
                    ]}
                  />
                </div>
              </div>
              <div>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 5 }}>
                  {t('workspace.lods', '目标 LOD (--lods)')}
                </Text>
                <div style={{ display: 'flex', gap: 6 }}>
                  {['0', '1', '2', '3'].map((l) => (
                    <Button
                      key={l}
                      size="small"
                      disabled={isLocked}
                      appearance={lodList.includes(l) ? 'primary' : 'secondary'}
                      onClick={() => toggleLod(l)}
                    >
                      LOD{l}
                    </Button>
                  ))}
                </div>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <strong style={{ fontSize: 12.5 }}>{t('queue.sectionMesh', '网格与物理')}</strong>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
                {(
                  [
                    ['auto', t('queue.shapeAuto', '自动'), ''],
                    ['bake', t('queue.shapeBake', '烘焙形变'), '--bake-shapes'],
                    ['probe', t('queue.shapeProbe', '形变探测'), '--shape-probe'],
                  ] as const
                ).map(([m, label, flag]) => (
                  <button
                    key={m}
                    type="button"
                    disabled={isLocked}
                    className={
                      shapeMode === m
                        ? 'studio-preset-card studio-preset-card-active studio-sub-box'
                        : 'studio-preset-card studio-sub-box'
                    }
                    style={{ padding: '8px 10px', gap: 2 }}
                    onClick={() =>
                      onPatch({
                        bakeShapes: m === 'bake',
                        shapeProbe: m === 'probe',
                      })
                    }
                  >
                    <strong style={{ fontSize: 12 }}>{label}</strong>
                    {flag ? (
                      <span style={{ fontSize: 11, fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}>
                        {flag}
                      </span>
                    ) : null}
                  </button>
                ))}
              </div>
              <div className="studio-sub-box" style={rowBox}>
                <div>
                  <strong style={{ fontSize: 12.5 }}>{t('queue.noBodyBase', '禁用官方素体兜底 (--no-body-base)')}</strong>
                </div>
                <Switch
                  checked={item.bodyBase === false}
                  disabled={isLocked}
                  onChange={(_e, d) => onPatch({ bodyBase: !d.checked })}
                />
              </div>
              <div className="studio-sub-box" style={rowBox}>
                <div>
                  <strong style={{ fontSize: 12.5 }}>{t('workspace.physicsInherit', '继承官方物理骨骼 (--physics inherit)')}</strong>
                </div>
                <Switch
                  checked={item.physics === 'inherit'}
                  disabled={isLocked}
                  onChange={(_e, d) => onPatch({ physics: d.checked ? 'inherit' : 'off' })}
                />
              </div>
            </div>
          </>
        ) : tab === 'switches' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
              <div className="studio-sub-box" style={rowBox}>
                <strong style={{ fontSize: 12 }}>{t('workspace.switches', '按键开关')}</strong>
                <Switch checked={item.switches !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ switches: d.checked })} />
              </div>
              <div className="studio-sub-box" style={rowBox}>
                <strong style={{ fontSize: 12 }}>{t('workspace.colors', '颜色变体')}</strong>
                <Switch checked={item.colors !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ colors: d.checked })} />
              </div>
              <div className="studio-sub-box" style={rowBox}>
                <strong style={{ fontSize: 12 }}>{t('workspace.ttl', 'TTL 透明')}</strong>
                <Switch checked={item.ttl !== false} disabled={isLocked} onChange={(_e, d) => onPatch({ ttl: d.checked })} />
              </div>
            </div>

            <div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                {t('queue.ttlToken', '显式 TTL 材质 Token (--ttl-material-token)')}
              </Text>
              <Input
                size="small"
                style={{ width: '100%' }}
                disabled={isLocked}
                value={item.ttlMaterialToken || ''}
                placeholder={t('queue.autoDetect', '留空自动探测')}
                onChange={(_e, d) => onPatch({ ttlMaterialToken: d.value })}
              />
            </div>

            <div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                {t('queue.collapseSwitch', '冻结剪枝开关 (--collapse-switch LABEL=VALUE)')}
              </Text>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
                {(item.collapseSwitches ?? []).map((spec, idx) => (
                  <StatusPill
                    key={`${spec}-${idx}`}
                    tone="accent"
                    onClick={() =>
                      !isLocked &&
                      onPatch({
                        collapseSwitches: (item.collapseSwitches ?? []).filter((_, i) => i !== idx),
                      })
                    }
                  >
                    {spec} ×
                  </StatusPill>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 6 }}>
                <Input
                  size="small"
                  style={{ flex: 1 }}
                  disabled={isLocked}
                  value={newCollapse}
                  placeholder="$swapkey0=1"
                  onChange={(_e, d) => setNewCollapse(d.value)}
                />
                <Button
                  size="small"
                  disabled={isLocked || !newCollapse.trim()}
                  onClick={() => {
                    onPatch({
                      collapseSwitches: [...(item.collapseSwitches ?? []), newCollapse.trim()],
                    });
                    setNewCollapse('');
                  }}
                >
                  + {t('common.add', '添加')}
                </Button>
              </div>
            </div>

            <div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                {t('queue.dropParts', '丢弃部件通配符 (--drop-part GLOB)')}
              </Text>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 6 }}>
                {(item.dropParts ?? []).map((g, idx) => (
                  <StatusPill
                    key={`${g}-${idx}`}
                    tone="neutral"
                    onClick={() =>
                      !isLocked &&
                      onPatch({ dropParts: (item.dropParts ?? []).filter((_, i) => i !== idx) })
                    }
                  >
                    {g} ×
                  </StatusPill>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 6 }}>
                <Input
                  size="small"
                  style={{ flex: 1 }}
                  disabled={isLocked}
                  value={newGlob}
                  placeholder="*_vfx*"
                  onChange={(_e, d) => setNewGlob(d.value)}
                />
                <Button
                  size="small"
                  disabled={isLocked || !newGlob.trim()}
                  onClick={() => {
                    onPatch({ dropParts: [...(item.dropParts ?? []), newGlob.trim()] });
                    setNewGlob('');
                  }}
                >
                  + {t('common.add', '添加')}
                </Button>
              </div>
            </div>
          </div>
        ) : tab === 'paths' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {(
              [
                ['installDir', t('queue.installDir', '独立安装目录 (--install)'), globalInstallDir || t('queue.inheritDefault', '继承默认')],
                ['out', t('queue.outDir', '自定义输出目录 (--out)'), 'outputs/exports'],
                ['eff', t('queue.effSource', '自定义官方 .eff 源 (--eff)'), t('queue.autoDetect', '留空自动解析')],
              ] as const
            ).map(([field, label, ph]) => (
              <div key={field}>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                  {label}
                </Text>
                <div style={{ display: 'flex', gap: 6 }}>
                  <Input
                    size="small"
                    style={{ flex: 1 }}
                    disabled={isLocked}
                    value={String(item[field] || '')}
                    placeholder={ph}
                    onChange={(_e, d) => onPatch({ [field]: d.value })}
                  />
                  <Button
                    size="small"
                    icon={<FolderIcon size={13} />}
                    disabled={isLocked}
                    onClick={() => void pickDirFor(field, String(item[field] || ''))}
                  />
                </div>
              </div>
            ))}
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('queue.regenerateSource', '重新生成官方 .eff 源 (--regenerate-source)')}</strong>
              <Switch checked={Boolean(item.regenerateSource)} disabled={isLocked} onChange={(_e, d) => onPatch({ regenerateSource: d.checked })} />
            </div>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10 }}>
              <div>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                  {t('queue.backend', '执行引擎 (--backend)')}
                </Text>
                <StudioSelect
                  value={item.backend || 'blender-exe'}
                  disabled={isLocked}
                  onChange={(v) => onPatch({ backend: v })}
                  options={[
                    { value: 'blender-exe', label: 'Blender 5.2 (blender-exe)' },
                    { value: 'bpy-module', label: 'bpy (bpy-module)' },
                  ]}
                />
              </div>
              <div>
                <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginBottom: 4 }}>
                  {t('queue.sessionMode', '会话模式')}
                </Text>
                <StudioSelect
                  value={item.legacyMultiprocess ? '1' : '0'}
                  disabled={isLocked}
                  onChange={(v) => onPatch({ legacyMultiprocess: v === '1' })}
                  options={[
                    { value: '0', label: t('queue.singleSession', '单会话快速管线') },
                    { value: '1', label: t('queue.legacyMp', '传统多进程 (--legacy-multiprocess)') },
                  ]}
                />
              </div>
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('workspace.audit', '导出后完整审计 (--audit)')}</strong>
              <Switch checked={Boolean(item.audit)} disabled={isLocked} onChange={(_e, d) => onPatch({ audit: d.checked })} />
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('queue.keepBlends', '保留中间 .blend (--keep-blends)')}</strong>
              <Switch checked={Boolean(item.keepBlends)} disabled={isLocked} onChange={(_e, d) => onPatch({ keepBlends: d.checked })} />
            </div>
            <div className="studio-sub-box" style={rowBox}>
              <strong style={{ fontSize: 12.5 }}>{t('queue.noDownload', '禁止自动下载依赖 (--no-download)')}</strong>
              <Switch checked={item.allowDownload === false} disabled={isLocked} onChange={(_e, d) => onPatch({ allowDownload: !d.checked })} />
            </div>
          </div>
        )}
      </div>

      {/* Live Equivalent CLI Footer */}
      <div
        className="queue-left-foot"
        style={{
          padding: '8px 14px',
          borderTop: '1px solid var(--studio-border)',
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          flexShrink: 0,
        }}
      >
        <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--studio-text-muted)', whiteSpace: 'nowrap' }}>
          CLI
        </span>
        <code
          style={{
            flex: 1,
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            fontFamily: 'Consolas, monospace',
            fontSize: 11.5,
            color: 'var(--studio-text-muted)',
          }}
          title={cli}
        >
          {cli}
        </code>
        <Button
          size="small"
          appearance="subtle"
          onClick={() => {
            void navigator.clipboard?.writeText(cli).catch(() => undefined);
            onToast(t('common.copied', '已复制'));
          }}
        >
          {t('common.copy', '复制')}
        </Button>
      </div>

      {/* Real ProfileEditor Drawer */}
      <Drawer
        type="overlay"
        position="end"
        size="medium"
        open={profileOpen && inspectData !== null}
        onOpenChange={(_ev, d) => setProfileOpen(d.open)}
      >
        <DrawerHeader>
          <DrawerHeaderTitle
            action={
              <Button
                appearance="subtle"
                icon={<CloseIcon size={14} />}
                onClick={() => setProfileOpen(false)}
              />
            }
          >
            {item.name} · Profile
          </DrawerHeaderTitle>
        </DrawerHeader>
        <DrawerBody>
          {inspectData ? (
            <ProfileEditor
              inspect={inspectData}
              onSave={(profile) => void saveProfile(profile)}
              onCancel={() => setProfileOpen(false)}
            />
          ) : null}
        </DrawerBody>
      </Drawer>
    </div>
  );
}
