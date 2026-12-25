/** Warfarin + Nahida context-sensitive floating inspector drawer for dock tabs. */
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CloseIcon } from '../../components/Icons';
import type { ClipInfo } from '../../viewer/animation';
import type { CameraPreset, EffSceneHandle, ScenePart } from '../../viewer/EffScene';
import type { EffShadingConfig } from '../../viewer/effToonMaterial';
import type { FeaturedClipGroup, PackageModel, TogglePreset, ViewerTab } from './types';
import { ViewerAnimationPanel } from './ViewerAnimationPanel';
import { ViewerExpressionPanel } from './ViewerExpressionPanel';
import { ViewerLodPanel } from './ViewerLodPanel';
import { ViewerModelPanel } from './ViewerModelPanel';
import {
  ViewerBackdropPanel,
  ViewerCameraPanel,
  ViewerLightingPanel,
  ViewerShadingPanel,
} from './ViewerStagePanels';

export {
  ViewerAnimationPanel,
  ViewerBackdropPanel,
  ViewerCameraPanel,
  ViewerExpressionPanel,
  ViewerLightingPanel,
  ViewerModelPanel,
  ViewerShadingPanel,
};

export interface ViewerPanelsProps {
  activeTab: ViewerTab;
  darkGlass: boolean;
  model: PackageModel | null;
  parts: ScenePart[];
  sceneHandle: React.RefObject<EffSceneHandle | null>;
  onReloadPackage?: () => void;
  variables: Record<string, number>;
  partVisibility: Record<string, boolean>;
  diskLodPending: number | null;
  onSelectDiskLod: (lodLevel: 0 | 1 | 2 | 3) => void;
  onSetVariable: (variable: string, value: number) => void;
  onSetVariables: (patch: Record<string, number>) => void;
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
  clips: ClipInfo[];
  featuredGroups: FeaturedClipGroup[];
  useCameraTracks: boolean;
  onCameraTracks: (enabled: boolean) => void;
  potential: boolean;
  onPotential: (enabled: boolean) => void;
  hasPotential: boolean;
  autoPlayDefaultClip: boolean;
  onToggleAutoPlayDefaultClip: (val: boolean) => void;
  matchedCharacter: string;
  loadingClips?: boolean;
  selectedClip: string;
  loadingClipFile: string;
  clipStatus: string;
  onSelectAndPlayClip: (clipFile: string) => void;
  onStopClip: () => void;
  faceEmotionNames: string[];
  selectedExpression: string | null;
  onSelectExpression: (name: string | null) => void;
  autoBlink: boolean;
  onToggleAutoBlink: (val: boolean) => void;
  followClipFace: boolean;
  onToggleFollowClipFace: (val: boolean) => void;
  morphNames: string[];
  morphValues: Record<string, number>;
  onChangeMorph: (name: string, val: number) => void;
  onResetMorphs: () => void;
  backdropId: string;
  customBg: string;
  showFloorRings: boolean;
  showGroundShadow: boolean;
  showGrid: boolean;
  onSelectBackdrop: (id: string) => void;
  onCustomBgChange: (color: string) => void;
  onToggleFloorRings: (val: boolean) => void;
  onToggleGroundShadow: (val: boolean) => void;
  onToggleGrid: (val: boolean) => void;
  shading: EffShadingConfig;
  onChangeShading: (patch: Partial<EffShadingConfig>) => void;
  onResetShading: () => void;
  onChangeMaxTexSize: (maxSize: number) => void;
  fov: number;
  onChangeFov: (fov: number) => void;
  turntable: boolean;
  turntableSpeed: number;
  onToggleTurntable: (val: boolean) => void;
  onChangeTurntableSpeed: (speed: number) => void;
  cameraFrozen: boolean;
  onCameraFreeze: (value: boolean) => void;
  cameraLocked: boolean;
  onToggleCameraLock: (val: boolean) => void;
  onCameraPreset: (preset: CameraPreset) => void;
  onFitView: () => void;
  onScreenshotHiRes: () => void;
  onClose: () => void;
}

const TAB_TITLE_KEYS: Record<ViewerTab, string> = {
  animation: 'viewer.dock.animation',
  model: 'viewer.dock.model',
  lod: 'viewer.dock.lod',
  backdrop: 'viewer.dock.backdrop',
  voice: 'viewer.voiceMenu',
  expression: 'viewer.dock.expression',
  shading: 'viewer.dock.shading',
  lighting: 'viewer.dock.lighting',
  camera: 'viewer.dock.camera',
};

export function ViewerPanels(props: ViewerPanelsProps) {
  const { activeTab, darkGlass, onClose } = props;
  const { t, i18n } = useTranslation();
  const dragRef = useRef<{ id: number; x: number; y: number } | null>(null);
  const [position, setPosition] = useState<{ left: number; top: number } | null>(null);

  const tabFallbacks: Record<ViewerTab, string> = {
    animation: '动画',
    model: '模型',
    lod: 'LOD 优化',
    backdrop: '背景',
    voice: i18n.language.startsWith('zh') ? '游戏语音' : 'Game voice',
    expression: '表情',
    shading: '着色',
    lighting: '环境光',
    camera: '摄影',
  };

  const panelTitle = t(TAB_TITLE_KEYS[activeTab], tabFallbacks[activeTab]);

  return (
    <aside
      data-panel={activeTab}
      aria-label={panelTitle}
      style={
        position
          ? {
            left: `clamp(0px, ${position.left}px, 100% - var(--wf-panel-width))`,
            top: `clamp(0px, ${position.top}px, 100% - var(--wf-panel-height, 0px))`,
            right: 'auto',
            transform: 'none',
          }
          : undefined
      }
      className={`${darkGlass ? 'wf-glass-dark' : 'wf-glass'} wf-panel wf-panel-${activeTab === 'animation' ? 'left' : 'right'}`}
    >
      <div
        className="wf-panel-title"
        onPointerDown={(event) => {
          if (event.button !== 0 || (event.target as Element).closest('button')) {
            return;
          }
          const panel = event.currentTarget.parentElement;
          if (!panel) {
            return;
          }
          const box = panel.getBoundingClientRect();
          dragRef.current = {
            id: event.pointerId,
            x: event.clientX - box.left,
            y: event.clientY - box.top,
          };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          const held = dragRef.current;
          if (!held || held.id !== event.pointerId) {
            return;
          }
          const panel = event.currentTarget.parentElement;
          if (!panel) {
            return;
          }
          const bounds = panel.offsetParent?.getBoundingClientRect();
          if (!bounds) {
            return;
          }
          setPosition({
            left: Math.max(
              0,
              Math.min(bounds.width - panel.offsetWidth, event.clientX - bounds.left - held.x),
            ),
            top: Math.max(
              0,
              Math.min(bounds.height - panel.offsetHeight, event.clientY - bounds.top - held.y),
            ),
          });
        }}
        onLostPointerCapture={() => {
          dragRef.current = null;
        }}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          paddingBottom: 6,
          touchAction: 'none',
          userSelect: 'none',
          cursor: 'grab',
          borderBottom: '1px solid rgba(128,140,160,0.18)',
          flexShrink: 0,
        }}
      >
        <span style={{ fontSize: 13, fontWeight: 700 }}>{panelTitle}</span>
        <button
          type="button"
          className="wf-icon-btn"
          onClick={onClose}
          aria-label={t('common.close')}
        >
          <CloseIcon size={14} />
        </button>
      </div>

      <div
        className={activeTab === 'animation' ? 'wf-animation-content' : undefined}
        style={{
          overflowY: 'auto',
          paddingRight: 3,
          display: 'flex',
          flexDirection: 'column',
          gap: 4,
        }}
      >
        {activeTab === 'shading' ? (
          <ViewerShadingPanel
            darkGlass={darkGlass}
            shading={props.shading}
            showGroundShadow={props.showGroundShadow}
            onToggleGroundShadow={props.onToggleGroundShadow}
            onChangeShading={props.onChangeShading}
            onResetShading={props.onResetShading}
            onChangeMaxTexSize={props.onChangeMaxTexSize}
          />
        ) : null}

        {activeTab === 'lighting' ? (
          <ViewerLightingPanel
            darkGlass={darkGlass}
            actor={props.model?.actor}
            shading={props.shading}
            onChangeShading={props.onChangeShading}
          />
        ) : null}

        {activeTab === 'model' ? (
          <ViewerModelPanel
            darkGlass={darkGlass}
            model={props.model}
            variables={props.variables}
            partVisibility={props.partVisibility}
            onSetVariable={props.onSetVariable}
            onSetVariables={props.onSetVariables}
            onPreviewVariable={props.onPreviewVariable}
            onResetVariables={props.onResetVariables}
            onSaveStateIni={props.onSaveStateIni}
            savingStateIni={props.savingStateIni}
            presets={props.presets}
            onSavePreset={props.onSavePreset}
            onApplyPreset={props.onApplyPreset}
            onDeletePreset={props.onDeletePreset}
            onTogglePart={props.onTogglePart}
            onShowAllParts={props.onShowAllParts}
            onOpenPicker={props.onOpenPicker}
            onPickFolder={props.onPickFolder}
          />
        ) : null}

        {activeTab === 'lod' ? (
          <ViewerLodPanel
            darkGlass={darkGlass}
            model={props.model}
            parts={props.parts}
            sceneHandle={props.sceneHandle}
            diskLodPending={props.diskLodPending}
            onSelectDiskLod={props.onSelectDiskLod}
            onReloadPackage={props.onReloadPackage}
          />
        ) : null}

        {activeTab === 'animation' ? (
          <ViewerAnimationPanel
            darkGlass={darkGlass}
            actor={props.model?.actor}
            clips={props.clips}
            featuredGroups={props.featuredGroups}
            useCameraTracks={props.useCameraTracks}
            onCameraTracks={props.onCameraTracks}
            potential={props.potential}
            onPotential={props.onPotential}
            hasPotential={props.hasPotential}
            autoPlayDefaultClip={props.autoPlayDefaultClip}
            onToggleAutoPlayDefaultClip={props.onToggleAutoPlayDefaultClip}
            matchedCharacter={props.matchedCharacter}
            loadingClips={props.loadingClips}
            selectedClip={props.selectedClip}
            loadingClipFile={props.loadingClipFile}
            clipStatus={props.clipStatus}
            onSelectAndPlayClip={props.onSelectAndPlayClip}
            onStopClip={props.onStopClip}
          />
        ) : null}

        {activeTab === 'expression' ? (
          <ViewerExpressionPanel
            darkGlass={darkGlass}
            faceEmotionNames={props.faceEmotionNames}
            selectedExpression={props.selectedExpression}
            onSelectExpression={props.onSelectExpression}
            autoBlink={props.autoBlink}
            onToggleAutoBlink={props.onToggleAutoBlink}
            followClipFace={props.followClipFace}
            onToggleFollowClipFace={props.onToggleFollowClipFace}
            morphNames={props.morphNames}
            morphValues={props.morphValues}
            onChangeMorph={props.onChangeMorph}
            onResetMorphs={props.onResetMorphs}
          />
        ) : null}

        {activeTab === 'backdrop' ? (
          <ViewerBackdropPanel
            darkGlass={darkGlass}
            backdropId={props.backdropId}
            customBg={props.customBg}
            showFloorRings={props.showFloorRings}
            showGroundShadow={props.showGroundShadow}
            showGrid={props.showGrid}
            onSelectBackdrop={props.onSelectBackdrop}
            onCustomBgChange={props.onCustomBgChange}
            onToggleFloorRings={props.onToggleFloorRings}
            onToggleGroundShadow={props.onToggleGroundShadow}
            onToggleGrid={props.onToggleGrid}
          />
        ) : null}

        {activeTab === 'camera' ? (
          <ViewerCameraPanel
            darkGlass={darkGlass}
            fov={props.fov}
            onChangeFov={props.onChangeFov}
            turntable={props.turntable}
            turntableSpeed={props.turntableSpeed}
            onToggleTurntable={props.onToggleTurntable}
            onChangeTurntableSpeed={props.onChangeTurntableSpeed}
            cameraFrozen={props.cameraFrozen}
            onCameraFreeze={props.onCameraFreeze}
            cameraLocked={props.cameraLocked}
            onToggleCameraLock={props.onToggleCameraLock}
            onCameraPreset={props.onCameraPreset}
            onFitView={props.onFitView}
            onScreenshotHiRes={props.onScreenshotHiRes}
            onStopClip={props.onStopClip}
          />
        ) : null}
      </div>
    </aside>
  );
}
