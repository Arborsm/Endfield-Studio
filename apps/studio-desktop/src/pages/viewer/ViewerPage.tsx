/** Fullscreen EFF stage with motion, inspector and package controls. */
import { FluentProvider } from '@fluentui/react-components';
import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as THREE from 'three';
import { useLanguageToggle } from '../../i18n/useLanguageToggle';
import { useAppStore } from '../../stores/appStore';
import { studioDarkTheme, studioLightTheme } from '../../theme';
import { EffScene, type EffSceneHandle, type PerfStats } from '../../viewer/EffScene';
import type { ViewerTab } from './types';
import { useCoverBatch } from './useCoverBatch';
import { useViewerCapture } from './useViewerCapture';
import { useViewerCatalog } from './useViewerCatalog';
import { useViewerDebugBridge } from './useViewerDebugBridge';
import { useViewerPackage } from './useViewerPackage';
import { useViewerPlayback } from './useViewerPlayback';
import { useViewerPreference } from './useViewerPreference';
import { useViewerStageSettings } from './useViewerStageSettings';
import './viewer.css';
import { ViewerConsoleDock } from './ViewerConsoleDock';
import { ViewerEntryModal } from './ViewerEntryModal';
import { ViewerHeaderBar } from './ViewerHeaderBar';
import { ViewerPanels } from './ViewerPanels';

export function ViewerPage() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const { isEn, toggleLanguage } = useLanguageToggle();
  const viewerFullscreen = useAppStore((s) => s.viewerFullscreen);
  const setViewerFullscreen = useAppStore((s) => s.setViewerFullscreen);

  const sceneHandle = useRef<EffSceneHandle | null>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const statsReport = useRef<((value: PerfStats) => void) | null>(null);
  const latestStatsRef = useRef<PerfStats | null>(null);
  const handleStats = useCallback((value: PerfStats) => {
    latestStatsRef.current = value;
    statsReport.current?.(value);
  }, []);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [backdropOpen, setBackdropOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [rightTab, setRightTab] = useState<ViewerTab | null>(null);
  const [motionOpen, setMotionOpen] = useViewerPreference<boolean>('motionOpen', true);
  const [frontPanel, setFrontPanel] = useState<'left' | 'right'>('left');
  const [compact, setCompact] = useState(false);
  const pendingInitialTabRef = useRef<ViewerTab | null>(null);
  const lastAppliedPkgKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!settingsOpen) {
      return;
    }
    const dismiss = (event: PointerEvent) => {
      if (
        event.target instanceof Element &&
        !event.target.closest('.wf-settings,[data-settings-button]')
      ) {
        setSettingsOpen(false);
      }
    };
    document.addEventListener('pointerdown', dismiss);
    return () => document.removeEventListener('pointerdown', dismiss);
  }, [settingsOpen]);

  useEffect(() => {
    const el = viewportRef.current;
    if (!el) {
      return;
    }
    const observer = new ResizeObserver(() => {
      setCompact(el.clientWidth < 900);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const [activeActor, setActiveActor] = useState<string | undefined>(undefined);
  const stage = useViewerStageSettings(sceneHandle, activeActor);

  const [scenePartsSnapshot, setScenePartsSnapshot] = useState<
    Parameters<typeof useViewerPlayback>[0]['parts']
  >([]);
  const playback = useViewerPlayback({
    sceneHandle,
    shadingRef: stage.shadingRef,
    effects: stage.effects,
    particles: stage.particles,
    parts: scenePartsSnapshot,
  });

  const pathInputBridgeRef = useRef<(packageDir: string) => void>(() => undefined);
  const closePicker = useCallback(() => setPickerOpen(false), []);
  const openPicker = useCallback(() => setPickerOpen(true), []);
  const handlePackageDirResolved = useCallback((packageDir: string) => {
    pathInputBridgeRef.current(packageDir);
  }, []);

  const pkg = useViewerPackage({
    sceneHandle,
    effects: stage.effects,
    potential: playback.potential,
    showProps: stage.showProps,
    applyActorLighting: stage.applyActorLighting,
    resetPlaybackForNewPackage: playback.resetForNewPackage,
    loadActorMotionAndFace: playback.loadActorMotionAndFace,
    cancelClipRequests: playback.cancelClipRequests,
    onPackageDirResolved: handlePackageDirResolved,
    onClosePicker: closePicker,
    onOpenPicker: openPicker,
  });

  useEffect(() => {
    setActiveActor(pkg.model?.actor);
  }, [pkg.model?.actor]);

  useEffect(() => {
    setScenePartsSnapshot(pkg.parts);
  }, [pkg.parts]);

  const handleOpenInitialTab = useCallback((tab: string) => {
    if (tab === 'lod' || tab === 'model' || tab === 'expression' || tab === 'shading' || tab === 'lighting' || tab === 'camera') {
      pendingInitialTabRef.current = tab;
      setFrontPanel('right');
      setRightTab(tab);
    }
  }, []);

  useEffect(() => {
    if (!pkg.model) {
      lastAppliedPkgKeyRef.current = null;
      return;
    }
    const pkgKey = `${pkg.model.packageDir}|${pkg.model.ecosystem ?? ''}`;
    if (lastAppliedPkgKeyRef.current === pkgKey) {
      return;
    }
    lastAppliedPkgKeyRef.current = pkgKey;
    const requested = pendingInitialTabRef.current;
    pendingInitialTabRef.current = null;
    if (requested) {
      setFrontPanel('right');
      setRightTab(requested);
      return;
    }
    const isMod = Boolean(pkg.model.ecosystem && pkg.model.ecosystem !== 'official');
    if (isMod || pkg.model.studioPanel) {
      setFrontPanel('right');
      setRightTab('model');
    } else {
      setRightTab(null);
    }
  }, [pkg.model]);

  const catalog = useViewerCatalog({
    loadPackage: pkg.loadPackage,
    onError: pkg.setError,
    onOpenInitialTab: handleOpenInitialTab,
  });
  pathInputBridgeRef.current = catalog.setPathInput;

  const capture = useViewerCapture({
    sceneHandle,
    model: pkg.model,
    backdropCss: stage.activeBackdrop.css,
    loadPackage: pkg.loadPackage,
    refreshPackages: catalog.refreshPackages,
    onError: pkg.setError,
  });

  const coverBatch = useCoverBatch({
    sceneHandle,
    loadPackage: pkg.loadPackage,
    loadProgress: pkg.loadProgress,
    backdropCss: stage.activeBackdrop.css,
    cameraFrozen: stage.cameraFrozen,
    freezeView: stage.freezeView,
  });

  const leftVisible = motionOpen && (!compact || !rightTab || frontPanel === 'left');
  const rightVisible = Boolean(rightTab && (!compact || !motionOpen || frontPanel === 'right'));
  const panels: ViewerTab[] = [
    ...(leftVisible ? (['animation'] as const) : []),
    ...(rightVisible && rightTab ? [rightTab] : []),
  ];

  const togglePanel = useCallback(
    (tab: ViewerTab) => {
      if (tab === 'voice') {
        setVoiceOpen((prev) => !prev);
        setBackdropOpen(false);
        setPickerOpen(false);
        return;
      }
      setVoiceOpen(false);
      if (tab === 'backdrop') {
        setBackdropOpen((prev) => !prev);
        setPickerOpen(false);
        return;
      }
      setBackdropOpen(false);
      if (compact) {
        setPickerOpen(false);
      }
      if (tab === 'animation') {
        setFrontPanel('left');
        setMotionOpen(!leftVisible);
      } else {
        setFrontPanel('right');
        setRightTab(rightVisible && rightTab === tab ? null : tab);
      }
    },
    [compact, leftVisible, rightTab, rightVisible, setMotionOpen],
  );

  useEffect(() => {
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) {
        return;
      }
      if (settingsOpen) {
        setSettingsOpen(false);
      } else if (voiceOpen) {
        setVoiceOpen(false);
      } else if (backdropOpen) {
        setBackdropOpen(false);
      } else if (pickerOpen) {
        setPickerOpen(false);
      } else if (!stage.showHud) {
        stage.setShowHud(true);
      } else if (viewerFullscreen) {
        setViewerFullscreen(false);
      }
    };
    window.addEventListener('keydown', onEscape);
    return () => window.removeEventListener('keydown', onEscape);
  }, [
    backdropOpen,
    pickerOpen,
    setViewerFullscreen,
    settingsOpen,
    stage,
    viewerFullscreen,
    voiceOpen,
  ]);

  const setHudVisibleFromBridge = useCallback(
    (visible: boolean) => {
      stage.setShowHud(visible);
      if (!visible) {
        setRightTab(null);
        setMotionOpen(false);
        setPickerOpen(false);
        setBackdropOpen(false);
        setVoiceOpen(false);
        setSettingsOpen(false);
      }
    },
    [setMotionOpen, stage],
  );

  useViewerDebugBridge({
    sceneHandle,
    latestStatsRef,
    loadPackage: pkg.loadPackage,
    loadDiskLod: pkg.loadDiskLod,
    loading: pkg.loading,
    loadProgress: pkg.loadProgress,
    error: pkg.error,
    model: pkg.model,
    matchedCharacter: playback.matchedCharacter,
    parts: pkg.parts,
    partVisibility: pkg.partVisibility,
    variables: pkg.variables,
    clips: playback.clips,
    featuredClips: playback.featuredClips,
    loadingClips: playback.loadingClips,
    selectedClip: playback.selectedClip,
    loadingClipFile: playback.loadingClipFile,
    clipStatus: playback.clipStatus,
    playback: playback.playback,
    backdropCss: stage.activeBackdrop.css,
    setHudVisible: setHudVisibleFromBridge,
    changeTurntable: stage.changeTurntable,
    freezeView: stage.freezeView,
    setSelectedClip: playback.setSelectedClip,
    playClipFileRef: playback.playClipFileRef,
    setVariableValue: pkg.setVariableValue,
    resetAndSetVariable: pkg.resetAndSetVariable,
    resetVariables: pkg.resetVariables,
  });

  const fallbackMaterials = useMemo(() => {
    const base = new THREE.MeshStandardMaterial({
      color: 0xbfc6d4,
      roughness: 0.75,
      metalness: 0.05,
      side: THREE.DoubleSide,
    });
    return [base];
  }, []);

  const resetAllSettings = useCallback(() => {
    stage.resetStageSettings();
    playback.resetPlaybackPreferences();
    setMotionOpen(true);
  }, [playback, setMotionOpen, stage]);

  const handleCustomBgChange = useCallback(
    (color: string) => {
      stage.setCustomBg(color);
      stage.selectBackdrop('custom');
    },
    [stage],
  );

  const handleDockTabClick = useCallback(
    (id: ViewerTab | 'packages') => {
      if (id === 'packages') {
        setBackdropOpen(false);
        setVoiceOpen(false);
        setPickerOpen((prev) => !prev);
      } else if (id === 'shading') {
        stage.patchShading({ toonEnabled: !stage.shading.toonEnabled });
      } else {
        togglePanel(id);
      }
    },
    [stage, togglePanel],
  );

  const handleResetView = useCallback(() => {
    stage.setFov(20);
    sceneHandle.current?.setFov(20);
    sceneHandle.current?.fitView();
  }, [stage]);

  return (
    <div
      ref={viewportRef}
      className="wf-viewport"
      data-hud={stage.showHud}
      data-axes={stage.showAxes}
      data-timeline={stage.showPlayback && playback.clips.length > 0}
      style={{
        position: 'relative',
        width: '100%',
        height: '100%',
        overflow: 'hidden',
        background: stage.activeBackdrop.css,
      }}
    >
      <EffScene
        parts={pkg.parts}
        materials={fallbackMaterials}
        onReady={(handle) => {
          sceneHandle.current = handle;
        }}
        onStats={stage.showPerf ? handleStats : undefined}
        onPlayback={playback.handlePlayback}
        onProgressFrame={playback.handleProgressFrame}
      />

      <FluentProvider
        theme={stage.activeBackdrop.studioLight ? studioLightTheme : studioDarkTheme}
        style={{
          position: 'absolute',
          inset: 0,
          pointerEvents: 'none',
          background: 'transparent',
        }}
      >
        <ViewerHeaderBar
          showHud={stage.showHud}
          onToggleHud={() => stage.setShowHud((prev) => !prev)}
          darkGlass={stage.darkGlass}
          pillCls={stage.pillCls}
          studioLight={stage.activeBackdrop.studioLight}
          isEn={isEn}
          onToggleLanguage={() => void toggleLanguage().then(catalog.refreshPackages)}
          onNavigateHome={() => void navigate({ to: '/' })}
          onPickFolder={() => void catalog.pickFolder()}
          model={pkg.model}
          pickerOpen={pickerOpen}
          onTogglePicker={() => {
            setPickerOpen((prev) => !prev);
            setVoiceOpen(false);
            setBackdropOpen(false);
          }}
          rightVisible={rightVisible}
          rightTab={rightTab}
          onSelectInspectorTab={(tab) => {
            setPickerOpen(false);
            togglePanel(tab);
          }}
          onOpenInspectorFromSettings={(tab) => {
            setFrontPanel('right');
            setRightTab(tab);
            setSettingsOpen(false);
          }}
          showPerf={stage.showPerf}
          onTogglePerf={stage.setShowPerf}
          firstRenderMs={pkg.firstRenderMs}
          statsReport={statsReport}
          shading={stage.shading}
          onPatchShading={stage.patchShading}
          onShoot={capture.shoot}
          isModPackage={capture.isModPackage}
          savingCover={capture.savingCover}
          coverToast={capture.coverToast}
          onSaveAsCover={() => void capture.saveAsCover()}
          compareSource={capture.compareSource}
          onToggleCompareOriginal={capture.toggleCompareOriginal}
          viewerFullscreen={viewerFullscreen}
          onToggleFullscreen={() => setViewerFullscreen(!viewerFullscreen)}
          backdropId={stage.backdropId}
          customBg={stage.customBg}
          onSelectBackdrop={stage.selectBackdrop}
          onCustomBgChange={handleCustomBgChange}
          settingsOpen={settingsOpen}
          onToggleSettings={() => setSettingsOpen((prev) => !prev)}
          effects={stage.effects}
          onChangeEffects={stage.setEffects}
          particles={stage.particles}
          onChangeParticles={stage.setParticles}
          shadows={stage.shadows}
          onChangeShadows={stage.setShadows}
          showGroundShadow={stage.showGroundShadow}
          onChangeGroundShadow={stage.setShowGroundShadow}
          stageYaw={stage.stageYaw}
          onChangeStageYaw={stage.setStageYaw}
          useCameraTracks={stage.useCameraTracks}
          onChangeUseCameraTracks={stage.setUseCameraTracks}
          showCenter={stage.showCenter}
          onChangeShowCenter={stage.setShowCenter}
          showAxes={stage.showAxes}
          onChangeShowAxes={stage.setShowAxes}
          showFaders={stage.showFaders}
          onChangeShowFaders={stage.setShowFaders}
          orthographic={stage.orthographic}
          onChangeOrthographic={stage.setOrthographic}
          fov={stage.fov}
          onChangeFov={stage.setFov}
          showGrid={stage.showGrid}
          onChangeShowGrid={stage.setShowGrid}
          showPlayback={stage.showPlayback}
          onChangeShowPlayback={stage.setShowPlayback}
          autoPlayDefaultClip={playback.autoPlayDefaultClip}
          onChangeAutoPlayDefaultClip={playback.setAutoPlayDefaultClip}
          autoBlink={playback.autoBlink}
          onChangeAutoBlink={playback.setAutoBlink}
          muted={stage.muted}
          onChangeMuted={stage.setMuted}
          volume={stage.volume}
          onChangeVolume={stage.setVolume}
          voiceLanguage={stage.voiceLanguage}
          onChangeVoiceLanguage={stage.setVoiceLanguage}
          resolution={stage.resolution}
          onChangeResolution={stage.setResolution}
          showProps={stage.showProps}
          onChangeShowProps={stage.setShowProps}
          showSkeleton={stage.showSkeleton}
          onChangeShowSkeleton={stage.setShowSkeleton}
          onResetSettings={resetAllSettings}
        />

        {stage.showHud &&
          pkg.model &&
          !pkg.loading &&
          !(compact && pickerOpen) &&
          panels.map((activeTab) => (
            <ViewerPanels
              key={activeTab}
              useCameraTracks={stage.useCameraTracks}
              onCameraTracks={stage.setUseCameraTracks}
              potential={playback.potential}
              onPotential={playback.setPotential}
              hasPotential={playback.hasPotential}
              activeTab={activeTab}
              darkGlass={stage.darkGlass}
              model={pkg.model}
              parts={pkg.parts}
              sceneHandle={sceneHandle}
              onReloadPackage={() => {
                if (pkg.model?.packageDir) {
                  void pkg.loadPackage({ path: pkg.model.packageDir });
                }
              }}
              variables={pkg.variables}
              partVisibility={pkg.partVisibility}
              diskLodPending={pkg.diskLodPending}
              onSelectDiskLod={(lodLevel) => void pkg.loadDiskLod(lodLevel)}
              onSetVariable={pkg.setVariableValue}
              onSetVariables={pkg.setVariableValues}
              onPreviewVariable={pkg.previewVariable}
              onResetVariables={pkg.resetVariables}
              onSaveStateIni={() => void pkg.saveStateIni()}
              savingStateIni={pkg.savingStateIni}
              presets={pkg.presets}
              onSavePreset={pkg.savePreset}
              onApplyPreset={pkg.applyPreset}
              onDeletePreset={pkg.deletePreset}
              onTogglePart={pkg.togglePart}
              onShowAllParts={pkg.showAllParts}
              onOpenPicker={() => setPickerOpen(true)}
              onPickFolder={() => void catalog.pickFolder()}
              clips={playback.clips}
              featuredGroups={playback.featuredWithCache}
              autoPlayDefaultClip={playback.autoPlayDefaultClip}
              onToggleAutoPlayDefaultClip={playback.setAutoPlayDefaultClip}
              matchedCharacter={playback.matchedCharacter}
              loadingClips={playback.loadingClips}
              selectedClip={playback.selectedClip}
              loadingClipFile={playback.loadingClipFile}
              clipStatus={playback.clipStatus}
              onSelectAndPlayClip={(file) => void playback.playClipFile(file)}
              onStopClip={playback.stopClip}
              faceEmotionNames={playback.faceEmotionNames}
              selectedExpression={playback.selectedExpression}
              onSelectExpression={playback.setSelectedExpression}
              autoBlink={playback.autoBlink}
              onToggleAutoBlink={playback.setAutoBlink}
              followClipFace={playback.followClipFace}
              onToggleFollowClipFace={playback.setFollowClipFace}
              morphNames={pkg.morphNames}
              morphValues={pkg.morphValues}
              onChangeMorph={pkg.changeMorph}
              onResetMorphs={pkg.resetMorphs}
              backdropId={stage.backdropId}
              customBg={stage.customBg}
              showFloorRings={stage.showFloorRings}
              showGroundShadow={stage.showGroundShadow}
              showGrid={stage.showGrid}
              onSelectBackdrop={stage.selectBackdrop}
              onCustomBgChange={handleCustomBgChange}
              onToggleFloorRings={stage.setShowFloorRings}
              onToggleGroundShadow={stage.setShowGroundShadow}
              onToggleGrid={stage.setShowGrid}
              shading={stage.shading}
              onChangeShading={stage.patchShading}
              onResetShading={stage.resetShading}
              onChangeMaxTexSize={(maxSize) => {
                stage.patchShading({ maxTextureSize: maxSize });
                if (pkg.model) {
                  void pkg.loadPackage({ path: pkg.model.packageDir }, maxSize);
                }
              }}
              fov={stage.fov}
              onChangeFov={stage.setFov}
              turntable={stage.turntable}
              turntableSpeed={stage.turntableSpeed}
              onToggleTurntable={stage.changeTurntable}
              cameraFrozen={stage.cameraFrozen}
              onCameraFreeze={stage.freezeView}
              onChangeTurntableSpeed={stage.setTurntableSpeed}
              cameraLocked={stage.cameraLocked}
              onToggleCameraLock={stage.setCameraLocked}
              onCameraPreset={(preset) => sceneHandle.current?.setCameraPreset(preset)}
              onFitView={() => sceneHandle.current?.fitView()}
              onScreenshotHiRes={() => capture.shoot(2)}
              onClose={() => {
                if (activeTab === 'animation') {
                  setMotionOpen(false);
                } else {
                  setRightTab(null);
                }
              }}
            />
          ))}

        <ViewerConsoleDock
          showHud={stage.showHud}
          hasModel={Boolean(pkg.model)}
          loading={pkg.loading}
          pillCls={stage.pillCls}
          isEn={isEn}
          compact={compact}
          pickerOpen={pickerOpen}
          voiceOpen={voiceOpen}
          backdropOpen={backdropOpen}
          panels={panels}
          voiceLanguage={stage.voiceLanguage}
          onChangeVoiceLanguage={stage.setVoiceLanguage}
          backdropId={stage.backdropId}
          customBg={stage.customBg}
          onSelectBackdrop={stage.selectBackdrop}
          onCustomBgChange={handleCustomBgChange}
          showFloorRings={stage.showFloorRings}
          onChangeFloorRings={stage.setShowFloorRings}
          showGroundShadow={stage.showGroundShadow}
          onChangeGroundShadow={stage.setShowGroundShadow}
          showGrid={stage.showGrid}
          onChangeShowGrid={stage.setShowGrid}
          clips={playback.clips}
          selectedClip={playback.selectedClip}
          showPlayback={stage.showPlayback}
          playback={playback.playback}
          progressSliderRef={playback.progressSliderRef}
          progressTimeRef={playback.progressTimeRef}
          onStepClip={playback.stepClip}
          onStepFrame={(dir) => sceneHandle.current?.stepFrame(dir)}
          onTogglePlayPause={() => {
            if (!playback.playback.active) {
              void playback.playClipFile(playback.selectedClip || playback.clips[0].file);
            } else {
              sceneHandle.current?.togglePause();
            }
          }}
          onCycleSpeed={playback.cycleSpeed}
          onSeekClip={(seconds) => sceneHandle.current?.seekClip(seconds)}
          onToggleLoop={() => sceneHandle.current?.setLoop(!playback.playback.loop)}
          muted={stage.muted}
          onToggleMuted={() => stage.setMuted((prev) => !prev)}
          shading={stage.shading}
          onPatchShading={stage.patchShading}
          shadows={stage.shadows}
          onChangeShadows={stage.setShadows}
          hasProps={playback.hasProps}
          showProps={stage.showProps}
          onChangeShowProps={stage.setShowProps}
          effects={stage.effects}
          onChangeEffects={stage.setEffects}
          cameraLocked={stage.cameraLocked}
          onToggleCameraLock={() => stage.setCameraLocked((prev) => !prev)}
          onResetView={handleResetView}
          onDockTabClick={handleDockTabClick}
          showFaders={stage.showFaders}
          turntable={stage.turntable}
          onToggleTurntable={() => stage.changeTurntable(!stage.turntable)}
          orthographic={stage.orthographic}
          onToggleOrthographic={() => stage.setOrthographic(!stage.orthographic)}
          stageYaw={stage.stageYaw}
          onChangeStageYaw={stage.setStageYaw}
          fov={stage.fov}
          onChangeFov={stage.setFov}
        />

        <ViewerEntryModal
          dragOver={catalog.dragOver}
          loading={pkg.loading}
          loadingTargetName={pkg.loadingTargetName}
          loadElapsedSec={pkg.loadElapsedSec}
          loadProgress={pkg.loadProgress}
          onCancelLoading={pkg.cancelLoading}
          model={pkg.model}
          pickerOpen={pickerOpen}
          onClosePicker={closePicker}
          pillCls={stage.pillCls}
          error={pkg.error}
          onPickFolder={() => void catalog.pickFolder()}
          onRefreshPackages={catalog.refreshPackages}
          pickerProps={catalog.pickerProps}
        />

        {coverBatch.progress ? (
          <div className="cover-batch-hud" data-phase={coverBatch.progress.phase}>
            {coverBatch.progress.phase === 'running' ? (
              <>
                <div className="cover-batch-hud-text">
                  <span>
                    {t('viewer.coverBatchRunning', '正在生成封面 {{index}}/{{total}}', {
                      index: coverBatch.progress.index + 1,
                      total: coverBatch.progress.total,
                    })}
                  </span>
                  <span className="cover-batch-hud-name">{coverBatch.progress.currentName}</span>
                </div>
                <div className="cover-batch-hud-bar">
                  <div
                    className="cover-batch-hud-bar-fill"
                    style={{
                      width: `${Math.round(
                        (coverBatch.progress.index / Math.max(1, coverBatch.progress.total)) * 100,
                      )}%`,
                    }}
                  />
                </div>
                <button
                  type="button"
                  className="cover-batch-hud-btn"
                  onClick={coverBatch.cancel}
                >
                  {t('viewer.coverBatchCancel', '取消')}
                </button>
              </>
            ) : (
              <>
                <div className="cover-batch-hud-text">
                  <span>
                    {coverBatch.progress.phase === 'done'
                      ? t('viewer.coverBatchDone', '封面生成完成：成功 {{ok}} 个', {
                          ok: coverBatch.progress.succeeded,
                        })
                      : t('viewer.coverBatchCanceled', '已取消：完成 {{ok}} 个', {
                          ok: coverBatch.progress.succeeded,
                        })}
                    {coverBatch.progress.failed.length > 0
                      ? t('viewer.coverBatchFailedSuffix', '，失败 {{count}} 个', {
                          count: coverBatch.progress.failed.length,
                        })
                      : ''}
                  </span>
                </div>
                {coverBatch.progress.failed.length > 0 ? (
                  <div className="cover-batch-hud-failed" title={coverBatch.progress.failed.join('\n')}>
                    {coverBatch.progress.failed.slice(0, 3).join('、')}
                    {coverBatch.progress.failed.length > 3 ? ' …' : ''}
                  </div>
                ) : null}
                <div className="cover-batch-hud-actions">
                  <button
                    type="button"
                    className="cover-batch-hud-btn cover-batch-hud-btn-primary"
                    onClick={() => {
                      coverBatch.dismiss();
                      void navigate({ to: coverBatch.returnTo as '/library' });
                    }}
                  >
                    {t('viewer.coverBatchReturn', '返回模组库')}
                  </button>
                  <button
                    type="button"
                    className="cover-batch-hud-btn"
                    onClick={coverBatch.dismiss}
                  >
                    {t('viewer.coverBatchStay', '留在查看器')}
                  </button>
                </div>
              </>
            )}
          </div>
        ) : null}
      </FluentProvider>
    </div>
  );
}
