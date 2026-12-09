export type TuneDeckThemeId = 'onyx' | 'caelestia' | 'catppuccin' | 'nord' | 'amber';

export interface TuneDeckThemeMeta {
  id: TuneDeckThemeId;
  label: string;
  short: string;
  brand: string;
  accent: string;
  secondary: string;
}

export const TUNEDECK_THEMES: TuneDeckThemeMeta[] = [
  {
    id: 'onyx',
    label: 'JBL Onyx',
    short: 'Onyx',
    brand: '#FF6600',
    accent: '#FF6600',
    secondary: '#B8C1FF',
  },
  {
    id: 'caelestia',
    label: 'Caelestia Dusk',
    short: 'Caelestia',
    brand: '#FF6600',
    accent: '#BAC3FF',
    secondary: '#FF7A2F',
  },
  {
    id: 'catppuccin',
    label: 'Catppuccin Mocha',
    short: 'Mocha',
    brand: '#FAB387',
    accent: '#CBA6F7',
    secondary: '#FAB387',
  },
  {
    id: 'nord',
    label: 'Nordic Studio',
    short: 'Nord',
    brand: '#D08770',
    accent: '#88C0D0',
    secondary: '#B48EAD',
  },
  {
    id: 'amber',
    label: 'Cyber Amber',
    short: 'Amber',
    brand: '#FF6600',
    accent: '#FFB000',
    secondary: '#B8C1FF',
  },
];

export const THEME_STORAGE_KEY = 'tunedeck_theme';

export function getActiveTheme(): TuneDeckThemeId {
  if (typeof document === 'undefined') return 'onyx';
  const attr = document.documentElement.getAttribute('data-theme');
  const match = TUNEDECK_THEMES.find((t) => t.id === attr);
  return match ? match.id : 'onyx';
}

export function applyTuneDeckTheme(id: TuneDeckThemeId): TuneDeckThemeMeta {
  const meta = TUNEDECK_THEMES.find((t) => t.id === id) ?? TUNEDECK_THEMES[0];
  if (typeof document !== 'undefined') {
    if (meta.id === 'onyx') {
      document.documentElement.removeAttribute('data-theme');
    } else {
      document.documentElement.setAttribute('data-theme', meta.id);
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, meta.id);
    } catch {
      // Ignore storage errors in restricted browsing contexts
    }
    window.dispatchEvent(new CustomEvent('td-theme-change', { detail: meta.id }));
  }
  return meta;
}
