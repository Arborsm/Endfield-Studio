import { type RefObject, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { resolveCharacterLighting } from '../../viewer/data/efmiLighting';
import type { EffSceneHandle } from '../../viewer/EffScene';
import { DEFAULT_SHADING_CONFIG, type EffShadingConfig } from '../../viewer/effToonMaterial';
import { BACKDROP_PRESETS } from './types';
import { useViewerPreference } from './useViewerPreference';

function readStoredShadingOverrides(): Partial<EffShadingConfig> {
  try {
    const raw = localStorage.getItem('viewer.shadingOverrides');
    const parsed: unknown = JSON.parse(raw ?? '{}');
    if (!parsed || typeof parsed !== 'object') {
      return {};
    }
    const entries = Object.entries(parsed).filter(
      ([key, value]) =>
        Object.prototype.hasOwnProperty.call(DEFAULT_SHADING_CONFIG, key) &&
        typeof value === typeof DEFAULT_SHADING_CONFIG[key as keyof EffShadingConfig],
    );
    return Object.fromEntries(entries) as Partial<EffShadingConfig>;
  } catch {
    return {};
  }
}

export function useViewerStageSettings(
  sceneHandle: RefObject<EffSceneHandle | null>,
  actor: string | undefined,
) {
  const [showHud, setShowHud] = useState(true);
  const [showPerf, setShowPerf] = useViewerPreference<boolean>('showPerf', true);
  const [showProps, setShowProps] = useViewerPreference<boolean>('showProps', true);

  const [backdropId, setBackdropId] = useViewerPreference<string>('backdropId', 'studio-light');
  const [customBg, setCustomBg] = useViewerPreference<string>('customBg', '#242938');
  const [ringOverride, setShowFloorRings] = useViewerPreference<boolean | null>(
    'ringOverride',
    null,
  );
  const showFloorRings = ringOverride ?? backdropId.startsWith('studio-');
  const [shadows, setShadows] = useViewerPreference<boolean>('shadows', true);
  const [showSkeleton, setShowSkeleton] = useViewerPreference<boolean>('showSkeleton', false);
  const [showCenter, setShowCenter] = useViewerPreference<boolean>('showCenter', false);
  const [showGroundShadow, setShowGroundShadow] = useViewerPreference<boolean>(
    'showGroundShadow',
    true,
  );
  const [gridOverride, setShowGrid] = useViewerPreference<boolean | null>('gridOverride', null);
  const showGrid = gridOverride ?? backdropId === 'grid';

  const selectBackdrop = useCallback(
    (id: string) => {
      setBackdropId(id);
      setShowFloorRings(null);
      setShowGrid(null);
    },
    [setBackdropId, setShowFloorRings, setShowGrid],
  );

  const overridesRef = useRef<Partial<EffShadingConfig> | null>(null);
  if (!overridesRef.current) {
    overridesRef.current = readStoredShadingOverrides();
  }
  const [shading, setShading] = useState<EffShadingConfig>(() => ({
    ...DEFAULT_SHADING_CONFIG,
    ...overridesRef.current,
  }));
  const shadingRef = useRef(shading);
  shadingRef.current = shading;

  const [fov, setFov] = useViewerPreference<number>('fov', 20);
  const [turntable, setTurntable] = useViewerPreference<boolean>('turntable', false);
  const [turntableSpeed, setTurntableSpeed] = useViewerPreference<number>('turntableSpeed', 0.6);
  const [cameraFrozen, setCameraFrozen] = useViewerPreference<boolean>('cameraFrozen', false);
  const [cameraLocked, setCameraLocked] = useViewerPreference<boolean>('cameraLocked', true);
  const [useCameraTracks, setUseCameraTracks] = useViewerPreference<boolean>(
    'useCameraTracks',
    true,
  );
  const [orthographic, setOrthographic] = useViewerPreference<boolean>('orthographic', false);

  const [muted, setMuted] = useViewerPreference<boolean>('muted', false);
  const [voiceLanguage, setVoiceLanguage] = useViewerPreference<string>('voiceLanguage', 'CN');
  const [volume, setVolume] = useViewerPreference<number>('volume', 0.8);

  const [effects, setEffects] = useViewerPreference<boolean>('effects', true);
  const [particles, setParticles] = useViewerPreference<boolean>('particles', true);
  const [resolution, setResolution] = useViewerPreference<number>('resolution', 1);
  const [showAxes, setShowAxes] = useViewerPreference<boolean>('showAxes', true);
  const [showFaders, setShowFaders] = useViewerPreference<boolean>('showFaders', true);
  const [showPlayback, setShowPlayback] = useViewerPreference<boolean>('showPlayback', true);

  const changeTurntable = useCallback(
    (enabled: boolean) => {
      if (enabled) {
        setCameraFrozen(false);
      }
      setTurntable(enabled);
    },
    [setCameraFrozen, setTurntable],
  );

  const freezeView = useCallback(
    (enabled: boolean) => {
      if (enabled) {
        setTurntable(false);
      }
      setCameraFrozen(enabled);
    },
    [setCameraFrozen, setTurntable],
  );

  useEffect(() => {
    sceneHandle.current?.setCameraFrozen(cameraFrozen);
  }, [sceneHandle, cameraFrozen]);

  useEffect(() => {
    sceneHandle.current?.setAudio(muted, voiceLanguage, volume);
  }, [sceneHandle, muted, voiceLanguage, volume]);

  useEffect(() => {
    sceneHandle.current?.setOrthographic(orthographic);
  }, [sceneHandle, orthographic]);

  useEffect(() => {
    sceneHandle.current?.setUseCameraTracks(useCameraTracks);
  }, [sceneHandle, useCameraTracks]);

  useEffect(() => {
    sceneHandle.current?.setResolution(resolution);
  }, [sceneHandle, resolution]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.target instanceof HTMLElement &&
        (event.target.matches('input,textarea,select') || event.target.isContentEditable)
      ) {
        return;
      }
      if (event.code === 'KeyC' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        setCameraLocked((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [setCameraLocked]);

  const activeBackdrop = useMemo(() => {
    if (backdropId === 'custom') {
      return { css: customBg, studioLight: false };
    }
    const preset = BACKDROP_PRESETS.find((item) => item.id === backdropId) ?? BACKDROP_PRESETS[0];
    return { css: preset.css, studioLight: preset.studioLight };
  }, [backdropId, customBg]);

  useEffect(() => {
    sceneHandle.current?.setShadingConfig(shading);
  }, [sceneHandle, shading]);

  useEffect(() => {
    sceneHandle.current?.setStageOptions({
      studioLight: activeBackdrop.studioLight,
      studioBackground: backdropId.startsWith('studio-'),
      showFloorRings,
      showGroundShadow,
      shadows,
      skeleton: showSkeleton,
      orbitCenter: showCenter,
      showGrid,
      backgroundCss: activeBackdrop.css,
    });
  }, [
    sceneHandle,
    activeBackdrop,
    backdropId,
    showFloorRings,
    showGroundShadow,
    showGrid,
    shadows,
    showSkeleton,
    showCenter,
  ]);

  useEffect(() => {
    sceneHandle.current?.setFov(fov);
  }, [sceneHandle, fov]);

  useEffect(() => {
    sceneHandle.current?.setTurntable(turntable, turntableSpeed);
  }, [sceneHandle, turntable, turntableSpeed]);

  useEffect(() => {
    sceneHandle.current?.setCameraLocked(cameraLocked);
  }, [sceneHandle, cameraLocked]);

  useEffect(() => {
    sceneHandle.current?.setDecorVisibility(showProps, effects, particles);
  }, [sceneHandle, showProps, effects, particles]);

  const applyActorLighting = useCallback(
    (actorName: string | undefined, texSizeOverride?: number): EffShadingConfig => {
      const currentShading = shadingRef.current;
      const texLimit = texSizeOverride ?? currentShading.maxTextureSize;
      const charLight = resolveCharacterLighting(actorName);
      const nextShading: EffShadingConfig = {
        ...currentShading,
        maxTextureSize: texLimit,
        lightYaw: charLight.yaw + (overridesRef.current?.lightYaw ?? 0),
        lightPitch: charLight.pitch + (overridesRef.current?.lightPitch ?? 0),
        ambient: charLight.ambient + (overridesRef.current?.ambient ?? 0),
        strength: charLight.strength + (overridesRef.current?.strength ?? 0),
      };
      setShading(nextShading);
      return nextShading;
    },
    [],
  );

  const patchShading = useCallback(
    (patch: Partial<EffShadingConfig>) => {
      const light = resolveCharacterLighting(actor);
      const saved: Partial<EffShadingConfig> = { ...overridesRef.current, ...patch };
      const relativeKeys = [
        ['lightYaw', light.yaw],
        ['lightPitch', light.pitch],
        ['strength', light.strength],
        ['ambient', light.ambient],
      ] as const;
      for (const [key, base] of relativeKeys) {
        const nextVal = patch[key];
        if (nextVal !== undefined) {
          saved[key] = nextVal - base;
        }
      }
      overridesRef.current = saved;
      try {
        localStorage.setItem('viewer.shadingOverrides', JSON.stringify(saved));
      } catch {
        // Storage may be unavailable.
      }
      setShading((prev) => ({ ...prev, ...patch }));
    },
    [actor],
  );

  const characterLight = resolveCharacterLighting(actor);
  // The stage fader is an offset from the character's authored key light.
  const relativeYaw = shading.lightYaw - characterLight.yaw;
  const stageYaw =
    Math.abs(relativeYaw) <= 180
      ? relativeYaw
      : THREE.MathUtils.euclideanModulo(relativeYaw + 180, 360) - 180;
  const setStageYaw = useCallback(
    (value: number) => {
      patchShading({ lightYaw: characterLight.yaw + value });
    },
    [characterLight.yaw, patchShading],
  );

  const resetShading = useCallback(() => {
    const light = resolveCharacterLighting(actor);
    overridesRef.current = {};
    try {
      localStorage.removeItem('viewer.shadingOverrides');
    } catch {
      // Storage may be unavailable.
    }
    setShading({
      ...DEFAULT_SHADING_CONFIG,
      lightYaw: light.yaw,
      lightPitch: light.pitch,
      strength: light.strength,
      ambient: light.ambient,
    });
  }, [actor]);

  const resetStageSettings = useCallback(() => {
    resetShading();
    setCustomBg('#242938');
    setResolution(1);
    setCameraLocked(true);
    setCameraFrozen(false);
    setFov(20);
    setTurntable(false);
    setTurntableSpeed(0.6);
    setUseCameraTracks(true);
    setOrthographic(false);
    setShowAxes(true);
    setShowFaders(true);
    selectBackdrop('studio-light');
    setShowGroundShadow(true);
    setShadows(true);
    setShowCenter(false);
    setShowSkeleton(false);
    setEffects(true);
    setParticles(true);
    setShowProps(true);
    setMuted(false);
    setVolume(0.8);
    setVoiceLanguage('CN');
    setShowPlayback(true);
    setShowPerf(true);
    sceneHandle.current?.fitView();
  }, [
    resetShading,
    setCustomBg,
    setResolution,
    setCameraLocked,
    setCameraFrozen,
    setFov,
    setTurntable,
    setTurntableSpeed,
    setUseCameraTracks,
    setOrthographic,
    setShowAxes,
    setShowFaders,
    selectBackdrop,
    setShowGroundShadow,
    setShadows,
    setShowCenter,
    setShowSkeleton,
    setEffects,
    setParticles,
    setShowProps,
    setMuted,
    setVolume,
    setVoiceLanguage,
    setShowPlayback,
    setShowPerf,
    sceneHandle,
  ]);

  return {
    showHud,
    setShowHud,
    showPerf,
    setShowPerf,
    showProps,
    setShowProps,
    backdropId,
    customBg,
    setCustomBg,
    showFloorRings,
    setShowFloorRings,
    shadows,
    setShadows,
    showSkeleton,
    setShowSkeleton,
    showCenter,
    setShowCenter,
    showGroundShadow,
    setShowGroundShadow,
    showGrid,
    setShowGrid,
    selectBackdrop,
    activeBackdrop,
    shading,
    shadingRef,
    applyActorLighting,
    patchShading,
    resetShading,
    stageYaw,
    setStageYaw,
    fov,
    setFov,
    turntable,
    turntableSpeed,
    setTurntableSpeed,
    changeTurntable,
    cameraFrozen,
    freezeView,
    cameraLocked,
    setCameraLocked,
    useCameraTracks,
    setUseCameraTracks,
    orthographic,
    setOrthographic,
    muted,
    setMuted,
    voiceLanguage,
    setVoiceLanguage,
    volume,
    setVolume,
    effects,
    setEffects,
    particles,
    setParticles,
    resolution,
    setResolution,
    showAxes,
    setShowAxes,
    showFaders,
    setShowFaders,
    showPlayback,
    setShowPlayback,
    resetStageSettings,
  };
}
