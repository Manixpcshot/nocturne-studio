// Shared locale helpers. The interface defaults to English and switches to
// Persian only when the user explicitly picks it (see index.html + main.ts).
export type AppLanguage = 'fa' | 'en';

let current: AppLanguage = 'en';

export function detectLanguage(): AppLanguage {
  try {
    return localStorage.getItem('nocturne-language') === 'fa' ? 'fa' : 'en';
  } catch {
    return 'en';
  }
}

export function setLanguage(language: AppLanguage) {
  current = language;
}

export function getLanguage(): AppLanguage {
  return current;
}

export function isEnglish(): boolean {
  return current === 'en';
}

/** Intl locale tag for the active interface language. */
export function localeTag(language: AppLanguage = current): string {
  return language === 'fa' ? 'fa-IR' : 'en-US';
}

/** Number formatting that follows the selected language instead of always fa-IR. */
export function formatNumber(value: number, options?: Intl.NumberFormatOptions, language: AppLanguage = current): string {
  const safeValue = Number.isFinite(value) ? value : 0;
  return safeValue.toLocaleString(localeTag(language), options);
}

/** Date/time formatting for the active interface language. */
export function formatDate(value: Date | number | string, options?: Intl.DateTimeFormatOptions, language: AppLanguage = current): string {
  return new Intl.DateTimeFormat(localeTag(language), options).format(new Date(value));
}
