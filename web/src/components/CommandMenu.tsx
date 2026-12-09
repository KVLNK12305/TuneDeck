import React, { useEffect, useState } from 'react';
import { Command } from 'cmdk';
import { Drawer } from 'vaul';
import { ArrowUpRight, BookOpen, Home, Menu, Palette, Search, Shield, Terminal } from 'lucide-react';
import {
  TUNEDECK_THEMES,
  applyTuneDeckTheme,
  getActiveTheme,
  type TuneDeckThemeId,
} from '../lib/themes';

interface NavLink {
  label: string;
  href: string;
  group: string;
}

const LINKS: NavLink[] = [
  { label: 'Home & Interactive Studio', href: '/', group: 'Pages' },
  { label: 'Documentation Overview', href: '/docs', group: 'Docs' },
  { label: 'Installation (Single Package & Setup)', href: '/docs/install', group: 'Docs' },
  { label: 'Shortcuts & Keyboard Mappings', href: '/docs/shortcuts', group: 'Docs' },
  { label: 'Lua Scripting & Hooks API', href: '/docs/lua-api', group: 'Docs' },
  { label: 'Hardware Safety & Battery Probe', href: '/docs/safety', group: 'Docs' },
];

export function CommandMenu() {
  const [open, setOpen] = useState(false);
  const [themeId, setThemeId] = useState<TuneDeckThemeId>('onyx');

  useEffect(() => {
    setThemeId(getActiveTheme());
    const onThemeEvt = (e: Event) => {
      const detail = (e as CustomEvent<TuneDeckThemeId>).detail;
      if (detail) setThemeId(detail);
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    window.addEventListener('td-theme-change', onThemeEvt);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('td-theme-change', onThemeEvt);
      window.removeEventListener('keydown', onKey);
    };
  }, []);

  const navigate = (href: string) => {
    setOpen(false);
    window.location.href = href;
  };

  const selectTheme = (id: TuneDeckThemeId) => {
    applyTuneDeckTheme(id);
    setThemeId(id);
    setOpen(false);
  };

  const cycleTheme = () => {
    const idx = TUNEDECK_THEMES.findIndex((t) => t.id === themeId);
    const next = TUNEDECK_THEMES[(idx + 1) % TUNEDECK_THEMES.length];
    applyTuneDeckTheme(next.id);
    setThemeId(next.id);
  };

  const currentMeta = TUNEDECK_THEMES.find((t) => t.id === themeId) ?? TUNEDECK_THEMES[0];

  return (
    <>
      <button
        type="button"
        onClick={cycleTheme}
        title={`Theme: ${currentMeta.label} (click to cycle)`}
        aria-label={`Switch theme (current: ${currentMeta.label})`}
        className="inline-flex items-center gap-1.5 h-8 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)]/80 px-2.5 text-[11px] font-medium text-[var(--td-text-muted)] hover:border-[var(--td-accent)] hover:text-[var(--td-text)] active:scale-95 transition-all cursor-pointer"
      >
        <span className="inline-flex items-center -space-x-1">
          <span
            className="h-2.5 w-2.5 rounded-full ring-1 ring-black/40"
            style={{ backgroundColor: currentMeta.accent }}
          />
          <span
            className="h-2.5 w-2.5 rounded-full ring-1 ring-black/40"
            style={{ backgroundColor: currentMeta.secondary }}
          />
        </span>
        <span className="hidden xl:inline">{currentMeta.short}</span>
      </button>

      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-2 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)]/80 px-3 py-1.5 text-xs font-medium text-[var(--td-text-muted)] hover:border-[var(--td-accent)] hover:text-[var(--td-text)] active:scale-95 transition-all cursor-pointer"
      >
        <Search className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">Search</span>
        <kbd className="rounded bg-[var(--td-bg)]/80 px-1.5 py-0.5 text-[10px] font-bold border border-[var(--td-border)]">
          Ctrl+K
        </kbd>
      </button>

      {/* Mobile Vaul Drawer */}
      <Drawer.Root>
        <Drawer.Trigger asChild>
          <button
            type="button"
            aria-label="Open navigation drawer"
            className="md:hidden inline-flex items-center justify-center h-8 w-8 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)] text-[var(--td-text)] cursor-pointer"
          >
            <Menu className="h-4 w-4" />
          </button>
        </Drawer.Trigger>
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 bg-black/60 z-50" />
          <Drawer.Content className="fixed bottom-0 left-0 right-0 z-50 rounded-t-3xl border-t border-[var(--td-border)] bg-[var(--td-surface)] p-5 outline-none">
            <div className="mx-auto mb-4 h-1.5 w-10 rounded-full bg-white/20" />
            <div className="mb-3 flex flex-wrap gap-1.5">
              {TUNEDECK_THEMES.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => selectTheme(t.id)}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold border ${
                    themeId === t.id
                      ? 'border-[var(--td-accent)] bg-[var(--td-accent-soft)] text-[var(--td-text)]'
                      : 'border-[var(--td-border)] bg-[var(--td-surface-alt)] text-[var(--td-text-muted)]'
                  }`}
                >
                  <span className="h-2 w-2 rounded-full" style={{ backgroundColor: t.accent }} />
                  <span>{t.short}</span>
                </button>
              ))}
            </div>
            <div className="flex flex-col gap-2">
              {LINKS.map((item) => (
                <a
                  key={item.href}
                  href={item.href}
                  className="rounded-xl px-3.5 py-2.5 text-sm font-semibold text-[var(--td-text)] bg-[var(--td-surface-alt)] border border-[var(--td-border)]"
                >
                  {item.label}
                </a>
              ))}
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* Desktop cmdk Dialog */}
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center bg-black/65 backdrop-blur-sm pt-24 px-4"
          onClick={() => setOpen(false)}
        >
          <div
            className="w-full max-w-lg overflow-hidden rounded-2xl border border-[var(--td-border)] bg-[var(--td-surface)] shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <Command className="w-full">
              <div className="flex items-center gap-2 border-b border-[var(--td-border)] px-3.5">
                <Search className="h-4 w-4 text-[var(--td-text-muted)]" />
                <Command.Input
                  autoFocus
                  placeholder="Jump to docs, shortcuts, or switch TuneDeck theme…"
                  className="w-full bg-transparent py-3 text-sm text-[var(--td-text)] placeholder:text-[var(--td-text-subtle)] outline-none"
                />
                <kbd className="rounded bg-[var(--td-surface-alt)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--td-text-muted)] border border-[var(--td-border)]">
                  ESC
                </kbd>
              </div>
              <Command.List className="max-h-80 overflow-y-auto p-2">
                <Command.Empty className="py-6 text-center text-xs text-[var(--td-text-subtle)]">
                  No matching pages or commands.
                </Command.Empty>
                <Command.Group heading="Navigation" className="px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-[var(--td-text-subtle)]">
                  {LINKS.map((l) => (
                    <Command.Item
                      key={l.href}
                      value={`${l.group} ${l.label}`}
                      onSelect={() => navigate(l.href)}
                      className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--td-text)] aria-selected:bg-[var(--td-accent)] aria-selected:text-[var(--td-accent-text)] cursor-pointer"
                    >
                      {l.href === '/' ? <Home className="h-3.5 w-3.5" /> : l.href.includes('safety') ? <Shield className="h-3.5 w-3.5" /> : l.href.includes('lua') ? <Terminal className="h-3.5 w-3.5" /> : <BookOpen className="h-3.5 w-3.5" />}
                      <span>{l.label}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
                <Command.Group heading="Theme Palettes" className="mt-1 px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-[var(--td-text-subtle)]">
                  {TUNEDECK_THEMES.map((t) => (
                    <Command.Item
                      key={t.id}
                      value={`theme ${t.label} ${t.id}`}
                      onSelect={() => selectTheme(t.id)}
                      className="flex items-center justify-between rounded-xl px-3 py-2 text-xs font-medium text-[var(--td-text)] aria-selected:bg-[var(--td-accent)] aria-selected:text-[var(--td-accent-text)] cursor-pointer"
                    >
                      <span className="flex items-center gap-2.5">
                        <Palette className="h-3.5 w-3.5" />
                        <span>{t.label}</span>
                      </span>
                      <span className="inline-flex items-center gap-1">
                        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: t.accent }} />
                        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: t.secondary }} />
                      </span>
                    </Command.Item>
                  ))}
                  <Command.Item
                    value="github repo source"
                    onSelect={() => window.open('https://github.com/KVLNK12305/TuneDeck', '_blank')}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--td-text)] aria-selected:bg-[var(--td-accent)] aria-selected:text-[var(--td-accent-text)] cursor-pointer"
                  >
                    <ArrowUpRight className="h-3.5 w-3.5" />
                    <span>Open GitHub Repository</span>
                  </Command.Item>
                </Command.Group>
              </Command.List>
            </Command>
          </div>
        </div>
      )}
    </>
  );
}
