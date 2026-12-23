import { type RefObject, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { call } from '../../rpc/client';
import { type ClipInfo, type PlaybackState } from '../../viewer/animation';
import { bakeStats, ClipCache, embeddedFaces } from '../../viewer/clipCache';
import type { EffSceneHandle, ScenePart } from '../../viewer/EffScene';
import type { EffShadingConfig } from '../../viewer/effToonMaterial';
import type { WarfarinFaceRigData } from '../../viewer/faceRig';
import { MotionDecor } from '../../viewer/motionDecor';
import type { MotionCatalog, MotionPart } from '../../viewer/motionProgram';
import type { Emitter } from '../../viewer/potential';
import type { rebuildSkeleton } from '../../viewer/skeleton';
import type { FeaturedClipGroup } from './types';
import { useViewerPreference } from './useViewerPreference';

export function formatViewerTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) {
    return '0:00.0';
  }
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  const whole = Math.floor(rem);
  const tenths = Math.floor((rem - whole) * 10);
  return `${mins}:${String(whole).padStart(2, '0')}.${tenths}`;
}

type RebuiltSkeleton = NonNullable<ReturnType<typeof rebuildSkeleton>>;

interface ViewerClipsResponse extends MotionCatalog {
  matched?: string;
  clips: ClipInfo[];
  defaultClip?: string | null;
  featured?: FeaturedClipGroup[];
  potential: boolean;
  rootId: string | null;
  offline?: boolean;
}

export function useViewerPlayback({
  sceneHandle,
  shadingRef,
  effects,
  particles,
  parts,
  autoPlay = true,
}: {
  sceneHandle: RefObject<EffSceneHandle | null>;
  shadingRef: RefObject<EffShadingConfig>;
  effects: boolean;
  particles: boolean;
  parts: ScenePart[];
  /** When false (e.g. Workshop editing mode), clips & face rig load silently without auto-playing. */
  autoPlay?: boolean;
}) {
  const { t } = useTranslation();

  const [clips, setClips] = useState<ClipInfo[]>([]);
  const [featuredClips, setFeaturedClips] = useState<FeaturedClipGroup[]>([]);
  const [autoPlayDefaultClip, setAutoPlayDefaultClipState] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('viewer.autoPlayDefaultClip') !== '0';
    } catch {
      return true;
    }
  });
  const setAutoPlayDefaultClip = useCallback((enabled: boolean) => {
    setAutoPlayDefaultClipState(enabled);
    try {
      window.localStorage.setItem('viewer.autoPlayDefaultClip', enabled ? '1' : '0');
    } catch {
      // Storage may be unavailable.
    }
  }, []);

  const [matchedCharacter, setMatchedCharacter] = useState('');
  const [selectedClip, setSelectedClip] = useState('');
  const [loadingClipFile, setLoadingClipFile] = useState('');
  const [clipStatus, setClipStatus] = useState('');
  const [playback, setPlayback] = useState<PlaybackState>({
    active: false,
    playing: false,
    paused: false,
    currentTime: 0,
    duration: 0,
    timeScale: 1,
    loop: true,
  });
  const previousPlayback = useRef(playback);
  const handlePlayback = useCallback((next: PlaybackState) => {
    const prev = previousPlayback.current;
    if (
      prev.active === next.active &&
      prev.playing === next.playing &&
      prev.paused === next.paused &&
      prev.duration === next.duration &&
      prev.timeScale === next.timeScale &&
      prev.loop === next.loop
    ) {
      return;
    }
    previousPlayback.current = next;
    setPlayback(next);
  }, []);

  // Per-frame timeline DOM channel: the slider, time label and active clip
  // progress bar are written directly from the render loop so the timeline
  // feels continuous, while React state stays throttled for button states.
  const progressSliderRef = useRef<HTMLInputElement>(null);
  const progressTimeRef = useRef<HTMLSpanElement>(null);
  const progressBarRef = useRef<HTMLElement | null>(null);
  const handleProgressFrame = useCallback((time: number, duration: number) => {
    const slider = progressSliderRef.current;
    if (slider && document.activeElement !== slider) {
      slider.value = String(Math.min(time, duration || time));
    }
    if (progressTimeRef.current) {
      const label = `${formatViewerTime(time)} / ${formatViewerTime(duration)}`;
      if (progressTimeRef.current.textContent !== label) {
        progressTimeRef.current.textContent = label;
      }
    }
    let bar = progressBarRef.current;
    if (!bar || !bar.isConnected || bar.getAttribute('aria-pressed') !== 'true') {
      bar = document.querySelector<HTMLElement>(
        '.wf-motion-list .wf-option[aria-pressed="true"]',
      );
      progressBarRef.current = bar;
    }
    if (bar) {
      const pct = duration > 0 ? Math.min(100, (100 * time) / duration) : 0;
      bar.style.setProperty('--wf-progress', `${pct}%`);
    }
  }, []);

  const [faceEmotionNames, setFaceEmotionNames] = useState<string[]>([]);
  const [loadingClips, setLoadingClips] = useState(false);
  const [selectedExpression, setSelectedExpression] = useState<string | null>(null);
  const [autoBlink, setAutoBlink] = useViewerPreference<boolean>('autoBlink', true);
  const [followClipFace, setFollowClipFace] = useViewerPreference<boolean>('followClipFace', true);
  const autoBlinkRef = useRef(autoBlink);
  autoBlinkRef.current = autoBlink;
  const followClipFaceRef = useRef(followClipFace);
  followClipFaceRef.current = followClipFace;

  const [potential, setPotential] = useState(false);
  const [hasPotential, setHasPotential] = useState(false);
  const [hasCatalogAssets, setHasCatalogAssets] = useState(false);

  const catalogRef = useRef<MotionCatalog | null>(null);
  const decorationRef = useRef<MotionDecor | null>(null);
  const cacheRef = useRef<ClipCache | null>(null);
  const lastPageRef = useRef('overview');
  const clipRequestRef = useRef(0);

  useEffect(() => {
    return () => {
      ++clipRequestRef.current;
      cacheRef.current?.dispose();
      decorationRef.current?.dispose();
    };
  }, []);

  useEffect(() => {
    sceneHandle.current?.setExpression(selectedExpression);
  }, [sceneHandle, selectedExpression]);

  useEffect(() => {
    sceneHandle.current?.setAutoBlink(autoBlink);
  }, [sceneHandle, autoBlink]);

  useEffect(() => {
    sceneHandle.current?.setFollowClipFace(followClipFace);
  }, [sceneHandle, followClipFace]);

  useEffect(() => {
    let active = true;
    sceneHandle.current?.setParticles('', []);
    if (potential && effects && particles && matchedCharacter) {
      void call<{ rootId: string; emitters: Emitter[] }>('viewer.potential', {
        character: matchedCharacter,
      })
        .then((res) => {
          if (active && res.rootId) {
            sceneHandle.current?.setParticles(res.rootId, res.emitters);
          }
        })
        .catch((err) => {
          if (active) {
            setClipStatus(`clip error: ${String(err)}`);
          }
        });
    }
    return () => {
      active = false;
    };
  }, [sceneHandle, parts, potential, effects, particles, matchedCharacter]);

  const playClipFile = useCallback(
    async (file: string, override?: ClipInfo[]) => {
      const library = catalogRef.current;
      const loader = cacheRef.current;
      const scene = sceneHandle.current;
      if (!library || !scene) {
        return;
      }
      if (!loader) {
        setClipStatus(t('viewer.noSkeleton'));
        return;
      }
      const clipList = override ?? clips;
      const raw = clipList.find((item) => item.file === file);
      const recipe = Object.hasOwn(library.programs, file) ? library.programs[file] : undefined;
      if (!raw && !recipe) {
        return;
      }
      const request = ++clipRequestRef.current;
      const previous = lastPageRef.current;
      const page = file.slice(1);
      const source: MotionPart[] =
        recipe?.routes?.[previous] ??
        recipe?.parts ??
        (raw
          ? [
            {
              file,
              at: 0,
              offset: 0,
              length: raw.duration,
              speed: 1,
              fade: 0,
              camera: [],
            },
          ]
          : []);
      if (!source.length) {
        return;
      }
      const pendingDownloads = new Set(
        source
          .filter((part) => {
            const info = clipList.find((clip) => clip.file === part.file);
            return !info?.downloaded && !info?.local;
          })
          .map((part) => part.file),
      );
      setLoadingClipFile(file);
      setClipStatus(t(pendingDownloads.size ? 'viewer.fetchingClip' : 'viewer.loadingClip'));
      try {
        const prepared = await Promise.all(
          source.map(async (part, index) => {
            const companion = library.deco[part.file];
            const [body, prop, assets] = await Promise.all([
              loader.get(part.file, false, () => {
                pendingDownloads.delete(part.file);
                if (request === clipRequestRef.current && !pendingDownloads.size) {
                  setClipStatus(t('viewer.loadingClip'));
                }
              }),
              companion ? loader.get(companion, true) : undefined,
              decorationRef.current?.prepare(part.file, part.effectCues),
            ]);
            const track =
              library.tracks?.rows?.[page]?.parts[String(index)] ??
              library.tracks?.clips?.[part.file];
            const partLength = part.length > 0 ? part.length : body.duration;
            return {
              ...part,
              length: partLength,
              body,
              prop,
              decor: assets?.decor,
              missing: assets?.missing ?? [],
              track,
              embeddedFace: embeddedFaces.has(body),
              sounds: part.sounds ?? library.sounds?.[part.file],
              face: clipList.find((clip) => clip.file === part.file)?.face?.anim,
            };
          }),
        );
        if (request !== clipRequestRef.current) {
          return;
        }
        const frames = library.camera.moves?.[`${previous}_${page}`] ?? library.camera.poses?.[page];
        const camera = frames
          ? { at: 0, rate: library.camera.rate || 30, duration: Infinity, frames }
          : undefined;
        scene.playProgram({
          parts: prepared,
          loop: recipe?.loop ?? Boolean(raw?.loop),
          loopTail: Boolean(recipe?.loop && prepared.length > 1 && (recipe.loopTail ?? false)),
          camera,
        });
        lastPageRef.current = library.camera.poses?.[page] ? page : 'overview';
        setSelectedClip(file);
        const missing = prepared.flatMap((part) => part.missing);
        const stats = !recipe && bakeStats.get(prepared[0].body);
        setClipStatus(
          missing.length
            ? t('viewer.missingMotionAssets', { count: missing.length })
            : stats
              ? t('viewer.bakeStats', { resolved: stats.resolved, aux: stats.aux })
              : '',
        );
      } catch (err) {
        if (request === clipRequestRef.current) {
          setClipStatus(`clip error: ${String(err)}`);
        }
      } finally {
        if (request === clipRequestRef.current) {
          setLoadingClipFile('');
        }
      }
    },
    [clips, sceneHandle, t],
  );

  const playClipFileRef = useRef(playClipFile);
  playClipFileRef.current = playClipFile;

  const cancelClipRequests = useCallback(() => {
    ++clipRequestRef.current;
    setLoadingClips(false);
  }, []);

  const resetForNewPackage = useCallback(() => {
    ++clipRequestRef.current;
    decorationRef.current?.dispose();
    decorationRef.current = null;
    cacheRef.current?.dispose();
    cacheRef.current = null;
    catalogRef.current = null;
    lastPageRef.current = 'overview';
    setHasPotential(false);
    setPotential(false);
    setHasCatalogAssets(false);
    sceneHandle.current?.stopClip();
    sceneHandle.current?.setCompanionClip(null);
    sceneHandle.current?.setFaceRigData(null);
    sceneHandle.current?.setClipFaceAnim(null);
    setLoadingClipFile('');
    setClips([]);
    setFeaturedClips([]);
    setMatchedCharacter('');
    setLoadingClips(false);
    setSelectedClip('');
    setClipStatus('');
    setFaceEmotionNames([]);
    setSelectedExpression(null);
  }, [sceneHandle]);

  const loadActorMotionAndFace = useCallback(
    (
      actorHint: string,
      packageSkeletons: Map<number, RebuiltSkeleton>,
      isCurrentRequest: () => boolean,
    ) => {
      if (!actorHint) {
        return;
      }
      let shouldAutoPlay = autoPlay;
      if (shouldAutoPlay) {
        try {
          shouldAutoPlay = window.localStorage.getItem('viewer.autoPlayDefaultClip') !== '0';
        } catch {
          shouldAutoPlay = true;
        }
      }
      setLoadingClips(true);
      void Promise.all([
        call<ViewerClipsResponse>('viewer.clips', { character: actorHint }).catch(() => null),
        call<{ matched?: string; face?: WarfarinFaceRigData | null }>('viewer.faceRig', {
          character: actorHint,
        }).catch(() => null),
      ])
        .then(([clipResult, faceResult]) => {
          if (!isCurrentRequest()) {
            return;
          }
          if (faceResult?.face) {
            setFaceEmotionNames(Object.keys(faceResult.face.emotions ?? {}));
            sceneHandle.current?.setFaceRigData(faceResult.face);
            sceneHandle.current?.setAutoBlink(autoBlinkRef.current);
            sceneHandle.current?.setFollowClipFace(followClipFaceRef.current);
          }
          if (clipResult) {
            const fetched = clipResult.clips ?? [];
            setClips(fetched);
            setFeaturedClips(clipResult.featured ?? []);
            const matched = clipResult.matched ?? actorHint;
            setMatchedCharacter(matched);
            catalogRef.current = clipResult;
            setHasPotential(clipResult.potential);
            setHasCatalogAssets(Boolean(Object.keys(clipResult.assets ?? {}).length));
            const bodyRoot = packageSkeletons.get(0)?.root;
            if (bodyRoot) {
              decorationRef.current = new MotionDecor(
                bodyRoot,
                clipResult,
                matched,
                Boolean(packageSkeletons.get(1)?.root),
                () => shadingRef.current,
              );
              cacheRef.current = new ClipCache(
                matched,
                bodyRoot,
                packageSkeletons.get(1)?.root,
                decorationRef.current.mounts,
                faceResult?.face?.bones,
                (file) => {
                  if (!isCurrentRequest()) {
                    return;
                  }
                  setClips((list) =>
                    list.some((item) => item.file === file && !item.downloaded)
                      ? list.map((item) =>
                        item.file === file ? { ...item, downloaded: true } : item,
                      )
                      : list,
                  );
                },
              );
            }
            if (fetched.length) {
              const initialFile = clipResult.defaultClip || fetched[0].file;
              setSelectedClip(initialFile);
              if (shouldAutoPlay) {
                void playClipFileRef.current(initialFile, fetched);
              }
            }
          }
        })
        .finally(() => {
          if (isCurrentRequest()) {
            setLoadingClips(false);
          }
        });
    },
    [autoPlay, sceneHandle, shadingRef],
  );

  const featuredWithCache = useMemo(() => {
    const cached = new Set(clips.filter((clip) => clip.downloaded).map((clip) => clip.file));
    return featuredClips.map((group) => ({
      ...group,
      items: group.items.map((item) => {
        const programParts = catalogRef.current?.programs[item.file]?.parts;
        return {
          ...item,
          downloaded: programParts?.length
            ? programParts.every((part) => cached.has(part.file))
            : cached.has(item.file),
        };
      }),
    }));
  }, [clips, featuredClips]);

  const stopClip = useCallback(() => {
    ++clipRequestRef.current;
    setSelectedClip('');
    setClipStatus('');
    setLoadingClipFile('');
    sceneHandle.current?.setCompanionClip(null);
    sceneHandle.current?.stopClip();
    sceneHandle.current?.setClipFaceAnim(null);
  }, [sceneHandle]);

  const stepClip = useCallback(
    (dir: -1 | 1) => {
      const file = loadingClipFile || selectedClip;
      const files = file.startsWith('@')
        ? featuredClips.flatMap((group) => group.items.map((item) => item.file))
        : clips.map((clip) => clip.file);
      if (!files.length) {
        return;
      }
      const index = files.indexOf(file);
      const nextIndex =
        index < 0 ? (dir > 0 ? 0 : files.length - 1) : (index + dir + files.length) % files.length;
      void playClipFile(files[nextIndex]);
    },
    [clips, featuredClips, loadingClipFile, playClipFile, selectedClip],
  );

  const cycleSpeed = useCallback(() => {
    const speeds = [0.25, 0.5, 1, 1.5, 2];
    const idx = speeds.indexOf(playback.timeScale);
    const next = speeds[(idx + 1) % speeds.length];
    sceneHandle.current?.setTimeScale(next);
  }, [playback.timeScale, sceneHandle]);

  const resetPlaybackPreferences = useCallback(() => {
    setFollowClipFace(true);
    setAutoBlink(true);
    setPotential(false);
    setAutoPlayDefaultClip(true);
  }, [setAutoBlink, setAutoPlayDefaultClip, setFollowClipFace]);

  const hasProps =
    hasCatalogAssets || parts.some((part) => (part.packageIndex ?? 0) > 0);

  return {
    clips,
    featuredClips,
    featuredWithCache,
    autoPlayDefaultClip,
    setAutoPlayDefaultClip,
    matchedCharacter,
    selectedClip,
    setSelectedClip,
    loadingClipFile,
    clipStatus,
    playback,
    handlePlayback,
    progressSliderRef,
    progressTimeRef,
    handleProgressFrame,
    faceEmotionNames,
    loadingClips,
    selectedExpression,
    setSelectedExpression,
    autoBlink,
    setAutoBlink,
    followClipFace,
    setFollowClipFace,
    potential,
    setPotential,
    hasPotential,
    hasProps,
    playClipFile,
    playClipFileRef,
    stopClip,
    stepClip,
    cycleSpeed,
    cancelClipRequests,
    resetForNewPackage,
    loadActorMotionAndFace,
    resetPlaybackPreferences,
  };
}
