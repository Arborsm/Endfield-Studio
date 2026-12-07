/** Full Appearance & Wallpaper Studio: 8 presets, Light/Dark/System, WCAG accent, local wallpaper + 2D focal drag + 6 sliders, interface/language, JSON share. */
import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Switch, Text } from '@fluentui/react-components';
import { StatusPill, StudioCard } from '../../components/StudioPrimitives';
import { studioFileUrl } from '../../files/studioFileUrl';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import {
  ACCENT_SWATCHES,
  DEFAULT_APPEARANCE,
  isDarkMode,
  readAppearance,
  THEME_PRESETS,
  WALLPAPER_PRESETS,
  WALLPAPER_RECIPES,
  type ThemeMode,
  type UiDensity,
  type UiPresetId,
  type UiRadius,
  type WallpaperFit,
  type WallpaperId,
} from '../../theme';

export function AppearanceTab({
  onPatchSetting,
}: {
  onPatchSetting: (patch: Record<string, unknown>) => Promise<void> | void;
}) {
  const { t } = useTranslation();
  const settings = useAppStore((s) => s.settings);
  const wallpaperRef = useAppStore((s) => s.wallpaperRef);
  const setWallpaperRef = useAppStore((s) => s.setWallpaperRef);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const setDropToast = useAppStore((s) => s.setDropToast);

  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState('');
  const [uploadingWp, setUploadingWp] = useState(false);
  const cropRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  const ap = useMemo(() => readAppearance(settings), [settings]);
  const dark = isDarkMode(ap.mode);
  const customWpUrl = useMemo(
    () => (wallpaperRef ? studioFileUrl(wallpaperRef.rootId, wallpaperRef.relativePath) : ''),
    [wallpaperRef],
  );
  const hasWp =
    ap.wallpaperId !== 'none' && (ap.wallpaperId !== 'custom' || Boolean(customWpUrl));

  const resolvedLang = (() => {
    const raw = (typeof settings.language === 'string' ? settings.language : '')
      .trim()
      .toLowerCase();
    if (!raw || raw === 'system' || raw === 'auto') {
      return 'system';
    }
    if (raw === 'en' || raw.startsWith('en-')) {
      return 'en';
    }
    return 'zh-CN';
  })();

  const applyPreset = (id: UiPresetId) => {
    const patch: Record<string, unknown> = {
      ui_preset: id,
      ui_accent: '',
      ui_tri_strip: id === 'tactical',
    };
    if (id === 'tactical') {
      patch.ui_radius = 'sharp';
    } else if (ap.radius === 'sharp') {
      patch.ui_radius = 'soft';
    }
    void onPatchSetting(patch);
  };

  const pickCustomWallpaper = async () => {
    setUploadingWp(true);
    try {
      const picked = await call('app.pickFile', {
        title: t('appearance.pickWallpaper', '选择背景图片'),
        filter: 'Images (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.avif)|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.avif|All files (*.*)|*.*',
      });
      if (!picked?.path) {
        return;
      }
      const res = await call('settings.setWallpaper', { sourcePath: picked.path });
      setWallpaperRef(res.wallpaperRef);
      updateSettings(res.settings);
      // Apply crisp default recipe on first custom import
      await onPatchSetting({ ...WALLPAPER_RECIPES.clear });
      setDropToast({
        tone: 'success',
        message: t('appearance.wpLoaded', '已加载背景图片'),
        ts: Date.now(),
      });
    } catch (err) {
      setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
    } finally {
      setUploadingWp(false);
    }
  };

  const removeCustomWallpaper = async () => {
    try {
      const res = await call('settings.setWallpaper', { sourcePath: null });
      setWallpaperRef(null);
      updateSettings(res.settings);
    } catch (err) {
      setDropToast({ tone: 'error', message: String(err), ts: Date.now() });
    }
  };

  const updateFocalFromEvent = (e: React.PointerEvent<HTMLDivElement>, commit: boolean) => {
    const el = cropRef.current;
    if (!el) {
      return;
    }
    const rect = el.getBoundingClientRect();
    const x = Math.max(0, Math.min(100, Math.round(((e.clientX - rect.left) / rect.width) * 100)));
    const y = Math.max(0, Math.min(100, Math.round(((e.clientY - rect.top) / rect.height) * 100)));
    document.documentElement.style.setProperty('--wp-pos-x', `${x}%`);
    document.documentElement.style.setProperty('--wp-pos-y', `${y}%`);
    updateSettings({ ui_wp_pos_x: x, ui_wp_pos_y: y });
    if (commit) {
      void onPatchSetting({ ui_wp_pos_x: x, ui_wp_pos_y: y });
    }
  };

  const buildExportJson = () =>
    JSON.stringify(
      {
        theme: ap.mode,
        ui_preset: ap.preset,
        ui_accent: ap.customAccent,
        ui_radius: ap.radius,
        ui_density: ap.density,
        ui_font_size: ap.fontSize,
        ui_tri_strip: ap.triStrip,
        ui_reduced_motion: ap.reducedMotion,
        ui_wallpaper_id: ap.wallpaperId === 'custom' ? 'none' : ap.wallpaperId,
        ui_wp_fit: ap.wpFit,
        ui_wp_pos_x: ap.wpPosX,
        ui_wp_pos_y: ap.wpPosY,
        ui_wp_scale: ap.wpScale,
        ui_wp_blur: ap.wpBlur,
        ui_wp_bright: ap.wpBright,
        ui_wp_sat: ap.wpSat,
        ui_wp_scrim: ap.wpScrim,
        ui_wp_alpha: ap.wpAlpha,
        ui_wp_glass: ap.wpGlass,
      },
      null,
      2,
    );

  const copyConfigJson = () => {
    void navigator.clipboard?.writeText(buildExportJson()).catch(() => undefined);
    setDropToast({ tone: 'success', message: t('appearance.copiedJson', '已复制配置 JSON'), ts: Date.now() });
  };

  const downloadConfigJson = () => {
    const blob = new Blob([buildExportJson()], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `endfield-theme-${ap.preset}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const applyImportedJson = () => {
    try {
      const parsed = JSON.parse(importText) as Record<string, unknown>;
      const allowed = new Set([
        'theme', 'ui_preset', 'ui_accent', 'ui_radius', 'ui_density', 'ui_font_size',
        'ui_tri_strip', 'ui_reduced_motion', 'ui_wallpaper_id', 'ui_wp_fit', 'ui_wp_pos_x',
        'ui_wp_pos_y', 'ui_wp_scale', 'ui_wp_blur', 'ui_wp_bright', 'ui_wp_sat', 'ui_wp_scrim',
        'ui_wp_alpha', 'ui_wp_glass',
      ]);
      const patch: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(parsed)) {
        if (allowed.has(k)) {
          patch[k] = v;
        }
      }
      void onPatchSetting(patch);
      setImportOpen(false);
      setImportText('');
      setDropToast({ tone: 'success', message: t('appearance.importedJson', '已导入外观配置'), ts: Date.now() });
    } catch {
      setDropToast({ tone: 'error', message: t('appearance.invalidJson', 'JSON 格式无效'), ts: Date.now() });
    }
  };

  const resetAll = () => {
    void onPatchSetting({
      theme: DEFAULT_APPEARANCE.mode,
      ui_preset: DEFAULT_APPEARANCE.preset,
      ui_accent: '',
      ui_radius: DEFAULT_APPEARANCE.radius,
      ui_density: DEFAULT_APPEARANCE.density,
      ui_font_size: DEFAULT_APPEARANCE.fontSize,
      ui_tri_strip: false,
      ui_reduced_motion: false,
      ui_wallpaper_id: 'none',
      ...WALLPAPER_RECIPES.clear,
    });
    setDropToast({ tone: 'info', message: t('appearance.resetDone', '已恢复默认外观'), ts: Date.now() });
  };

  const rowBoxStyle: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 10,
    padding: '9px 11px',
    borderRadius: 'var(--studio-r-ctl)',
    border: '1px solid var(--studio-border)',
    background: 'var(--studio-card-subtle)',
  };

  const isRecipeActive = (r: keyof typeof WALLPAPER_RECIPES) => {
    const rec = WALLPAPER_RECIPES[r];
    return ap.wpBlur === rec.ui_wp_blur && ap.wpScrim === rec.ui_wp_scrim && ap.wpAlpha === rec.ui_wp_alpha;
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 1. Theme Presets & Light/Dark/System */}
      <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <Text weight="semibold" size={400}>
            {t('appearance.themeAndMode', '主题与明暗')}
          </Text>
          <div className="studio-seg-group">
            {(
              [
                ['system', t('common.system', '跟随系统')],
                ['dark', t('common.dark', '深色')],
                ['light', t('common.light', '浅色')],
              ] as [ThemeMode, string][]
            ).map(([m, label]) => (
              <button
                key={m}
                type="button"
                className={
                  ap.mode === m || (m === 'system' && ap.mode === 'auto')
                    ? 'studio-seg-btn studio-seg-btn-active'
                    : 'studio-seg-btn'
                }
                onClick={() => void onPatchSetting({ theme: m })}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="studio-preset-grid">
          {THEME_PRESETS.map((p) => {
            const active = ap.preset === p.id;
            return (
              <button
                key={p.id}
                type="button"
                className={
                  active
                    ? 'studio-preset-card studio-preset-card-active studio-sub-box'
                    : 'studio-preset-card studio-sub-box'
                }
                onClick={() => applyPreset(p.id)}
              >
                <div className="studio-swatch-bar">
                  {p.swatches.map((hex, i) => (
                    <span key={i} style={{ flex: 1, background: hex }} />
                  ))}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <strong style={{ fontSize: 12.5 }}>{t(p.labelKey, p.fallbackName)}</strong>
                  {active ? <StatusPill tone="accent">{t('common.current', '当前')}</StatusPill> : null}
                </div>
              </button>
            );
          })}
        </div>
      </StudioCard>

      {/* 2. Accent Color */}
      <StudioCard padding="14px 16px">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <Text weight="semibold" size={400}>
            {t('appearance.accent', '强调色')}
          </Text>
          <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
            {ACCENT_SWATCHES.map((hex) => (
              <button
                key={hex}
                type="button"
                className={
                  ap.customAccent.toLowerCase() === hex.toLowerCase()
                    ? 'studio-accent-dot studio-accent-dot-active'
                    : 'studio-accent-dot'
                }
                style={{ background: hex }}
                title={hex}
                onClick={() => void onPatchSetting({ ui_accent: hex })}
              />
            ))}
            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                height: 28,
                padding: '0 9px',
                borderRadius: 'var(--studio-r-ctl)',
                border: '1px solid var(--studio-border-strong)',
                background: 'var(--studio-card-subtle)',
                cursor: 'pointer',
                fontSize: 12,
              }}
            >
              <input
                type="color"
                value={ap.customAccent || '#e8b949'}
                onChange={(e) => void onPatchSetting({ ui_accent: e.target.value })}
                style={{ width: 16, height: 16, border: 'none', background: 'transparent', padding: 0, cursor: 'pointer' }}
              />
              <span style={{ fontFamily: 'Consolas, monospace', fontSize: 11.5 }}>
                {ap.customAccent || t('appearance.custom', '自定义')}
              </span>
            </label>
            {ap.customAccent ? (
              <Button size="small" appearance="subtle" onClick={() => void onPatchSetting({ ui_accent: '' })}>
                {t('common.reset', '重置')}
              </Button>
            ) : null}
          </div>
        </div>
      </StudioCard>

      {/* 3. Wallpaper & Image Processing */}
      <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <Text weight="semibold" size={400}>
            {t('appearance.wallpaper', '背景壁纸')}
          </Text>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            {customWpUrl ? (
              <Button size="small" appearance="subtle" onClick={() => void removeCustomWallpaper()}>
                {t('common.remove', '移除')}
              </Button>
            ) : null}
            <Button
              size="small"
              appearance="primary"
              disabled={uploadingWp}
              onClick={() => void pickCustomWallpaper()}
            >
              {customWpUrl
                ? t('appearance.changeImage', '更换图片…')
                : t('appearance.pickImage', '选择图片…')}
            </Button>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(126px, 1fr))', gap: 8 }}>
          {WALLPAPER_PRESETS.map((w) => {
            const active = ap.wallpaperId === w.id;
            const prevCss = (dark ? w.dark : w.light) || 'var(--studio-card-subtle)';
            return (
              <button
                key={w.id}
                type="button"
                className={
                  active
                    ? 'studio-preset-card studio-preset-card-active studio-sub-box'
                    : 'studio-preset-card studio-sub-box'
                }
                style={{ padding: 8, gap: 6 }}
                onClick={() => void onPatchSetting({ ui_wallpaper_id: w.id as WallpaperId })}
              >
                <div
                  style={{
                    height: 36,
                    borderRadius: 'var(--studio-r-sm)',
                    border: '1px solid var(--studio-border)',
                    background: prevCss,
                  }}
                />
                <strong style={{ fontSize: 12 }}>{t(w.labelKey, w.fallbackName)}</strong>
              </button>
            );
          })}
          {customWpUrl ? (
            <button
              type="button"
              className={
                ap.wallpaperId === 'custom'
                  ? 'studio-preset-card studio-preset-card-active studio-sub-box'
                  : 'studio-preset-card studio-sub-box'
              }
              style={{ padding: 8, gap: 6 }}
              onClick={() => void onPatchSetting({ ui_wallpaper_id: 'custom' })}
            >
              <div
                style={{
                  height: 36,
                  borderRadius: 'var(--studio-r-sm)',
                  border: '1px solid var(--studio-border)',
                  backgroundImage: `url("${customWpUrl}")`,
                  backgroundSize: 'cover',
                  backgroundPosition: `${ap.wpPosX}% ${ap.wpPosY}%`,
                }}
              />
              <strong style={{ fontSize: 12, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {ap.wallpaperName || t('appearance.localImage', '本地图片')}
              </strong>
            </button>
          ) : null}
        </div>

        {hasWp ? (
          <>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: 8,
                paddingTop: 8,
                borderTop: '1px solid var(--studio-border)',
              }}
            >
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--studio-text-muted)' }}>
                {t('appearance.wpPresets', '背景预设')}
              </span>
              <div style={{ display: 'flex', gap: 6 }}>
                {(
                  [
                    ['clear', t('appearance.recipe.clear', '清晰')],
                    ['balanced', t('appearance.recipe.balanced', '柔和')],
                    ['mist', t('appearance.recipe.mist', '雾化')],
                  ] as const
                ).map(([key, label]) => (
                  <Button
                    key={key}
                    size="small"
                    appearance={isRecipeActive(key) ? 'primary' : 'secondary'}
                    onClick={() => void onPatchSetting({ ...WALLPAPER_RECIPES[key] })}
                  >
                    {label}
                  </Button>
                ))}
              </div>
            </div>

            {ap.wallpaperId === 'custom' && customWpUrl ? (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                    <strong style={{ color: 'var(--studio-text-muted)' }}>
                      {t('appearance.focalPoint', '构图焦点')}
                    </strong>
                    <span style={{ fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}>
                      X {ap.wpPosX}% · Y {ap.wpPosY}%
                    </span>
                  </div>
                  <div
                    ref={cropRef}
                    className="studio-wp-crop"
                    title={t('appearance.focalHint', '点击或拖动调整焦点')}
                    onPointerDown={(e) => {
                      draggingRef.current = true;
                      e.currentTarget.setPointerCapture?.(e.pointerId);
                      updateFocalFromEvent(e, false);
                    }}
                    onPointerMove={(e) => {
                      if (draggingRef.current) {
                        updateFocalFromEvent(e, false);
                      }
                    }}
                    onPointerUp={(e) => {
                      if (draggingRef.current) {
                        draggingRef.current = false;
                        updateFocalFromEvent(e, true);
                      }
                    }}
                    onPointerCancel={() => {
                      draggingRef.current = false;
                    }}
                  >
                    <div
                      className="studio-wp-crop-img"
                      style={{
                        backgroundImage: `url("${customWpUrl}")`,
                        backgroundSize: ap.wpFit,
                        backgroundPosition: `${ap.wpPosX}% ${ap.wpPosY}%`,
                        filter: `brightness(${ap.wpBright}%) saturate(${ap.wpSat}%)`,
                        transform: `scale(${(ap.wpScale / 100).toFixed(2)})`,
                      }}
                    />
                    <span
                      className="studio-wp-focal-pin"
                      style={{ left: `${ap.wpPosX}%`, top: `${ap.wpPosY}%` }}
                    />
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, justifyContent: 'space-between' }}>
                  <div className="studio-sub-box" style={rowBoxStyle}>
                    <span style={{ fontSize: 12, fontWeight: 600 }}>{t('appearance.fit', '填充')}</span>
                    <div className="studio-seg-group">
                      {(
                        [
                          ['cover', t('appearance.fitCover', '铺满')],
                          ['contain', t('appearance.fitContain', '完整')],
                        ] as [WallpaperFit, string][]
                      ).map(([fit, label]) => (
                        <button
                          key={fit}
                          type="button"
                          className={ap.wpFit === fit ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                          onClick={() => void onPatchSetting({ ui_wp_fit: fit })}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="studio-sub-box" style={rowBoxStyle}>
                    <span style={{ fontSize: 12, fontWeight: 600 }}>{t('appearance.position', '位置')}</span>
                    <div style={{ display: 'flex', gap: 4 }}>
                      {[
                        [50, 18, t('appearance.posTop', '偏上')],
                        [50, 50, t('appearance.posCenter', '居中')],
                        [80, 35, t('appearance.posRight', '偏右')],
                      ].map(([x, y, label]) => (
                        <Button
                          key={String(label)}
                          size="small"
                          appearance="subtle"
                          onClick={() => void onPatchSetting({ ui_wp_pos_x: x, ui_wp_pos_y: y })}
                        >
                          {label}
                        </Button>
                      ))}
                    </div>
                  </div>

                  <div className="studio-sub-box" style={rowBoxStyle}>
                    <span style={{ fontSize: 12, fontWeight: 600 }}>{t('appearance.scale', '缩放')}</span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <input
                        type="range"
                        min={100}
                        max={160}
                        value={ap.wpScale}
                        onChange={(e) => void onPatchSetting({ ui_wp_scale: Number(e.target.value) })}
                        style={{ width: 112, accentColor: 'var(--studio-accent)' }}
                      />
                      <span style={{ fontFamily: 'Consolas, monospace', fontSize: 12, minWidth: 38, textAlign: 'right' }}>
                        {ap.wpScale}%
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            ) : null}

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 8 }}>
              {(
                [
                  ['ui_wp_scrim', t('appearance.scrim', '遮罩'), 0, 85, ap.wpScrim, '%'],
                  ['ui_wp_blur', t('appearance.blur', '模糊'), 0, 24, ap.wpBlur, 'px'],
                  ['ui_wp_bright', t('appearance.brightness', '亮度'), 40, 120, ap.wpBright, '%'],
                  ['ui_wp_sat', t('appearance.saturation', '饱和度'), 0, 120, ap.wpSat, '%'],
                  ['ui_wp_alpha', t('appearance.panelOpacity', '面板不透明度'), 65, 98, ap.wpAlpha, '%'],
                  ['ui_wp_glass', t('appearance.glassBlur', '毛玻璃'), 0, 28, ap.wpGlass, 'px'],
                ] as const
              ).map(([key, label, min, max, val, unit]) => (
                <div key={key} className="studio-sub-box" style={rowBoxStyle}>
                  <span style={{ fontSize: 12, fontWeight: 600 }}>{label}</span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <input
                      type="range"
                      min={min}
                      max={max}
                      value={val}
                      onChange={(e) => void onPatchSetting({ [key]: Number(e.target.value) })}
                      style={{ width: 112, accentColor: 'var(--studio-accent)' }}
                    />
                    <span style={{ fontFamily: 'Consolas, monospace', fontSize: 12, minWidth: 38, textAlign: 'right' }}>
                      {val}
                      {unit}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : null}
      </StudioCard>

      {/* 4. Interface & Language */}
      <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <Text weight="semibold" size={400}>
          {t('appearance.interfaceAndLang', '界面与语言')}
        </Text>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 8 }}>
          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('common.language', '语言')}</strong>
            <div className="studio-seg-group">
              {[
                ['system', t('common.system', '跟随系统')],
                ['zh-CN', '简体中文'],
                ['en', 'English'],
              ].map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  className={resolvedLang === val ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  onClick={() => void onPatchSetting({ language: val })}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('appearance.radius', '边角')}</strong>
            <div className="studio-seg-group">
              {(
                [
                  ['soft', t('appearance.radiusSoft', '柔和')],
                  ['crisp', t('appearance.radiusCrisp', '利落')],
                  ['sharp', t('appearance.radiusSharp', '切角')],
                ] as [UiRadius, string][]
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  className={ap.radius === val ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  onClick={() => void onPatchSetting({ ui_radius: val })}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('appearance.density', '密度')}</strong>
            <div className="studio-seg-group">
              {(
                [
                  ['comfortable', t('appearance.densityComfortable', '舒适')],
                  ['compact', t('appearance.densityCompact', '紧凑')],
                ] as [UiDensity, string][]
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  className={ap.density === val ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  onClick={() => void onPatchSetting({ ui_density: val })}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('appearance.fontSize', '字号')}</strong>
            <div className="studio-seg-group">
              {([12, 13, 14] as const).map((fs) => (
                <button
                  key={fs}
                  type="button"
                  className={ap.fontSize === fs ? 'studio-seg-btn studio-seg-btn-active' : 'studio-seg-btn'}
                  onClick={() => void onPatchSetting({ ui_font_size: fs })}
                >
                  {fs}
                </button>
              ))}
            </div>
          </div>

          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('appearance.triStrip', '顶部三色条')}</strong>
            <Switch
              checked={ap.triStrip}
              onChange={(_ev, d) => void onPatchSetting({ ui_tri_strip: d.checked })}
            />
          </div>

          <div className="studio-sub-box" style={rowBoxStyle}>
            <strong style={{ fontSize: 12.5 }}>{t('appearance.reducedMotion', '减弱动画')}</strong>
            <Switch
              checked={ap.reducedMotion}
              onChange={(_ev, d) => void onPatchSetting({ ui_reduced_motion: d.checked })}
            />
          </div>
        </div>
      </StudioCard>

      {/* 5. Config Import / Export */}
      <StudioCard padding="14px 16px" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <Text weight="semibold" size={400}>
            {t('appearance.configTransfer', '配置导入导出')}
          </Text>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <Button size="small" onClick={copyConfigJson}>
              {t('appearance.copyJson', '复制 JSON')}
            </Button>
            <Button size="small" onClick={downloadConfigJson}>
              {t('appearance.exportJson', '导出 .json')}
            </Button>
            <Button size="small" onClick={() => setImportOpen((v) => !v)}>
              {t('appearance.importJson', '导入')}
            </Button>
            <Button size="small" appearance="subtle" onClick={resetAll}>
              {t('deps.dataRootReset', '恢复默认')}
            </Button>
          </div>
        </div>
        {importOpen ? (
          <div style={{ display: 'flex', gap: 8 }}>
            <Input
              size="small"
              style={{ flex: 1 }}
              value={importText}
              onChange={(_ev, d) => setImportText(d.value)}
              placeholder='{"ui_preset":"alpine","theme":"dark","ui_accent":"#38bdf8"}'
            />
            <Button size="small" appearance="primary" onClick={applyImportedJson}>
              {t('common.apply', '应用')}
            </Button>
          </div>
        ) : null}
      </StudioCard>
    </div>
  );
}
