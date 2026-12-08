import React, { useState } from 'react';
import { Check, Copy, Terminal } from 'lucide-react';
import { toast } from 'sonner';

const TARGETS = [
  {
    id: 'uv',
    label: 'uv (Recommended)',
    cmd: 'git clone https://github.com/KVLNK12305/TuneDeck.git\ncd TuneDeck\nuv sync --extra gui\nuv run tunedeck-sidebar --daemon',
  },
  {
    id: 'win',
    label: 'Windows Setup',
    cmd: 'powershell -ExecutionPolicy Bypass -File .\\scripts\\install-windows.ps1\n# Global hotkey: Ctrl+Alt+J · CLI shims added to PATH',
  },
  {
    id: 'linux',
    label: 'Linux (Any Distro)',
    cmd: '# Ubuntu, Debian, Fedora, Arch, GNOME, KDE, XFCE, Sway, Hyprland\nchmod +x scripts/install-launcher.sh scripts/setup-hyprland.sh\n./scripts/install-launcher.sh          # XDG launchers + tray autostart + systemd\n# ./scripts/setup-hyprland.sh          # Optional: Hyprland SUPER+J + Caelestia rules',
  },
  {
    id: 'pip',
    label: 'pip / python3',
    cmd: 'python3 -m venv .venv\npython -m pip install -e ".[gui]"\ntunedeck-gui --sim',
  },
];

export function InstallTabs() {
  const [active, setActive] = useState(TARGETS[0].id);
  const [copied, setCopied] = useState(false);

  const current = TARGETS.find((t) => t.id === active) ?? TARGETS[0];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(current.cmd);
      setCopied(true);
      toast.success(`Copied ${current.label} commands`);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      toast.error('Clipboard unavailable');
    }
  };

  return (
    <div className="rounded-2xl border border-[var(--td-border)] bg-[var(--td-surface)] overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--td-border)] px-3 py-2 bg-[var(--td-surface-alt)]">
        <div className="flex flex-wrap items-center gap-1">
          {TARGETS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActive(t.id)}
              className={`px-3 py-1 rounded-full text-xs font-semibold transition-all cursor-pointer ${
                active === t.id
                  ? 'bg-[var(--td-accent)] text-[var(--td-accent-text)]'
                  : 'text-[var(--td-text-muted)] hover:text-[var(--td-text)]'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--td-border)] bg-[var(--td-bg)] px-2.5 py-1 text-xs font-semibold text-[var(--td-text-muted)] hover:text-[var(--td-text)] hover:border-[var(--td-accent)] transition-colors cursor-pointer"
        >
          {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
          <span>{copied ? 'Copied' : 'Copy'}</span>
        </button>
      </div>
      <div className="p-4 flex items-start gap-3">
        <Terminal className="h-4 w-4 text-[var(--td-accent)] mt-1 shrink-0" />
        <pre className="text-xs sm:text-sm font-mono text-[var(--td-text)] overflow-x-auto leading-relaxed">
          <code>{current.cmd}</code>
        </pre>
      </div>
    </div>
  );
}
