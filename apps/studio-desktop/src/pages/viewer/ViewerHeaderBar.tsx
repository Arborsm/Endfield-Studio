import { type MutableRefObject } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ActivityIcon,
  BulbIcon,
  CameraIcon,
  EyeIcon,
  EyeOffIcon,
  FolderIcon,
  GlobeIcon,
  GridIcon,
  HomeIcon,
  MaximizeIcon,
  MinimizeIcon,
  MoonIcon,
  PaletteIcon,
  SlidersIcon,
  SunIcon,
  VideoIcon,
  ViewerIcon,
  WireframeIcon,
} from '../../components/Icons';
import type { PerfStats } from '../../viewer/EffScene';
import type { EffShadingConfig } from '../../viewer/effToonMaterial';
import { BackdropChoices } from './BackdropChoices';
import type { CompareSourceState } from './useViewerCapture';
import type { PackageModel, ViewerTab } from './types';
import { ViewerPerfHud } from './ViewerPerfHud';

const VOICE_LANGUAGES: Record<string, string> = {
  CN: '中文',
  EN: 'English',
  JP: '日本語',
  KR: '한국어',
};

export interface ViewerHeaderBarProps {
  showHud: boolean;
  onToggleHud: () => void;
  darkGlass: boolean;
  pillCls: string;
  studioLight: boolean;
  isEn: boolean;
  onToggleLanguage: () => void;
  onNavigateHome: () => void;
  onPickFolder: () => void;
  model: PackageModel | null;
  pickerOpen: boolean;
  onTogglePicker: () => void;
  rightVisible: boolean;
  rightTab: ViewerTab | null;
  onSelectInspectorTab: (tab: ViewerTab) => void;
  onOpenInspectorFromSettings: (tab: ViewerTab) => void;
  showPerf: boolean;
  onTogglePerf: (next: boolean) => void;
  firstRenderMs: number | null;
  statsReport: MutableRefObject<((value: PerfStats) => void) | null>;
  shading: EffShadingConfig;
  onPatchShading: (patch: Partial<EffShadingConfig>) => void;
  onShoot: (scale: 1 | 2) => void;
  isModPackage: boolean;
  savingCover: boolean;
  coverToast: string;
  onSaveAsCover: () => void;
  compareSource: CompareSourceState | null;
  onToggleCompareOriginal: () => void;
  viewerFullscreen: boolean;
  onToggleFullscreen: () => void;
  backdropId: string;
  customBg: string;
  onSelectBackdrop: (id: string) => void;
  onCustomBgChange: (color: string) => void;
  settingsOpen: boolean;
  onToggleSettings: () => void;
  effects: boolean;
  onChangeEffects: (next: boolean) => void;
  particles: boolean;
  onChangeParticles: (next: boolean) => void;
  shadows: boolean;
  onChangeShadows: (next: boolean) => void;
  showGroundShadow: boolean;
  onChangeGroundShadow: (next: boolean) => void;
  stageYaw: number;
  onChangeStageYaw: (yaw: number) => void;
  useCameraTracks: boolean;
  onChangeUseCameraTracks: (next: boolean) => void;
  showCenter: boolean;
  onChangeShowCenter: (next: boolean) => void;
  showAxes: boolean;
  onChangeShowAxes: (next: boolean) => void;
  showFaders: boolean;
  onChangeShowFaders: (next: boolean) => void;
  orthographic: boolean;
  onChangeOrthographic: (next: boolean) => void;
  fov: number;
  onChangeFov: (fov: number) => void;
  showGrid: boolean;
  onChangeShowGrid: (next: boolean) => void;
  showPlayback: boolean;
  onChangeShowPlayback: (next: boolean) => void;
  autoPlayDefaultClip: boolean;
  onChangeAutoPlayDefaultClip: (next: boolean) => void;
  autoBlink: boolean;
  onChangeAutoBlink: (next: boolean) => void;
  muted: boolean;
  onChangeMuted: (next: boolean) => void;
  volume: number;
  onChangeVolume: (next: number) => void;
  voiceLanguage: string;
  onChangeVoiceLanguage: (lang: string) => void;
  resolution: number;
  onChangeResolution: (res: number) => void;
  showProps: boolean;
  onChangeShowProps: (next: boolean) => void;
  showSkeleton: boolean;
  onChangeShowSkeleton: (next: boolean) => void;
  onResetSettings: () => void;
}

function renderSettingSwitch(
  label: string,
  checked: boolean,
  toggle: (next: boolean) => void,
) {
  return (
    <label key={label} className="wf-setting-row">
      <span>{label}</span>
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        onChange={(event) => toggle(event.target.checked)}
      />
    </label>
  );
}

export function ViewerHeaderBar({
  showHud,
  onToggleHud,
  darkGlass,
  pillCls,
  studioLight,
  isEn,
  onToggleLanguage,
  onNavigateHome,
  onPickFolder,
  model,
  pickerOpen,
  onTogglePicker,
  rightVisible,
  rightTab,
  onSelectInspectorTab,
  onOpenInspectorFromSettings,
  showPerf,
  onTogglePerf,
  firstRenderMs,
  statsReport,
  shading,
  onPatchShading,
  onShoot,
  isModPackage,
  savingCover,
  coverToast,
  onSaveAsCover,
  compareSource,
  onToggleCompareOriginal,
  viewerFullscreen,
  onToggleFullscreen,
  backdropId,
  customBg,
  onSelectBackdrop,
  onCustomBgChange,
  settingsOpen,
  onToggleSettings,
  effects,
  onChangeEffects,
  particles,
  onChangeParticles,
  shadows,
  onChangeShadows,
  showGroundShadow,
  onChangeGroundShadow,
  stageYaw,
  onChangeStageYaw,
  useCameraTracks,
  onChangeUseCameraTracks,
  showCenter,
  onChangeShowCenter,
  showAxes,
  onChangeShowAxes,
  showFaders,
  onChangeShowFaders,
  orthographic,
  onChangeOrthographic,
  fov,
  onChangeFov,
  showGrid,
  onChangeShowGrid,
  showPlayback,
  onChangeShowPlayback,
  autoPlayDefaultClip,
  onChangeAutoPlayDefaultClip,
  autoBlink,
  onChangeAutoBlink,
  muted,
  onChangeMuted,
  volume,
  onChangeVolume,
  voiceLanguage,
  onChangeVoiceLanguage,
  resolution,
  onChangeResolution,
  showProps,
  onChangeShowProps,
  showSkeleton,
  onChangeShowSkeleton,
  onResetSettings,
}: ViewerHeaderBarProps) {
  const { t } = useTranslation();
  const extras = (zh: string, en: string) => (isEn ? en : zh);
  const inspectors = [
    ['model', extras('部件与变量', 'Parts and variables'), ViewerIcon],
    ['lod', extras('LOD 与显存优化', 'LOD & VRAM'), GridIcon],
    ['shading', extras('材质参数', 'Material settings'), PaletteIcon],
    ['lighting', extras('环境光', 'Scene lighting'), BulbIcon],
    ['camera', extras('摄影', 'Camera'), VideoIcon],
  ] as const;

  const shadingSetting = (key: keyof EffShadingConfig, label: string) =>
    renderSettingSwitch(label, Boolean(shading[key]), (val) => onPatchShading({ [key]: val }));

  return (
    <>
      {showHud ? (
        <div className="wf-head-left">
          <button
            type="button"
            className={`${pillCls} wf-top-action`}
            onClick={onNavigateHome}
            title={t('nav.home')}
          >
            <HomeIcon size={17} />
          </button>
          {model ? (
            <>
              <button
                type="button"
                className={`${pillCls} wf-top-action`}
                onClick={onPickFolder}
                title={t('viewer.pickFolder')}
              >
                <FolderIcon size={16} />
              </button>
              <button
                type="button"
                className={`${pillCls} wf-package-name`}
                title={`${model.charDisplay ? `${model.charDisplay} · ` : ''}${t('viewer.switchPkg')} · ${model.packageDir}`}
                aria-expanded={pickerOpen}
                onClick={onTogglePicker}
              >
                <span>{model.charDisplay || t('viewer.packages')}</span>
                <strong>{model.id}</strong>
              </button>
              <nav
                className={`${pillCls} wf-inspector-bar`}
                aria-label={extras('查看器工具', 'Viewer tools')}
              >
                {inspectors.map(([tab, label, Icon]) => (
                  <button
                    type="button"
                    key={tab}
                    title={label}
                    aria-label={label}
                    aria-pressed={Boolean(rightVisible && rightTab === tab)}
                    onClick={() => onSelectInspectorTab(tab)}
                  >
                    <Icon size={15} />
                    <span>{label}</span>
                    {tab === 'lod' && (model.activeLodLevel ?? 0) > 0 ? (
                      <em className="wf-inspector-lod-pill">LOD{model.activeLodLevel}</em>
                    ) : null}
                  </button>
                ))}
              </nav>
            </>
          ) : null}
          {model && showPerf ? (
            <ViewerPerfHud
              pillCls={pillCls}
              firstRenderMs={firstRenderMs}
              report={statsReport}
            />
          ) : null}
        </div>
      ) : null}

      <div className={`wf-quick ${darkGlass ? 'wf-dark' : ''}`}>
        <button
          type="button"
          className="wf-icon-btn"
          onClick={onToggleHud}
          title={showHud ? t('viewer.hideHud', '隐藏 HUD') : t('viewer.showHud', '显示 HUD')}
        >
          {showHud ? <EyeIcon size={15} /> : <EyeOffIcon size={15} />}
        </button>
        <button
          type="button"
          className="wf-icon-btn"
          aria-pressed={showPerf}
          title={t('viewer.togglePerf')}
          onClick={() => onTogglePerf(!showPerf)}
        >
          <ActivityIcon size={15} />
        </button>
        <button
          type="button"
          className="wf-icon-btn"
          aria-pressed={shading.wireframe}
          title={t('viewer.shading.wireframe')}
          onClick={() => onPatchShading({ wireframe: !shading.wireframe })}
        >
          <WireframeIcon size={15} />
        </button>
        <button
          type="button"
          className="wf-icon-btn"
          onClick={() => onShoot(1)}
          title={t('viewer.screenshot', '截图')}
        >
          <CameraIcon size={15} />
        </button>
        {isModPackage ? (
          <button
            type="button"
            className="wf-icon-btn wf-labeled"
            disabled={savingCover}
            onClick={onSaveAsCover}
            title={t('viewer.saveCover', '设为封面')}
          >
            <span>{coverToast || t('viewer.saveCover', '设为封面')}</span>
          </button>
        ) : null}
        {compareSource || model?.officialBasePath ? (
          <button
            type="button"
            className="wf-icon-btn wf-labeled"
            aria-pressed={Boolean(compareSource)}
            onClick={onToggleCompareOriginal}
            style={compareSource ? { color: '#2563EB', fontWeight: 600 } : undefined}
            title={
              compareSource
                ? t('viewer.backToMod', '返回模组')
                : t('viewer.compareOriginal', '对比原版')
            }
          >
            <span>
              {compareSource
                ? t('viewer.backToMod', '返回模组')
                : t('viewer.compareOriginal', '对比原版')}
            </span>
          </button>
        ) : null}
        <button
          type="button"
          className="wf-icon-btn"
          onClick={onToggleFullscreen}
          title={
            viewerFullscreen
              ? t('viewer.exitFullscreen', '退出全屏')
              : t('viewer.fullscreen', '沉浸全屏')
          }
        >
          {viewerFullscreen ? <MinimizeIcon size={15} /> : <MaximizeIcon size={15} />}
        </button>
        <button
          type="button"
          className="wf-icon-btn"
          onClick={() =>
            onSelectBackdrop(backdropId === 'studio-light' ? 'studio-dark' : 'studio-light')
          }
          title={t('viewer.toggleStudioTheme', '切换浅/深摄影棚')}
        >
          {studioLight ? <MoonIcon size={15} /> : <SunIcon size={15} />}
        </button>
        <button
          type="button"
          className="wf-icon-btn wf-labeled"
          title={t('common.language')}
          onClick={onToggleLanguage}
        >
          <GlobeIcon size={15} />
          <span>{isEn ? 'English' : '简体中文'}</span>
        </button>
        <button
          type="button"
          className="wf-icon-btn wf-labeled"
          data-settings-button
          aria-expanded={settingsOpen}
          onClick={onToggleSettings}
        >
          <SlidersIcon size={15} />
          <span>{t('viewer.settings')}</span>
        </button>

        {settingsOpen ? (
          <section className={`${pillCls} wf-settings`} aria-label={t('viewer.settings')}>
            <h3>{t('viewer.dock.shading')}</h3>
            {shadingSetting('toonEnabled', t('viewer.dock.shading'))}
            {shadingSetting('outlineEnabled', extras('描边', 'Outlines'))}
            {shadingSetting('litOutlines', extras('光照描边', 'Lit outlines'))}
            {shadingSetting('useNormalMap', extras('表面细节', 'Surface details'))}
            {shadingSetting('useHairHighlight', extras('头发高光', 'Hair highlights'))}
            {shadingSetting('eyeThroughHair', extras('眼睛透过头发', 'Eyes through hair'))}
            {shadingSetting('saturationLift', extras('鲜艳高光', 'Vivid highlights'))}
            {shadingSetting('useEmission', extras('发光', 'Emission'))}
            {renderSettingSwitch(t('viewer.effects'), effects, onChangeEffects)}
            {renderSettingSwitch(extras('粒子', 'Particles'), particles, onChangeParticles)}

            <h3>{extras('光照', 'Lighting')}</h3>
            {renderSettingSwitch(t('viewer.shadow'), shadows, onChangeShadows)}
            {shadingSetting('overlayShadows', extras('头发与眼部阴影', 'Hair and eye shadows'))}
            {shadingSetting('lockLight', t('viewer.shading.lockLight'))}
            {shadingSetting('rimEnabled', t('viewer.rim'))}
            {renderSettingSwitch(
              t('viewer.shading.groundShadow'),
              showGroundShadow,
              onChangeGroundShadow,
            )}
            <label>
              {t('viewer.shading.brightness')} <output>{shading.brightness.toFixed(2)}</output>
              <input
                type="range"
                min=".5"
                max="3.5"
                step=".05"
                value={shading.brightness}
                onChange={(event) => onPatchShading({ brightness: Number(event.target.value) })}
              />
            </label>
            <label>
              {t('viewer.lighting.yaw')} <output>{stageYaw}°</output>
              <input
                type="range"
                min="-180"
                max="180"
                value={stageYaw}
                onChange={(event) => onChangeStageYaw(Number(event.target.value))}
              />
            </label>

            <h3>{extras('镜头', 'Camera')}</h3>
            {renderSettingSwitch(
              t('viewer.cameraTracks'),
              useCameraTracks,
              onChangeUseCameraTracks,
            )}
            {renderSettingSwitch(
              extras('显示旋转中心', 'Show orbit center'),
              showCenter,
              onChangeShowCenter,
            )}
            {renderSettingSwitch(extras('视图坐标轴', 'View axes'), showAxes, onChangeShowAxes)}
            {renderSettingSwitch(
              extras('镜头与光照控制', 'Camera and light controls'),
              showFaders,
              onChangeShowFaders,
            )}
            {renderSettingSwitch(t('viewer.ortho'), orthographic, onChangeOrthographic)}
            <label>
              FOV <output>{fov}°</output>
              <input
                type="range"
                min="10"
                max="80"
                value={fov}
                onChange={(event) => onChangeFov(Number(event.target.value))}
              />
            </label>

            <h3>{t('viewer.dock.backdrop')}</h3>
            <BackdropChoices
              id={backdropId}
              color={customBg}
              select={onSelectBackdrop}
              custom={onCustomBgChange}
            />
            {renderSettingSwitch(t('viewer.backdrop.grid'), showGrid, onChangeShowGrid)}

            <h3>{extras('播放', 'Playback')}</h3>
            {renderSettingSwitch(
              extras('播放栏', 'Playback bar'),
              showPlayback,
              onChangeShowPlayback,
            )}
            {renderSettingSwitch(
              t('viewer.anim.autoPlayDefault'),
              autoPlayDefaultClip,
              onChangeAutoPlayDefaultClip,
            )}
            {renderSettingSwitch(
              t('viewer.face.autoBlink', '自动眨眼'),
              autoBlink,
              onChangeAutoBlink,
            )}
            {renderSettingSwitch(extras('动画音效', 'Animation audio'), !muted, (on) =>
              onChangeMuted(!on),
            )}
            <label>
              {extras('动画音量', 'Animation volume')}{' '}
              <output>{Math.round(volume * 100)}%</output>
              <input
                type="range"
                min="0"
                max="1"
                step=".01"
                value={volume}
                onChange={(event) => onChangeVolume(Number(event.target.value))}
              />
            </label>
            <label className="wf-setting-row">
              {extras('游戏语音', 'Voice language')}
              <select
                value={voiceLanguage}
                onChange={(event) => onChangeVoiceLanguage(event.target.value)}
              >
                {Object.entries(VOICE_LANGUAGES).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>

            <h3>{extras('分辨率', 'Resolution')}</h3>
            <div className="wf-quality">
              {[0.75, 1, 1.5].map((val, idx) => (
                <button
                  type="button"
                  key={val}
                  aria-pressed={resolution === val}
                  onClick={() => onChangeResolution(val)}
                >
                  {(isEn ? ['Performance', 'Standard', 'High'] : ['性能', '标准', '高'])[idx]}
                </button>
              ))}
            </div>

            <h3>{extras('其他', 'Other')}</h3>
            {renderSettingSwitch(t('viewer.props'), showProps, onChangeShowProps)}
            {renderSettingSwitch(extras('骨骼', 'Skeleton'), showSkeleton, onChangeShowSkeleton)}
            {shadingSetting('wireframe', extras('线框', 'Wireframe'))}
            {renderSettingSwitch(t('viewer.togglePerf'), showPerf, onTogglePerf)}
            <div className="wf-inspector-links">
              {inspectors.map(([tab, label, Icon]) => (
                <button
                  type="button"
                  key={tab}
                  onClick={() => onOpenInspectorFromSettings(tab)}
                >
                  <Icon size={15} />
                  {label}
                </button>
              ))}
            </div>
            <button type="button" onClick={() => onShoot(2)} disabled={!model}>
              <CameraIcon size={15} />
              {t('viewer.screenshot2x')}
            </button>
            <button type="button" onClick={onResetSettings}>
              {extras('重置设置', 'Reset settings')}
            </button>
          </section>
        ) : null}
      </div>
    </>
  );
}
