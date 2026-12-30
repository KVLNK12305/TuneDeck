import React, { useState } from 'react';
import { Check, Copy, Terminal } from 'lucide-react';
import { toast } from 'sonner';

const TARGETS = [
  {
    id: 'uv',
    label: 'uv / pipx (Zero-Venv)',
    cmd: '# Install GUI, Quick SideDeck, TUI & CLI in one global command:\nuv tool install git+https://github.com/KVLNK12305/TuneDeck.git\n# Create starter config, shortcuts/autostart & activate SideDeck right now:\ntunedeck setup',
  },
  {
    id: 'win',
    label: 'Windows Setup',
    cmd: '# Easiest, no Python needed: download and run TuneDeck-Setup-<version>.exe from\n# https://github.com/KVLNK12305/TuneDeck/releases/latest\n\n# Or with uv, which also adds the tunedeck commands to PATH:\nuv tool install git+https://github.com/KVLNK12305/TuneDeck.git\ntunedeck setup\n\n# Or via script from a clone of the repo:\npowershell -ExecutionPolicy Bypass -File .\\scripts\\install-windows.ps1\n# Global hotkey: Ctrl+Alt+J · Start Menu + Startup + Tray SideDeck active',
  },
  {
    id: 'arch',
    label: 'Arch Linux',
    cmd: 'git clone https://github.com/KVLNK12305/TuneDeck.git\ncd TuneDeck/packaging/aur\nmakepkg -si\n# As your normal user: start the Quick SideDeck now and at login\ntunedeck setup',
  },
  {
    id: 'linux',
    label: 'Linux (Any Distro)',
    cmd: '# Ubuntu, Debian, Fedora, Arch, GNOME, KDE, XFCE, Sway, Hyprland\nuv tool install . && tunedeck setup    # XDG launchers + autostart + systemd + SideDeck\n# Optional Hyprland SUPER+J + Caelestia rules:\n# ./scripts/setup-hyprland.sh',
  },
  {
    id: 'pip',
    label: 'pip / Source Dev',
    cmd: 'python -m pip install .\ntunedeck setup       # activates Quick SideDeck\ntunedeck-gui --sim   # explore Audio Studio without a headset (demo mode)',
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
