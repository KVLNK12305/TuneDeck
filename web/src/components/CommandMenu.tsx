import React, { useEffect, useState } from 'react';
import { Command } from 'cmdk';
import { Drawer } from 'vaul';
import { BookOpen, Home, Menu, Palette, Search, Shield, Sparkles, Terminal } from 'lucide-react';

interface NavLink {
  label: string;
  href: string;
  group: string;
}

const LINKS: NavLink[] = [
  { label: 'Home & Interactive Studio', href: '/', group: 'Pages' },
  { label: 'Documentation Overview', href: '/docs', group: 'Docs' },
  { label: 'Installation (uv, pip, Windows, Hyprland)', href: '/docs/install', group: 'Docs' },
  { label: 'Shortcuts & Keyboard Mappings', href: '/docs/shortcuts', group: 'Docs' },
  { label: 'Lua Scripting & Hooks API', href: '/docs/lua-api', group: 'Docs' },
  { label: 'Hardware Safety & Battery Probe', href: '/docs/safety', group: 'Docs' },
];

export function CommandMenu() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const navigate = (href: string) => {
    setOpen(false);
    window.location.href = href;
  };

  const toggleTheme = () => {
    const cur = document.documentElement.getAttribute('data-theme');
    if (cur === 'caelestia') {
      document.documentElement.removeAttribute('data-theme');
    } else {
      document.documentElement.setAttribute('data-theme', 'caelestia');
    }
    setOpen(false);
  };

  return (
    <>
      <button
        type="button"
        onClick={toggleTheme}
        title="Switch JBL Onyx / Caelestia Theme"
        aria-label="Switch palette theme"
        className="inline-flex items-center justify-center h-8 w-8 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)]/80 text-[var(--td-text-muted)] hover:border-[var(--td-accent)] hover:text-[var(--td-accent)] transition-colors cursor-pointer"
      >
        <Palette className="h-3.5 w-3.5" />
      </button>

      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-2 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)]/80 px-3 py-1.5 text-xs font-medium text-[var(--td-text-muted)] hover:border-[var(--td-accent)] hover:text-[var(--td-text)] transition-colors cursor-pointer"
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
                  placeholder="Jump to docs, install guides, shortcuts, or theme…"
                  className="w-full bg-transparent py-3 text-sm text-[var(--td-text)] placeholder:text-[var(--td-text-subtle)] outline-none"
                />
                <kbd className="rounded bg-[var(--td-surface-alt)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--td-text-muted)] border border-[var(--td-border)]">
                  ESC
                </kbd>
              </div>
              <Command.List className="max-h-72 overflow-y-auto p-2">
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
                <Command.Group heading="Appearance" className="mt-1 px-2 py-1 text-[10px] font-bold uppercase tracking-wider text-[var(--td-text-subtle)]">
                  <Command.Item
                    value="toggle theme onyx caelestia"
                    onSelect={toggleTheme}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--td-text)] aria-selected:bg-[var(--td-accent)] aria-selected:text-[var(--td-accent-text)] cursor-pointer"
                  >
                    <Palette className="h-3.5 w-3.5" />
                    <span>Toggle JBL Onyx / Caelestia Palette</span>
                  </Command.Item>
                  <Command.Item
                    value="github repo source"
                    onSelect={() => window.open('https://github.com/KVLNK12305/TuneDeck', '_blank')}
                    className="flex items-center gap-2.5 rounded-xl px-3 py-2 text-xs font-medium text-[var(--td-text)] aria-selected:bg-[var(--td-accent)] aria-selected:text-[var(--td-accent-text)] cursor-pointer"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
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
