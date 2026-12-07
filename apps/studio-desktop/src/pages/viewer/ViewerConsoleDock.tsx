import { type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import {
  BulbIcon,
  ChevronRightIcon,
  FilmIcon,
  GridIcon,
  ImageIcon,
  LockIcon,
  PaletteIcon,
  PauseIcon,
  PlayIcon,
  RepeatIcon,
  RotateCcwIcon,
  SkipNextIcon,
  SkipPrevIcon,
  SmileIcon,
  SunIcon,
  UnlockIcon,
  ViewerIcon,
  VoiceIcon,
} from '../../components/Icons';
import type { ClipInfo, PlaybackState } from '../../viewer/animation';
import type { EffShadingConfig } from '../../viewer/effToonMaterial';
import { BackdropChoices } from './BackdropChoices';
import type { ViewerTab } from './types';

const VOICE_LANGUAGES: Record<string, string> = {
  CN: '中文',
  EN: 'English',
  JP: '日本語',
  KR: '한국어',
};

export interface ViewerConsoleDockProps {
  showHud: boolean;
  hasModel: boolean;
  loading: boolean;
  pillCls: string;
  isEn: boolean;
  compact: boolean;
  pickerOpen: boolean;
  voiceOpen: boolean;
  backdropOpen: boolean;
  panels: ViewerTab[];
  voiceLanguage: string;
  onChangeVoiceLanguage: (lang: string) => void;
  backdropId: string;
  customBg: string;
  onSelectBackdrop: (id: string) => void;
  onCustomBgChange: (color: string) => void;
  showFloorRings: boolean;
  onChangeFloorRings: (next: boolean) => void;
  showGroundShadow: boolean;
  onChangeGroundShadow: (next: boolean) => void;
  showGrid: boolean;
  onChangeShowGrid: (next: boolean) => void;
  clips: ClipInfo[];
  selectedClip: string;
  showPlayback: boolean;
  playback: PlaybackState;
  progressSliderRef: RefObject<HTMLInputElement | null>;
  progressTimeRef: RefObject<HTMLSpanElement | null>;
  onStepClip: (dir: -1 | 1) => void;
  onStepFrame: (dir: -1 | 1) => void;
  onTogglePlayPause: () => void;
  onCycleSpeed: () => void;
  onSeekClip: (seconds: number) => void;
  onToggleLoop: () => void;
  muted: boolean;
  onToggleMuted: () => void;
  shading: EffShadingConfig;
  onPatchShading: (patch: Partial<EffShadingConfig>) => void;
  shadows: boolean;
  onChangeShadows: (next: boolean) => void;
  hasProps: boolean;
  showProps: boolean;
  onChangeShowProps: (next: boolean) => void;
  effects: boolean;
  onChangeEffects: (next: boolean) => void;
  cameraLocked: boolean;
  onToggleCameraLock: () => void;
  onResetView: () => void;
  onDockTabClick: (id: ViewerTab | 'packages') => void;
  showFaders: boolean;
  turntable: boolean;
  onToggleTurntable: () => void;
  orthographic: boolean;
  onToggleOrthographic: () => void;
  stageYaw: number;
  onChangeStageYaw: (yaw: number) => void;
  fov: number;
  onChangeFov: (fov: number) => void;
}

function renderStageSwitch(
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

export function ViewerConsoleDock({
  showHud,
  hasModel,
  loading,
  pillCls,
  isEn,
  compact,
  pickerOpen,
  voiceOpen,
  backdropOpen,
  panels,
  voiceLanguage,
  onChangeVoiceLanguage,
  backdropId,
  customBg,
  onSelectBackdrop,
  onCustomBgChange,
  showFloorRings,
  onChangeFloorRings,
  showGroundShadow,
  onChangeGroundShadow,
  showGrid,
  onChangeShowGrid,
  clips,
  selectedClip,
  showPlayback,
  playback,
  progressSliderRef,
  progressTimeRef,
  onStepClip,
  onStepFrame,
  onTogglePlayPause,
  onCycleSpeed,
  onSeekClip,
  onToggleLoop,
  muted,
  onToggleMuted,
  shading,
  onPatchShading,
  shadows,
  onChangeShadows,
  hasProps,
  showProps,
  onChangeShowProps,
  effects,
  onChangeEffects,
  cameraLocked,
  onToggleCameraLock,
  onResetView,
  onDockTabClick,
  showFaders,
  turntable,
  onToggleTurntable,
  orthographic,
  onToggleOrthographic,
  stageYaw,
  onChangeStageYaw,
  fov,
  onChangeFov,
}: ViewerConsoleDockProps) {
  const { t } = useTranslation();
  const extras = (zh: string, en: string) => (isEn ? en : zh);

  const dockTabs: Array<{
    id: ViewerTab | 'packages';
    labelKey: string;
    fb: string;
    Icon: typeof FilmIcon;
  }> = [
      { id: 'animation', labelKey: 'viewer.dock.animation', fb: '动画', Icon: FilmIcon },
      { id: 'packages', labelKey: 'viewer.dock.model', fb: '模型', Icon: ViewerIcon },
      { id: 'lod', labelKey: 'viewer.dock.lod', fb: 'LOD', Icon: GridIcon },
      { id: 'backdrop', labelKey: 'viewer.dock.backdrop', fb: '背景', Icon: ImageIcon },
      { id: 'voice', labelKey: 'viewer.voiceMenu', fb: extras('游戏语音', 'Game voice'), Icon: VoiceIcon },
      { id: 'expression', labelKey: 'viewer.dock.expression', fb: '表情', Icon: SmileIcon },
      { id: 'shading', labelKey: 'viewer.dock.shading', fb: '着色', Icon: PaletteIcon },
    ];

  const timelineMax = Math.max(
    0.01,
    playback.duration || clips.find((clip) => clip.file === selectedClip)?.duration || 1,
  );

  return (
    <>
      {showHud && hasModel && !loading ? (
        <div className="wf-console">
          {voiceOpen ? (
            <section className={`${pillCls} wf-background-tray wf-voice-tray`}>
              <h3>{extras('游戏语音', 'Game voice')}</h3>
              <div
                className="wf-language-options"
                role="radiogroup"
                aria-label={extras('游戏语音', 'Game voice')}
              >
                {Object.entries(VOICE_LANGUAGES).map(([value, label]) => (
                  <button
                    type="button"
                    role="radio"
                    aria-checked={voiceLanguage === value}
                    key={value}
                    onClick={() => onChangeVoiceLanguage(value)}
                  >
                    {voiceLanguage === value ? '✓ ' : ''}
                    {label}
                  </button>
                ))}
              </div>
            </section>
          ) : null}

          {backdropOpen ? (
            <section className={`${pillCls} wf-background-tray`}>
              <h3>{t('viewer.dock.backdrop')}</h3>
              <BackdropChoices
                id={backdropId}
                color={customBg}
                select={onSelectBackdrop}
                custom={onCustomBgChange}
              />
              <div className="wf-stage-choices">
                {renderStageSwitch(
                  t('viewer.backdrop.floorRings'),
                  showFloorRings,
                  onChangeFloorRings,
                )}
                {renderStageSwitch(
                  t('viewer.shading.groundShadow'),
                  showGroundShadow,
                  onChangeGroundShadow,
                )}
                {renderStageSwitch(t('viewer.backdrop.grid'), showGrid, onChangeShowGrid)}
              </div>
            </section>
          ) : null}

          {clips.length > 0 && showPlayback ? (
            <div className={`${pillCls} wf-playback`} aria-label={t('viewer.timeline')}>
              <button
                type="button"
                className="wf-icon-btn"
                title={t('viewer.previousClip')}
                onClick={() => onStepClip(-1)}
              >
                <SkipPrevIcon size={15} />
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                onClick={() => onStepFrame(-1)}
                title={extras('上一帧', 'Previous frame')}
              >
                <ChevronRightIcon size={13} style={{ transform: 'rotate(180deg)' }} />
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                onClick={onTogglePlayPause}
                title={playback.playing ? 'Pause' : 'Play'}
              >
                {playback.playing ? <PauseIcon size={13} /> : <PlayIcon size={13} />}
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                onClick={() => onStepFrame(1)}
                title={extras('下一帧', 'Next frame')}
              >
                <ChevronRightIcon size={13} />
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                title={t('viewer.nextClip')}
                onClick={() => onStepClip(1)}
              >
                <SkipNextIcon size={15} />
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                onClick={onCycleSpeed}
                style={{
                  width: 34,
                  fontSize: 11,
                  fontWeight: 700,
                  fontFamily: 'Consolas, monospace',
                }}
                title="Speed"
              >
                {playback.timeScale}x
              </button>
              <input
                type="range"
                className="wf-range"
                aria-label={t('viewer.timeline')}
                style={{ flex: 1, minWidth: 30 }}
                min={0}
                max={timelineMax}
                step={0.01}
                ref={progressSliderRef}
                onChange={(event) => onSeekClip(Number(event.target.value))}
              />
              <span
                ref={progressTimeRef}
                style={{
                  fontSize: 11,
                  fontFamily: 'Consolas, monospace',
                  opacity: 0.78,
                  whiteSpace: 'nowrap',
                }}
              >
                {'0:00 / 0:00'}
              </span>
              <button
                type="button"
                className="wf-icon-btn"
                onClick={onToggleLoop}
                style={{ color: playback.loop ? '#2563EB' : undefined }}
                title="Loop"
              >
                <RepeatIcon size={13} />
              </button>
              <button
                type="button"
                className="wf-icon-btn"
                aria-pressed={muted}
                title={
                  muted
                    ? extras('开启动画声音', 'Unmute animation audio')
                    : extras('静音动画声音', 'Mute animation audio')
                }
                onClick={onToggleMuted}
              >
                <svg
                  viewBox="0 0 24 24"
                  width="16"
                  height="16"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  aria-hidden="true"
                >
                  <path d="M3 9h4l5-4v14l-5-4H3z" />
                  <path
                    d={
                      muted
                        ? 'm16 9 6 6m0-6-6 6'
                        : 'M16 8q4 4 0 8m3-11q6 7 0 14'
                    }
                  />
                </svg>
              </button>
            </div>
          ) : null}

          <div className={`${pillCls} wf-dock`}>
            {dockTabs.map(({ id, labelKey, fb, Icon }) => {
              const active =
                id === 'packages'
                  ? pickerOpen
                  : id === 'voice'
                    ? voiceOpen
                    : id === 'backdrop'
                      ? backdropOpen
                      : id === 'shading'
                        ? shading.toonEnabled
                        : panels.includes(id) && !(compact && pickerOpen);
              return (
                <button
                  key={id}
                  type="button"
                  className="wf-dock-btn"
                  aria-expanded={active}
                  onClick={() => onDockTabClick(id)}
                  style={{
                    backgroundColor: active ? 'rgba(37, 99, 235, 0.14)' : undefined,
                    color: active ? '#2563EB' : undefined,
                    fontWeight: active ? 600 : 500,
                  }}
                >
                  <Icon size={16} />
                  <span>{t(labelKey, fb)}</span>
                </button>
              );
            })}

            <button
              type="button"
              className="wf-dock-btn"
              aria-pressed={shading.rimEnabled}
              onClick={() => onPatchShading({ rimEnabled: !shading.rimEnabled })}
            >
              <BulbIcon size={16} />
              <span>{t('viewer.rim')}</span>
            </button>
            <button
              type="button"
              className="wf-dock-btn"
              aria-pressed={shadows}
              onClick={() => onChangeShadows(!shadows)}
            >
              <SunIcon size={16} />
              <span>{t('viewer.shadow')}</span>
            </button>
            {hasProps ? (
              <button
                type="button"
                className="wf-dock-btn"
                aria-pressed={showProps}
                onClick={() => onChangeShowProps(!showProps)}
              >
                <ViewerIcon size={16} />
                <span>{t('viewer.props')}</span>
              </button>
            ) : null}
            <button
              type="button"
              className="wf-dock-btn"
              aria-pressed={effects}
              onClick={() => onChangeEffects(!effects)}
            >
              <PaletteIcon size={16} />
              <span>{t('viewer.effects')}</span>
            </button>
            <div
              style={{
                width: 1,
                height: 28,
                backgroundColor: 'rgba(128,140,160,0.24)',
                margin: '0 4px',
              }}
            />

            <button
              type="button"
              className="wf-dock-btn"
              aria-pressed={cameraLocked}
              title={t(cameraLocked ? 'viewer.panLocked' : 'viewer.panFree')}
              onClick={onToggleCameraLock}
              style={{
                backgroundColor: cameraLocked ? 'rgba(37, 99, 235, 0.14)' : undefined,
                color: cameraLocked ? '#2563EB' : undefined,
              }}
            >
              {cameraLocked ? <LockIcon size={16} /> : <UnlockIcon size={16} />}
              <span>{t('viewer.dock.lockCamera', '锁定镜头')}</span>
            </button>
            <button type="button" className="wf-dock-btn" onClick={onResetView}>
              <RotateCcwIcon size={16} />
              <span>{t('viewer.dock.resetView', '重置视角')}</span>
            </button>
          </div>
        </div>
      ) : null}

      {showHud && hasModel ? (
        <div className="wf-faders" hidden={!showFaders}>
          <div className={pillCls} style={{ borderRadius: 11, padding: 4, display: 'flex', gap: 4 }}>
            <button
              type="button"
              className="wf-icon-btn"
              onClick={() => onPatchShading({ lockLight: !shading.lockLight })}
              title={t('viewer.shading.lockLight', '固定光源')}
              style={{ color: shading.lockLight ? '#2563EB' : undefined }}
            >
              <BulbIcon size={15} />
            </button>
            <button
              type="button"
              className="wf-icon-btn"
              aria-pressed={turntable}
              title={t('viewer.camera.turntable')}
              onClick={onToggleTurntable}
            >
              <RotateCcwIcon size={15} />
            </button>
            <button
              type="button"
              className="wf-icon-btn"
              aria-pressed={orthographic}
              title={t(orthographic ? 'viewer.toPerspective' : 'viewer.toOrtho')}
              onClick={onToggleOrthographic}
            >
              <GridIcon size={15} />
            </button>
          </div>

          <div style={{ display: 'flex', gap: 8 }}>
            <div
              className={pillCls}
              style={{
                borderRadius: 12,
                padding: '8px 6px',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 6,
              }}
            >
              <BulbIcon size={13} />
              <input
                type="range"
                className="wf-vslider"
                min={-180}
                max={180}
                step={1}
                value={stageYaw}
                onChange={(event) => onChangeStageYaw(Number(event.target.value))}
                aria-label="Light Yaw"
              />
              <span style={{ fontSize: 10, fontFamily: 'Consolas, monospace', opacity: 0.75 }}>
                {Math.round(stageYaw)}°
              </span>
            </div>

            <div
              className={pillCls}
              style={{
                borderRadius: 12,
                padding: '8px 6px',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 6,
              }}
            >
              <span style={{ fontSize: 9.5, fontWeight: 700, opacity: 0.72 }}>FOV</span>
              <input
                type="range"
                className="wf-vslider"
                min={10}
                max={80}
                step={1}
                value={fov}
                onChange={(event) => onChangeFov(Number(event.target.value))}
                aria-label="FOV"
              />
              <span style={{ fontSize: 10, fontFamily: 'Consolas, monospace', opacity: 0.75 }}>
                {Math.round(fov)}°
              </span>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
