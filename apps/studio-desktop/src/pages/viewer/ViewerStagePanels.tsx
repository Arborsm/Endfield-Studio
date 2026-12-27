import { Button } from '@fluentui/react-components';
import { useTranslation } from 'react-i18next';
import { RotateCcwIcon } from '../../components/Icons';
import { resolveCharacterLighting } from '../../viewer/data/efmiLighting';
import type { CameraPreset } from '../../viewer/EffScene';
import { DEFAULT_SHADING_CONFIG, type EffShadingConfig } from '../../viewer/effToonMaterial';
import { BACKDROP_PRESETS } from './types';
import { SectionTitle, SliderRow, ToggleRow } from './ViewerPanelPrimitives';

export interface ViewerShadingPanelProps {
  shading: EffShadingConfig;
  showGroundShadow: boolean;
  onToggleGroundShadow: (enabled: boolean) => void;
  onChangeShading: (patch: Partial<EffShadingConfig>) => void;
  onResetShading: () => void;
  onChangeMaxTexSize: (maxSize: number) => void;
}

export function ViewerShadingPanel({
  shading,
  showGroundShadow,
  onToggleGroundShadow,
  onChangeShading,
  onResetShading,
  onChangeMaxTexSize,
}: ViewerShadingPanelProps) {
  const { t } = useTranslation();

  return (
    <>
      <SectionTitle>{t('viewer.shading.sectionShading', '着色')}</SectionTitle>
      <ToggleRow
        label={t('viewer.shading.toon', '卡通着色')}
        checked={shading.toonEnabled}
        onChange={(val) => onChangeShading({ toonEnabled: val })}
      />
      <ToggleRow
        label={t('viewer.shading.toneMapping', '色调映射 (Filmic)')}
        checked={shading.toneMapping}
        onChange={(val) => onChangeShading({ toneMapping: val })}
      />
      <ToggleRow
        label={t('viewer.shading.saturationLift', '饱和度提升')}
        checked={shading.saturationLift}
        onChange={(val) => onChangeShading({ saturationLift: val })}
      />
      <ToggleRow
        label={t('viewer.shading.outline', '描边')}
        checked={shading.outlineEnabled}
        onChange={(val) => onChangeShading({ outlineEnabled: val })}
      />
      <ToggleRow
        label={t('viewer.shading.ramp', '光照贴图 Ramp')}
        checked={shading.useRamp}
        onChange={(val) => onChangeShading({ useRamp: val })}
      />
      <ToggleRow
        label={t('viewer.shading.lightMap', 'PBR 光照遮罩')}
        checked={shading.useLightMap}
        onChange={(val) => onChangeShading({ useLightMap: val })}
      />
      <ToggleRow
        label={t('viewer.shading.normalMap', '表面细节法线')}
        checked={shading.useNormalMap}
        onChange={(val) => onChangeShading({ useNormalMap: val })}
      />
      <ToggleRow
        label={t('viewer.shading.hairHighlight', '头发高光')}
        checked={shading.useHairHighlight}
        onChange={(val) => onChangeShading({ useHairHighlight: val })}
      />
      <ToggleRow
        label={t('viewer.shading.eyeThroughHair', '眼睛透过头发')}
        checked={shading.eyeThroughHair}
        onChange={(val) => onChangeShading({ eyeThroughHair: val })}
      />
      <ToggleRow
        label={t('viewer.shading.sdf', '面部 SDF 阴影')}
        checked={shading.useSdf}
        onChange={(val) => onChangeShading({ useSdf: val })}
      />
      <ToggleRow
        label={t('viewer.shading.specular', '表面高光')}
        checked={shading.specularEnabled}
        onChange={(val) => onChangeShading({ specularEnabled: val })}
      />
      <ToggleRow
        label={t('viewer.shading.emission', '自发光')}
        checked={shading.useEmission}
        onChange={(val) => onChangeShading({ useEmission: val })}
      />
      <ToggleRow
        label={t('viewer.shading.wireframe', '网格线框')}
        checked={shading.wireframe}
        onChange={(val) => onChangeShading({ wireframe: val })}
      />

      <SectionTitle>{t('viewer.shading.sectionLighting', '光照')}</SectionTitle>
      <ToggleRow
        label={t('viewer.shading.rim', '轮廓光')}
        checked={shading.rimEnabled}
        onChange={(val) => onChangeShading({ rimEnabled: val })}
      />
      <ToggleRow
        label={t('viewer.shading.lockLight', '固定光源')}
        checked={shading.lockLight}
        onChange={(val) => onChangeShading({ lockLight: val })}
      />
      <ToggleRow
        label={t('viewer.shading.groundShadow', '地面阴影')}
        checked={showGroundShadow}
        onChange={onToggleGroundShadow}
      />

      <SectionTitle>{t('viewer.shading.texResolution', '贴图清晰度')}</SectionTitle>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 5 }}>
        {[
          { val: 0, label: '原画质' },
          { val: 4096, label: '最高 4K' },
          { val: 2048, label: '省显存（2K）' },
        ].map((opt) => (
          <Button
            key={opt.val}
            size="small"
            aria-pressed={shading.maxTextureSize === opt.val}
            appearance={shading.maxTextureSize === opt.val ? 'primary' : 'secondary'}
            onClick={() => onChangeMaxTexSize(opt.val)}
          >
            {opt.label}
          </Button>
        ))}
      </div>

      <SectionTitle>{t('viewer.shading.sectionFine', '参数微调')}</SectionTitle>
      <SliderRow
        label={t('viewer.shading.exposure', '曝光度')}
        value={shading.exposure}
        min={0.5}
        max={1.8}
        step={0.02}
        onChange={(val) => onChangeShading({ exposure: val })}
      />
      <SliderRow
        label={t('viewer.shading.brightness', '主光亮度')}
        value={shading.brightness}
        min={0.5}
        max={3.5}
        step={0.05}
        onChange={(val) => onChangeShading({ brightness: val })}
      />
      <SliderRow
        label={t('viewer.shading.shadowBrightness', '阴影亮度')}
        value={shading.shadowBrightness}
        min={0.1}
        max={1.2}
        step={0.05}
        onChange={(val) => onChangeShading({ shadowBrightness: val })}
      />
      <SliderRow
        label={t('viewer.shading.softness', '阴影柔和度')}
        value={shading.softness}
        min={0}
        max={0.3}
        step={0.005}
        onChange={(val) => onChangeShading({ softness: val })}
      />
      <SliderRow
        label={t('viewer.shading.lightArea', '光照覆盖范围')}
        value={shading.lightArea}
        min={-0.3}
        max={0.9}
        step={0.01}
        onChange={(val) => onChangeShading({ lightArea: val })}
      />
      <SliderRow
        label={t('viewer.shading.outlineWidth', '描边宽度')}
        value={shading.outlineWidth}
        min={0}
        max={1.0}
        step={0.02}
        onChange={(val) => onChangeShading({ outlineWidth: val })}
      />
      <SliderRow
        label={t('viewer.shading.outlineBrightness', '描边亮度')}
        value={shading.outlineBrightness}
        min={0.05}
        max={1.0}
        step={0.02}
        onChange={(val) => onChangeShading({ outlineBrightness: val })}
      />
      <SliderRow
        label={t('viewer.shading.specularStrength', '高光强度')}
        value={shading.specularStrength}
        min={0}
        max={2.5}
        step={0.05}
        onChange={(val) => onChangeShading({ specularStrength: val })}
      />
      <SliderRow
        label={t('viewer.shading.rimStrength', '轮廓光强度')}
        value={shading.rimStrength}
        min={0}
        max={2.5}
        step={0.05}
        onChange={(val) => onChangeShading({ rimStrength: val })}
      />
      <SliderRow
        label={t('viewer.shading.emissionStrength', '自发光强度')}
        value={shading.emissionStrength}
        min={0}
        max={3.0}
        step={0.1}
        onChange={(val) => onChangeShading({ emissionStrength: val })}
      />

      <Button
        size="small"
        icon={<RotateCcwIcon size={13} />}
        style={{ marginTop: 6 }}
        onClick={onResetShading}
      >
        {t('viewer.resetDefaults', '恢复默认')}
      </Button>
    </>
  );
}

export interface ViewerLightingPanelProps {
  actor?: string;
  shading: EffShadingConfig;
  onChangeShading: (patch: Partial<EffShadingConfig>) => void;
}

export function ViewerLightingPanel({
  actor,
  shading,
  onChangeShading,
}: ViewerLightingPanelProps) {
  const { t } = useTranslation();
  const normalizedYaw =
    Math.abs(shading.lightYaw) <= 180
      ? shading.lightYaw
      : ((shading.lightYaw + 540) % 360) - 180;

  return (
    <>
      <SectionTitle>{t('viewer.lighting.direction', '方向与强度')}</SectionTitle>
      <ToggleRow
        label={t('viewer.shading.lockLight', '固定光源')}
        checked={shading.lockLight}
        onChange={(val) => onChangeShading({ lockLight: val })}
      />
      <SliderRow
        label={t('viewer.lighting.yaw', '水平角度 (Yaw)')}
        value={normalizedYaw}
        min={-180}
        max={180}
        step={1}
        suffix="°"
        onChange={(val) => onChangeShading({ lightYaw: val })}
      />
      <SliderRow
        label={t('viewer.lighting.pitch', '俯仰角度 (Pitch)')}
        value={shading.lightPitch}
        min={-30}
        max={85}
        step={1}
        suffix="°"
        onChange={(val) => onChangeShading({ lightPitch: val })}
      />
      <SliderRow
        label={t('viewer.lighting.strength', '光照强度')}
        value={shading.strength}
        min={0.3}
        max={2.0}
        step={0.05}
        onChange={(val) => onChangeShading({ strength: val })}
      />
      <SliderRow
        label={t('viewer.lighting.ambient', '环境光')}
        value={shading.ambient}
        min={0.1}
        max={1.2}
        step={0.02}
        onChange={(val) => onChangeShading({ ambient: val })}
      />

      <SectionTitle>{t('viewer.lighting.presets', '预设光效')}</SectionTitle>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
        <Button
          size="small"
          onClick={() => {
            const charLight = resolveCharacterLighting(actor);
            onChangeShading({
              lightYaw: charLight.yaw,
              lightPitch: charLight.pitch,
              strength: charLight.strength,
              ambient: charLight.ambient,
              brightness: DEFAULT_SHADING_CONFIG.brightness,
            });
          }}
        >
          {t('viewer.lighting.presetChar', '角色官方光效')}
        </Button>
        <Button
          size="small"
          onClick={() =>
            onChangeShading({
              lightYaw: 28,
              lightPitch: 42,
              strength: 1.25,
              ambient: 0.62,
              brightness: 2.2,
            })
          }
        >
          {t('viewer.lighting.presetStudio', '高亮棚拍')}
        </Button>
        <Button
          size="small"
          onClick={() =>
            onChangeShading({
              lightYaw: -75,
              lightPitch: 18,
              strength: 1.15,
              ambient: 0.36,
              brightness: 1.9,
            })
          }
        >
          {t('viewer.lighting.presetSide', '侧逆轮廓')}
        </Button>
        <Button
          size="small"
          onClick={() =>
            onChangeShading({
              lightYaw: 0,
              lightPitch: 20,
              strength: 1.0,
              ambient: 0.72,
              brightness: 1.75,
            })
          }
        >
          {t('viewer.lighting.presetFront', '正面柔光')}
        </Button>
      </div>
    </>
  );
}

export interface ViewerBackdropPanelProps {
  backdropId: string;
  customBg: string;
  showFloorRings: boolean;
  showGroundShadow: boolean;
  showGrid: boolean;
  onSelectBackdrop: (id: string) => void;
  onCustomBgChange: (color: string) => void;
  onToggleFloorRings: (enabled: boolean) => void;
  onToggleGroundShadow: (enabled: boolean) => void;
  onToggleGrid: (enabled: boolean) => void;
}

export function ViewerBackdropPanel({
  backdropId,
  customBg,
  showFloorRings,
  showGroundShadow,
  showGrid,
  onSelectBackdrop,
  onCustomBgChange,
  onToggleFloorRings,
  onToggleGroundShadow,
  onToggleGrid,
}: ViewerBackdropPanelProps) {
  const { t } = useTranslation();

  return (
    <>
      <SectionTitle>{t('viewer.backdrop.presets', '摄影棚背景')}</SectionTitle>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
        {BACKDROP_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            className="wf-backdrop-opt"
            aria-pressed={backdropId === preset.id}
            onClick={() => onSelectBackdrop(preset.id)}
          >
            <span
              style={{
                width: 16,
                height: 16,
                borderRadius: 4,
                background: preset.css,
                border: '1px solid var(--studio-border-strong)',
                flexShrink: 0,
              }}
            />
            <span>{t(preset.labelKey, preset.fallback)}</span>
          </button>
        ))}
      </div>

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginTop: 6,
        }}
      >
        <span style={{ fontSize: 12 }}>{t('viewer.backdrop.custom', '自定义纯色')}</span>
        <input
          type="color"
          value={customBg}
          onChange={(event) => onCustomBgChange(event.target.value)}
          style={{
            width: 32,
            height: 24,
            border: 'none',
            background: 'transparent',
            cursor: 'pointer',
          }}
        />
      </div>

      <SectionTitle>{t('viewer.backdrop.stage', '地面与参考')}</SectionTitle>
      <ToggleRow
        label={t('viewer.backdrop.floorRings', '摄影棚地面圆环')}
        checked={showFloorRings}
        onChange={onToggleFloorRings}
      />
      <ToggleRow
        label={t('viewer.shading.groundShadow', '地面阴影')}
        checked={showGroundShadow}
        onChange={onToggleGroundShadow}
      />
      <ToggleRow
        label={t('viewer.backdrop.grid', '空间网格')}
        checked={showGrid}
        onChange={onToggleGrid}
      />
    </>
  );
}

export interface ViewerCameraPanelProps {
  fov: number;
  onChangeFov: (fov: number) => void;
  turntable: boolean;
  turntableSpeed: number;
  onToggleTurntable: (enabled: boolean) => void;
  onChangeTurntableSpeed: (speed: number) => void;
  cameraFrozen: boolean;
  onCameraFreeze: (frozen: boolean) => void;
  cameraLocked: boolean;
  onToggleCameraLock: (locked: boolean) => void;
  onCameraPreset: (preset: CameraPreset) => void;
  onFitView: () => void;
  onScreenshotHiRes: () => void;
  onStopClip: () => void;
}

const CAMERA_PRESETS: Array<[CameraPreset, string, string]> = [
  ['full', 'viewer.camera.full', '全身'],
  ['upper', 'viewer.camera.upper', '半身'],
  ['face', 'viewer.camera.face', '特写'],
  ['back', 'viewer.camera.back', '背面'],
  ['left', 'viewer.camera.left', '左侧'],
  ['right', 'viewer.camera.right', '右侧'],
];

export function ViewerCameraPanel({
  fov,
  onChangeFov,
  turntable,
  turntableSpeed,
  onToggleTurntable,
  onChangeTurntableSpeed,
  cameraFrozen,
  onCameraFreeze,
  cameraLocked,
  onToggleCameraLock,
  onCameraPreset,
  onFitView,
  onScreenshotHiRes,
  onStopClip,
}: ViewerCameraPanelProps) {
  const { t } = useTranslation();

  return (
    <>
      <Button size="small" onClick={onStopClip}>
        {t('viewer.resetPose')}
      </Button>
      <SectionTitle>{t('viewer.camera.presets', '视角预设')}</SectionTitle>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6 }}>
        {CAMERA_PRESETS.map(([preset, key, fb]) => (
          <Button key={preset} size="small" onClick={() => onCameraPreset(preset)}>
            {t(key, fb)}
          </Button>
        ))}
      </div>

      <SectionTitle>{t('viewer.camera.lens', '镜头与控制')}</SectionTitle>
      <SliderRow label="FOV" value={fov} min={10} max={80} step={1} suffix="°" onChange={onChangeFov} />
      <ToggleRow
        label={t('viewer.camera.turntable', '自动旋转展示')}
        checked={turntable}
        onChange={onToggleTurntable}
      />
      {turntable ? (
        <SliderRow
          label={t('viewer.camera.turntableSpeed', '旋转速度')}
          value={turntableSpeed}
          min={0.1}
          max={2.0}
          step={0.1}
          onChange={onChangeTurntableSpeed}
        />
      ) : null}
      <ToggleRow
        label={t('viewer.freezeView')}
        checked={cameraFrozen}
        onChange={onCameraFreeze}
      />
      <ToggleRow
        label={t('viewer.dock.lockCamera', '锁定镜头')}
        checked={cameraLocked}
        onChange={onToggleCameraLock}
      />
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginTop: 4 }}>
        <Button size="small" icon={<RotateCcwIcon size={13} />} onClick={onFitView}>
          {t('viewer.dock.resetView', '重置视角')}
        </Button>
        <Button size="small" onClick={onScreenshotHiRes}>
          {t('viewer.screenshot2x', '2x 超清截图')}
        </Button>
      </div>
    </>
  );
}
