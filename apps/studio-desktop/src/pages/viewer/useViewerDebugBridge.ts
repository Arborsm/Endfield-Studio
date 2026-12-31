import { type RefObject, useEffect, useRef } from 'react';
import type { ClipInfo, PlaybackState } from '../../viewer/animation';
import type { CameraPreset, EffSceneHandle, PerfStats, ScenePart } from '../../viewer/EffScene';
import type {
  DescribePackageParams,
  FeaturedClipGroup,
  PackageModel,
  ViewerLoadProgress,
} from './types';

export function useViewerDebugBridge({
  sceneHandle,
  latestStatsRef,
  loadPackage,
  loadDiskLod,
  loading,
  loadProgress,
  error,
  model,
  matchedCharacter,
  parts,
  partVisibility,
  variables,
  clips,
  featuredClips,
  loadingClips,
  selectedClip,
  loadingClipFile,
  clipStatus,
  playback,
  backdropCss,
  setHudVisible,
  changeTurntable,
  freezeView,
  setSelectedClip,
  playClipFileRef,
  setVariableValue,
  resetAndSetVariable,
  resetVariables,
}: {
  sceneHandle: RefObject<EffSceneHandle | null>;
  latestStatsRef: RefObject<PerfStats | null>;
  loadPackage: (params: DescribePackageParams, texSize?: number) => Promise<unknown>;
  loadDiskLod: (lodLevel: 0 | 1 | 2 | 3) => Promise<boolean>;
  loading: boolean;
  loadProgress: ViewerLoadProgress;
  error: string;
  model: PackageModel | null;
  matchedCharacter: string;
  parts: ScenePart[];
  partVisibility: Record<string, boolean>;
  variables: Record<string, number>;
  clips: ClipInfo[];
  featuredClips: FeaturedClipGroup[];
  loadingClips: boolean;
  selectedClip: string;
  loadingClipFile: string;
  clipStatus: string;
  playback: PlaybackState;
  backdropCss: string;
  setHudVisible: (visible: boolean) => void;
  changeTurntable: (enabled: boolean) => void;
  freezeView: (frozen: boolean) => void;
  setSelectedClip: (clip: string) => void;
  playClipFileRef: RefObject<(file: string) => Promise<void>>;
  setVariableValue: (name: string, value: number) => void;
  resetAndSetVariable: (name: string, value: number) => void;
  resetVariables: () => void;
}) {
  const debugBridgeRef = useRef<Record<string, unknown>>({});
  debugBridgeRef.current = {
    loadPackage: (params: DescribePackageParams, texSize?: number) => loadPackage(params, texSize),
    loadDiskLod: (lodLevel: 0 | 1 | 2 | 3) => loadDiskLod(lodLevel),
    getState: () => ({
      loading,
      loadProgress,
      error,
      packageDir: model?.packageDir ?? '',
      packageId: model?.id ?? '',
      matchedCharacter,
      partsCount: parts.length,
      activeLodLevel: model?.activeLodLevel ?? 0,
      visiblePartNames: sceneHandle.current?.getVisiblePartNames?.(),
      visiblePartsCount: parts.filter(
        (part) => partVisibility[part.name] ?? part.defaultVisible !== false,
      ).length,
      partNames: parts.map((part) => part.name),
      constants: model?.constants ?? {},
      variables,
      switches: model?.switchGroups ?? model?.keySwitches ?? [],
      clips: clips.map((clip) => ({
        file: clip.file,
        name: clip.name,
        duration: clip.duration,
      })),
      loadingClips,
      featuredClips: featuredClips.map((group) => ({
        label: group.id || group.labelKey,
        items: group.items.map((item) => ({
          file: item.file,
          label: item.name || item.id || item.file,
        })),
      })),
      selectedClip,
      loadingClipFile,
      clipStatus,
      playback: sceneHandle.current?.getPlaybackState() ?? playback,
      perfStats: latestStatsRef.current,
    }),
    getMaterialDiagnostics: () =>
      Object.fromEntries(
        Object.entries(model?.materialProps ?? {}).map(([key, props]) => [
          key,
          props.featureDiagnostics ?? [],
        ]),
      ),
    inspectSkinned: () => sceneHandle.current?.inspectSkinned?.() ?? [],
    inspectUV: (pattern?: string) => sceneHandle.current?.inspectUV?.(pattern) ?? [],
    setPartVisible: (name: string, visible: boolean) => sceneHandle.current?.setPartVisible(name, visible),
    inspectBones: (pattern?: string) => sceneHandle.current?.inspectBones?.(pattern) ?? [],
    inspectWorstVerts: (pattern?: string) => sceneHandle.current?.inspectWorstVerts?.(pattern) ?? [],
    getVisiblePartNames: () => sceneHandle.current?.getVisiblePartNames?.() ?? [],
    setCameraPreset: (preset: CameraPreset, smooth = false) => {
      sceneHandle.current?.setCameraPreset(preset, smooth);
    },
    fitView: () => sceneHandle.current?.fitView(),
    frameLegs: () => sceneHandle.current?.frameLegs?.(),
    frameCover: () => sceneHandle.current?.frameCoverShot(),
    setHudVisible,
    setTurntable: (enabled: boolean) => changeTurntable(enabled),
    setCameraFrozen: (frozen: boolean) => freezeView(frozen),
    stopClip: () => {
      sceneHandle.current?.stopClip();
      setSelectedClip('');
    },
    selectClip: (file: string) => playClipFileRef.current?.(file),
    seekClip: (seconds: number, pause = true) => {
      sceneHandle.current?.seekClip(seconds);
      if (pause) {
        sceneHandle.current?.setPaused(true);
      }
    },
    setPaused: (paused: boolean) => sceneHandle.current?.setPaused(paused),
    stepFrame: (direction: number) => sceneHandle.current?.stepFrame(direction),
    setAutoClothEnabled: (enabled: boolean) => sceneHandle.current?.setAutoClothEnabled(enabled),
    setUseCameraTracks: (enabled: boolean) => sceneHandle.current?.setUseCameraTracks(enabled),
    setCameraDistanceScale: (scale: number) => sceneHandle.current?.setCameraDistanceScale(scale),
    setVariable: (name: string, value: number) => setVariableValue(name, value),
    resetAndSetVariable: (name: string, value: number) => resetAndSetVariable(name, value),
    resetVariables: () => resetVariables(),
    capturePng: (scale: 1 | 2 = 1) => sceneHandle.current?.screenshot(backdropCss, scale) ?? null,
    capturePartPng: (part: string) => sceneHandle.current?.screenshot(backdropCss, 1, part) ?? null,
  };

  useEffect(() => {
    const proxy = new Proxy(
      {},
      {
        get: (_target, prop: string) => debugBridgeRef.current[prop],
      },
    );
    (window as unknown as Record<string, unknown>).__studioViewer = proxy;
    return () => {
      delete (window as unknown as Record<string, unknown>).__studioViewer;
    };
  }, []);
}
