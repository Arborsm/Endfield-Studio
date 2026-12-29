import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

type UiLocale = 'zh-CN' | 'en';

const localeLoaders: Record<UiLocale, () => Promise<{ default: Record<string, unknown> }>> = {
  'zh-CN': () => import('./locales/zh-CN.json'),
  en: () => import('./locales/en.json'),
};

export function detectSystemLanguage(): UiLocale {
  try {
    const locale =
      (typeof navigator !== 'undefined' &&
        (navigator.language ||
          (Array.isArray(navigator.languages) ? navigator.languages[0] : ''))) ||
      '';
    if (locale.toLowerCase().startsWith('zh')) {
      return 'zh-CN';
    }
    if (locale) {
      return 'en';
    }
  } catch {
    // Ignore navigator locale access errors.
  }
  return 'zh-CN';
}

export function resolveUiLanguage(lang: string | undefined): UiLocale {
  const raw = (lang ?? '').trim().toLowerCase();
  if (!raw || raw === 'system' || raw === 'auto') {
    return detectSystemLanguage();
  }
  if (raw === 'zh' || raw.startsWith('zh-')) {
    return 'zh-CN';
  }
  return 'en';
}

export function toBackendLanguage(lang: string | undefined): 'zh-CN' | 'en-US' {
  return resolveUiLanguage(lang) === 'en' ? 'en-US' : 'zh-CN';
}

function readBootLanguage(): UiLocale {
  try {
    const saved = window.localStorage.getItem('studio.language');
    return resolveUiLanguage(saved ?? undefined);
  } catch {
    // Ignore localStorage access errors.
  }
  return detectSystemLanguage();
}

async function ensureLocaleBundle(locale: UiLocale): Promise<void> {
  if (i18n.hasResourceBundle(locale, 'translation')) {
    return;
  }
  const mod = await localeLoaders[locale]();
  i18n.addResourceBundle(locale, 'translation', mod.default, true, true);
}

const bootLang = readBootLanguage();
const bootBundle = (await localeLoaders[bootLang]()).default;

void i18n.use(initReactI18next).init({
  resources: {
    [bootLang]: { translation: bootBundle },
  },
  lng: bootLang,
  fallbackLng: bootLang,
  interpolation: { escapeValue: false },
});

export function applyLanguage(lang: string | undefined): void {
  const raw = (lang ?? '').trim().toLowerCase();
  const persisted =
    !raw || raw === 'system' || raw === 'auto' ? 'system' : resolveUiLanguage(lang);
  const normalized = resolveUiLanguage(lang);
  try {
    window.localStorage.setItem('studio.language', persisted);
  } catch {
    // Ignore localStorage access errors.
  }
  if (i18n.language !== normalized) {
    void ensureLocaleBundle(normalized).then(() => i18n.changeLanguage(normalized));
  }
}

export { i18n };
