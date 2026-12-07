import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ChevronDownIcon,
  ChevronRightIcon,
  CloseIcon,
  FolderIcon,
  PlusIcon,
  RotateCcwIcon,
  SaveIcon,
  SearchIcon,
  TrashIcon,
} from '../../components/Icons';
import { PillToggle } from '../../components/StudioPrimitives';
import { mergeLodPartsWithBase } from './diskLod';
import type { PackageModel, TogglePreset } from './types';
import { formatSwitchLabel, SectionTitle, SliderRow } from './ViewerPanelPrimitives';

export interface ViewerModelPanelProps {
  darkGlass: boolean;
  model: PackageModel | null;
  variables: Record<string, number>;
  partVisibility: Record<string, boolean>;
  diskLodPending: number | null;
  onSelectDiskLod: (lodLevel: 0 | 1 | 2 | 3) => void;
  onSetVariable: (variable: string, value: number) => void;
  onPreviewVariable: (variable: string | null, value?: number) => void;
  onResetVariables: () => void;
  onSaveStateIni: () => void;
  savingStateIni: boolean;
  presets: TogglePreset[];
  onSavePreset: (name: string) => void;
  onApplyPreset: (preset: TogglePreset) => void;
  onDeletePreset: (id: string) => void;
  onTogglePart: (partName: string, visible: boolean) => void;
  onShowAllParts: (visible: boolean) => void;
  onOpenPicker: () => void;
  onPickFolder: () => void;
}

function fmtLodTris(n: number): string {
  if (n >= 10000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

export function ViewerModelPanel({
  darkGlass,
  model,
  variables,
  partVisibility,
  diskLodPending,
  onSelectDiskLod,
  onSetVariable,
  onPreviewVariable,
  onResetVariables,
  onSaveStateIni,
  savingStateIni,
  presets,
  onSavePreset,
  onApplyPreset,
  onDeletePreset,
  onTogglePart,
  onShowAllParts,
  onOpenPicker,
  onPickFolder,
}: ViewerModelPanelProps) {
  const { t } = useTranslation();
  const [partSearch, setPartSearch] = useState('');
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [presetDraft, setPresetDraft] = useState('');

  const switchGroups = useMemo(() => {
    if (model?.switchGroups?.length) {
      return model.switchGroups;
    }
    return (model?.keySwitches ?? [])
      .filter((sw) => sw.variable)
      .map((sw) => ({
        variable: sw.variable,
        name: sw.variable.replace(/^\$/, ''),
        label: sw.label || sw.section,
        key: sw.key,
        type: sw.type,
        defaultValue: sw.values[0] ?? 0,
        currentValue: sw.values[0] ?? 0,
        values: sw.values,
        valuePartCounts: {} as Record<string, number>,
      }));
  }, [model]);

  const diskLodTotals = useMemo(() => {
    const totals: Record<0 | 1 | 2 | 3, { tris: number; parts: number; available: boolean }> = {
      0: { tris: 0, parts: 0, available: Boolean(model) },
      1: { tris: 0, parts: 0, available: false },
      2: { tris: 0, parts: 0, available: false },
      3: { tris: 0, parts: 0, available: false },
    };
    if (!model) return totals;
    const sumParts = (entries: PackageModel['parts'] | undefined) => {
      let tris = 0;
      let count = 0;
      for (const entry of Object.values(entries ?? {})) {
        const meta = model.meshMeta?.[entry.mesh];
        if (meta && !meta.error) {
          tris += Math.floor((meta.indexCount ?? 0) / 3);
          count += 1;
        }
      }
      return { tris, parts: count };
    };
    const base = sumParts(model.lodInfo?.baseParts ?? model.parts);
    totals[0] = { ...base, available: true };
    for (const lvl of [1, 2, 3] as const) {
      const entries = mergeLodPartsWithBase(
        model.lodInfo?.baseParts ?? model.parts,
        model.lodInfo?.lodParts?.[String(lvl)],
      );
      const sum = sumParts(entries);
      totals[lvl] = { ...sum, available: Boolean(entries && sum.parts > 0) };
    }
    return totals;
  }, [model]);

  const hasSwitchesOrShapes =
    switchGroups.length > 0 || (model?.shapeControls?.length ?? 0) > 0;
  const [modelSubTab, setModelSubTab] = useState<'switches' | 'parts'>(() =>
    hasSwitchesOrShapes ? 'switches' : 'parts',
  );

  useEffect(() => {
    setModelSubTab(hasSwitchesOrShapes ? 'switches' : 'parts');
  }, [model?.id, hasSwitchesOrShapes]);

  const partGroups = useMemo(() => {
    const query = partSearch.trim().toLowerCase();
    if (model?.partGroups?.length && !model.activeLodLevel) {
      return model.partGroups
        .map((grp) => ({
          ...grp,
          parts: grp.parts.filter(
            (part) =>
              !query ||
              part.name.toLowerCase().includes(query) ||
              part.displayName.toLowerCase().includes(query) ||
              grp.label.toLowerCase().includes(query),
          ),
        }))
        .filter((grp) => grp.parts.length > 0);
    }
    const names = Object.keys(model?.parts ?? {}).filter(
      (name) => !query || name.toLowerCase().includes(query),
    );
    return names.length
      ? [
        {
          key: 'all',
          label: t('viewer.parts', 'Parts'),
          parts: names.map((name) => ({ name, displayName: name.replace(/^Part/, '') })),
        },
      ]
      : [];
  }, [model, partSearch, t]);

  return (
    <>
      <div className="wf-model-pkg">
        <span className="wf-model-pkg-name" title={model?.id || ''}>
          {model?.id || '—'}
        </span>
        <button
          type="button"
          className="wf-model-mini-btn"
          onClick={onPickFolder}
          title={t('viewer.pickFolder', '选择文件夹…')}
        >
          <FolderIcon size={12} />
        </button>
        <button
          type="button"
          className="wf-model-mini-btn"
          onClick={onOpenPicker}
          title={t('viewer.switchPkg', '切换模组')}
        >
          {t('viewer.switchPkg', '切换模组')}
        </button>
      </div>

      {model?.lodInfo?.hasRealLods ? (
        <div className="wf-model-lod-strip">
          <div className="wf-model-lod-head">
            <span>{t('viewer.diskLod', '磁盘 LOD')}</span>
            <small>{t('viewer.diskLodHint', '包内真实网格')}</small>
          </div>
          <div className="wf-model-lod-buttons" role="group" aria-label={t('viewer.diskLod', '磁盘 LOD')}>
            {([0, 1, 2, 3] as const).map((lvl) => {
              const info = diskLodTotals[lvl];
              const active = (model.activeLodLevel ?? 0) === lvl;
              const pending = diskLodPending === lvl;
              return (
                <button
                  key={lvl}
                  type="button"
                  className="wf-segment"
                  aria-pressed={active}
                  disabled={!info.available || diskLodPending !== null}
                  title={info.available ? `${info.tris.toLocaleString()} tris · ${info.parts} parts` : t('viewer.diskLodMissing', '该 LOD 未包含在 Mod 内')}
                  onClick={() => onSelectDiskLod(lvl)}
                >
                  LOD{lvl} {pending ? '…' : info.available ? fmtLodTris(info.tris) : '—'}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      <div className="wf-model-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-pressed={modelSubTab === 'switches'}
          aria-selected={modelSubTab === 'switches'}
          onClick={() => setModelSubTab('switches')}
        >
          <span>{t('viewer.keySwitches', '按键开关')}</span>
          <small>{switchGroups.length}</small>
        </button>
        <button
          type="button"
          role="tab"
          aria-pressed={modelSubTab === 'parts'}
          aria-selected={modelSubTab === 'parts'}
          onClick={() => setModelSubTab('parts')}
        >
          <span>{t('viewer.parts', '部件')}</span>
          <small>{Object.keys(model?.parts ?? {}).length}</small>
        </button>
      </div>

      {modelSubTab === 'switches' ? (
        <>
          <div className="wf-model-scroll">
            {switchGroups.length ? (
              <div className="wf-switch-grid">
                {switchGroups.map((sw) => {
                  const current = variables[sw.name] ?? sw.defaultValue ?? 0;
                  const values = sw.values.length ? sw.values : [0, 1];
                  const inlinePills = values.length <= 4;
                  return (
                    <div
                      key={sw.name}
                      className="wf-switch-card"
                      onMouseLeave={() => onPreviewVariable(null)}
                    >
                      <div className="wf-switch-head">
                        <span
                          className="wf-switch-label"
                          title={`${sw.variable}${sw.key ? ` [${sw.key}]` : ''}`}
                        >
                          {formatSwitchLabel(sw.label)}
                        </span>
                        {sw.key ? <span className="wf-keycap">{sw.key}</span> : null}
                      </div>

                      {inlinePills ? (
                        <div
                          className="wf-switch-track"
                          style={{
                            gridTemplateColumns: `repeat(${values.length}, minmax(0, 1fr))`,
                          }}
                        >
                          {values.map((val) => {
                            const active = current === val;
                            const partCount = sw.valuePartCounts?.[String(val)];
                            return (
                              <button
                                key={val}
                                type="button"
                                className="wf-switch-pill"
                                aria-pressed={active}
                                onClick={() => {
                                  onPreviewVariable(null);
                                  onSetVariable(sw.variable, val);
                                }}
                                onMouseEnter={() => onPreviewVariable(sw.variable, val)}
                                title={partCount ? `${val} · ${partCount} parts` : String(val)}
                              >
                                {val}
                                {values.length <= 2 && partCount ? (
                                  <small>({partCount})</small>
                                ) : null}
                              </button>
                            );
                          })}
                        </div>
                      ) : (
                        <select
                          className="wf-select"
                          aria-label={formatSwitchLabel(sw.label)}
                          value={String(current)}
                          onChange={(event) => {
                            onPreviewVariable(null);
                            onSetVariable(sw.variable, Number(event.target.value));
                          }}
                        >
                          {values.map((val) => {
                            const partCount = sw.valuePartCounts?.[String(val)];
                            return (
                              <option key={val} value={String(val)}>
                                {`${val}${partCount ? ` (${partCount})` : ''}`}
                              </option>
                            );
                          })}
                        </select>
                      )}
                    </div>
                  );
                })}
              </div>
            ) : (
              <div
                style={{
                  padding: '14px 4px',
                  textAlign: 'center',
                  fontSize: 12,
                  color: 'var(--wf-muted)',
                }}
              >
                {t('viewer.noSwitches', '无按键开关')}
              </div>
            )}

            {model?.shapeControls?.length ? (
              <div>
                <SectionTitle>{t('viewer.shapeControls', '形态控制')}</SectionTitle>
                {model.shapeControls.map((sc) => {
                  const varName = sc.variable.replace(/^\$/, '');
                  return (
                    <SliderRow
                      key={sc.section}
                      label={sc.label || varName}
                      value={variables[varName] ?? 0}
                      min={Number(sc.min) || 0}
                      max={Number(sc.max) || 1}
                      step={0.05}
                      onChange={(val) => onSetVariable(sc.variable, val)}
                    />
                  );
                })}
              </div>
            ) : null}

            {presets.length > 0 || hasSwitchesOrShapes ? (
              <div className="wf-preset-box">
                <form
                  className="wf-preset-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    if (presetDraft.trim()) {
                      onSavePreset(presetDraft.trim());
                      setPresetDraft('');
                    }
                  }}
                >
                  <input
                    type="text"
                    className="wf-preset-input"
                    placeholder={t('viewer.presetNamePlaceholder', '保存当前搭配为预设…')}
                    value={presetDraft}
                    onChange={(event) => setPresetDraft(event.target.value)}
                  />
                  <button
                    type="submit"
                    className="wf-preset-add"
                    disabled={!presetDraft.trim()}
                    aria-label={t('viewer.presetNamePlaceholder', '保存预设')}
                    title={t('viewer.presetNamePlaceholder', '保存预设')}
                  >
                    <PlusIcon size={13} />
                  </button>
                </form>
                {presets.length > 0 ? (
                  <div className="wf-preset-chips">
                    {presets.map((pr) => (
                      <span key={pr.id} className="wf-preset-chip">
                        <button type="button" onClick={() => onApplyPreset(pr)}>
                          {pr.name}
                        </button>
                        <button
                          type="button"
                          aria-label={t('common.delete', '删除')}
                          onClick={() => onDeletePreset(pr.id)}
                        >
                          <TrashIcon size={10} />
                        </button>
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="wf-model-footer">
            <button
              type="button"
              className="wf-btn-ghost"
              onClick={onResetVariables}
              disabled={!model}
            >
              <RotateCcwIcon size={12} />
              <span>{t('viewer.resetSwitches', '重置开关')}</span>
            </button>
            <button
              type="button"
              className="wf-btn-primary"
              disabled={!model || savingStateIni || model.capabilities?.saveState === false}
              onClick={onSaveStateIni}
              title={t('viewer.saveStateHint', '写入 mod 目录 state.ini')}
            >
              <SaveIcon size={12} />
              <span>{t('viewer.saveState', '保存 state.ini')}</span>
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="wf-parts-toolbar">
            <label className="wf-parts-search">
              <SearchIcon size={12} className="wf-search-icon" />
              <input
                type="text"
                placeholder={t('viewer.searchParts', '过滤部件…')}
                value={partSearch}
                onChange={(event) => setPartSearch(event.target.value)}
              />
              {partSearch ? (
                <button
                  type="button"
                  className="wf-search-clear"
                  aria-label={t('common.clear', '清除')}
                  onClick={() => setPartSearch('')}
                >
                  <CloseIcon size={11} />
                </button>
              ) : null}
            </label>
            <button
              type="button"
              className="wf-model-mini-btn"
              onClick={() => onShowAllParts(true)}
            >
              {t('viewer.showAll', '全显')}
            </button>
            <button
              type="button"
              className="wf-model-mini-btn"
              onClick={() => onShowAllParts(false)}
            >
              {t('viewer.hideAll', '全隐')}
            </button>
          </div>

          <div className="wf-model-scroll">
            {partGroups.map((grp) => {
              const isCollapsed = collapsedGroups[grp.key] ?? false;
              return (
                <div key={grp.key} className="wf-part-group">
                  <button
                    type="button"
                    className="wf-part-group-head"
                    aria-expanded={!isCollapsed}
                    onClick={() =>
                      setCollapsedGroups((prev) => ({ ...prev, [grp.key]: !prev[grp.key] }))
                    }
                  >
                    {isCollapsed ? <ChevronRightIcon size={12} /> : <ChevronDownIcon size={12} />}
                    <span
                      style={{
                        flex: 1,
                        textAlign: 'left',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {grp.label}
                    </span>
                    <span className="wf-part-group-count">{grp.parts.length}</span>
                  </button>
                  {!isCollapsed ? (
                    <div
                      style={{
                        padding: '2px 0 4px 4px',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 1,
                      }}
                    >
                      {grp.parts.map((part) => {
                        const expr = model?.parts[part.name]?.visible;
                        return (
                          <div key={part.name} className="wf-part-row">
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div className="wf-part-name" title={part.name}>
                                {part.displayName}
                              </div>
                              {expr && expr !== '1' ? (
                                <div className="wf-part-expr" title={expr}>
                                  {expr}
                                </div>
                              ) : null}
                            </div>
                            <PillToggle
                              checked={partVisibility[part.name] !== false}
                              onChange={(vis) => onTogglePart(part.name, vis)}
                              dark={darkGlass}
                              label={part.displayName}
                            />
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </>
      )}
    </>
  );
}
