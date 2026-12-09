import React, { useEffect, useMemo, useState } from 'react';
import NumberFlow from '@number-flow/react';
import { Toaster, toast } from 'sonner';
import {
  BatteryCharging,
  Headphones,
  MessageSquare,
  Shield,
  Sliders,
  Volume2,
  VolumeX,
  Waves,
  Zap,
} from 'lucide-react';
import {
  TUNEDECK_THEMES,
  applyTuneDeckTheme,
  getActiveTheme,
  type TuneDeckThemeId,
} from '../lib/themes';

type NoiseMode = 'ANC' | 'Ambient' | 'TalkThru' | 'Off';

interface ModelSpec {
  id: string;
  name: string;
  category: string;
  battery: number;
  trio?: { left: number; right: number; case: number };
  modes: NoiseMode[];
  freqs: string[];
}

const MODELS: ModelSpec[] = [
  {
    id: 'tune_770nc',
    name: 'JBL Tune 770NC',
    category: 'Over-Ear · Airoha RACE',
    battery: 84,
    modes: ['ANC', 'Ambient', 'TalkThru', 'Off'],
    freqs: ['32', '64', '125', '250', '500', '1k', '2k', '4k', '8k', '16k'],
  },
  {
    id: 'tune_230nc_tws',
    name: 'JBL Tune 230NC TWS',
    category: 'TWS Earbuds · Airoha RACE',
    battery: 78,
    trio: { left: 82, right: 78, case: 95 },
    modes: ['ANC', 'Ambient', 'TalkThru', 'Off'],
    freqs: ['32', '64', '125', '250', '500', '1k', '2k', '4k', '8k', '16k'],
  },
  {
    id: 'flip_6',
    name: 'JBL Flip 6',
    category: 'Portable Speaker · Simulator Only',
    battery: 91,
    modes: [],
    freqs: ['Bass', 'Mid', 'Treble'],
  },
];

const PRESETS: Record<string, number[]> = {
  'Harman Warm': [3, 2, 1, 0, 0, 0, 1, 2, 1, 0],
  'Deep Focus': [1, 1, 0, 0, 2, 3, 2, 0, -1, -1],
  'Late Night': [-2, -1, 0, 1, 2, 2, 1, 0, -1, -2],
  'Bass Boost': [6, 5, 4, 2, 0, 0, 0, 1, 2, 2],
};

function buildSplinePath(points: { x: number; y: number }[]) {
  if (points.length < 2) return '';
  let d = `M ${points[0].x} ${points[0].y}`;
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const c1x = p1.x + (p2.x - p0.x) / 6;
    const c1y = p1.y + (p2.y - p0.y) / 6;
    const c2x = p2.x - (p3.x - p1.x) / 6;
    const c2y = p2.y - (p3.y - p1.y) / 6;
    d += ` C ${c1x} ${c1y}, ${c2x} ${c2y}, ${p2.x} ${p2.y}`;
  }
  return d;
}

export function InteractiveDeckStudio() {
  const [modelIdx, setModelIdx] = useState(0);
  const [noiseMode, setNoiseMode] = useState<NoiseMode>('ANC');
  const [volume, setVolume] = useState(64);
  const [muted, setMuted] = useState(false);
  const [focusMode, setFocusMode] = useState(false);
  const [activePreset, setActivePreset] = useState('Harman Warm');
  const [bands, setBands] = useState<number[]>(PRESETS['Harman Warm']);
  const [theme, setTheme] = useState<TuneDeckThemeId>('onyx');

  useEffect(() => {
    setTheme(getActiveTheme());
    const onThemeEvt = (e: Event) => {
      const detail = (e as CustomEvent<TuneDeckThemeId>).detail;
      if (detail) setTheme(detail);
    };
    window.addEventListener('td-theme-change', onThemeEvt);
    return () => window.removeEventListener('td-theme-change', onThemeEvt);
  }, []);

  const model = MODELS[modelIdx];
  const visibleBands = bands.slice(0, model.freqs.length);
  const headroomDb = useMemo(() => {
    const peak = Math.max(0, ...visibleBands);
    return peak > 0 ? -peak : 0;
  }, [visibleBands]);

  const toggleTheme = (next: TuneDeckThemeId) => {
    const meta = applyTuneDeckTheme(next);
    setTheme(meta.id);
    toast.success(`Theme -> ${meta.label}`, {
      description: 'Synced across Web Studio & Qt Deck language',
    });
  };

  const applyPreset = (name: string) => {
    setActivePreset(name);
    setBands([...PRESETS[name]]);
    const trim = -Math.max(0, ...PRESETS[name].slice(0, model.freqs.length));
    toast.success(`${name} applied`, {
      description: `Digital headroom trim: ${trim.toFixed(1)} dB`,
    });
  };

  const handleNoise = (m: NoiseMode) => {
    setNoiseMode(m);
    toast(`Noise Mode -> ${m}`);
  };

  const handleFocusToggle = () => {
    const next = !focusMode;
    setFocusMode(next);
    if (next) {
      if (model.modes.includes('ANC')) setNoiseMode('ANC');
      setVolume(60);
      setMuted(false);
      toast.success('Lua Action: Focus Mode', { description: 'ANC · 60% OS volume' });
    } else {
      if (model.modes.includes('Ambient')) setNoiseMode('Ambient');
      toast('Focus Mode off', { description: 'Ambient Aware' });
    }
  };

  const svgW = 420;
  const svgH = 128;
  const padX = 22;
  const padY = 18;
  const pts = visibleBands.map((g, i) => {
    const x =
      visibleBands.length === 1
        ? svgW / 2
        : padX + (i / (visibleBands.length - 1)) * (svgW - padX * 2);
    const norm = (g + 12) / 24;
    const y = svgH - padY - norm * (svgH - padY * 2);
    return { x, y };
  });
  const linePath = buildSplinePath(pts);
  const fillPath =
    pts.length > 1
      ? `${linePath} L ${pts[pts.length - 1].x} ${svgH - padY} L ${pts[0].x} ${svgH - padY} Z`
      : '';

  return (
    <div className="td-surface-card relative rounded-3xl p-4 sm:p-6">
      <Toaster theme="dark" position="bottom-right" richColors />

      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-[var(--td-border)]">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex h-2.5 w-2.5 rounded-full bg-emerald-400 shadow-[0_0_10px_#34d399]" />
          <span className="text-xs font-bold tracking-wider uppercase text-[var(--td-text-muted)]">
            Interactive Preview
          </span>
          <div className="flex items-center gap-1 rounded-full bg-[var(--td-surface-alt)] p-0.5 border border-[var(--td-border)]">
            {MODELS.map((m, idx) => (
              <button
                key={m.id}
                type="button"
                onClick={() => {
                  setModelIdx(idx);
                  toast(`Loaded ${m.name}`, { description: m.category });
                }}
                className={`px-2.5 py-1 rounded-full text-[11px] font-semibold transition-all cursor-pointer ${
                  modelIdx === idx
                    ? 'bg-[var(--td-accent)] text-[var(--td-accent-text)]'
                    : 'text-[var(--td-text-muted)] hover:text-[var(--td-text)]'
                }`}
              >
                {m.name.replace('JBL ', '')}
              </button>
            ))}
          </div>
        </div>

        {/* Unified 5-Theme Switcher */}
        <div className="flex flex-wrap items-center gap-1 rounded-full bg-[var(--td-surface-alt)] p-0.5 border border-[var(--td-border)]">
          {TUNEDECK_THEMES.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => toggleTheme(t.id)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold active:scale-95 transition-all cursor-pointer ${
                theme === t.id
                  ? 'bg-[var(--td-accent)] text-[var(--td-accent-text)] shadow-sm'
                  : 'text-[var(--td-text-muted)] hover:text-[var(--td-text)]'
              }`}
            >
              <span
                className="h-2 w-2 rounded-full ring-1 ring-black/30"
                style={{ backgroundColor: theme === t.id ? t.secondary : t.accent }}
              />
              <span>{t.short}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Main Split: Left Quick Deck | Right Spline EQ */}
      <div className="mt-4 grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Compact Quick Control Deck */}
        <div className="lg:col-span-5 rounded-2xl border border-[var(--td-border)] bg-[var(--td-bg)] p-4 flex flex-col gap-3">
          <div className="flex items-center justify-between">
            <div className="inline-flex items-center gap-2 rounded-full bg-[var(--td-surface-alt)] px-3 py-1.5 text-xs font-bold border border-[var(--td-border)]">
              <BatteryCharging className="h-3.5 w-3.5 text-emerald-400" />
              {model.trio ? (
                <span className="flex items-center gap-1.5">
                  L:<NumberFlow value={model.trio.left} />% · R:<NumberFlow value={model.trio.right} />%
                </span>
              ) : (
                <span className="flex items-center">
                  <NumberFlow value={model.battery} />%
                </span>
              )}
            </div>
            <span className="text-[11px] text-[var(--td-text-subtle)] font-medium">
              {model.category}
            </span>
          </div>

          {/* OS Volume Slider */}
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMuted((m) => !m)}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--td-surface-alt)] border border-[var(--td-border)] hover:border-[var(--td-accent)] transition-colors cursor-pointer"
              aria-label="Toggle mute"
            >
              {muted ? (
                <VolumeX className="h-4 w-4 text-[var(--td-text-subtle)]" />
              ) : (
                <Volume2 className="h-4 w-4 text-[var(--td-text)]" />
              )}
            </button>
            <input
              type="range"
              min={0}
              max={100}
              value={volume}
              onChange={(e) => {
                setMuted(false);
                setVolume(Number(e.target.value));
              }}
              className="w-full accent-[var(--td-accent)] cursor-pointer"
              aria-label="System volume"
            />
            <span className="w-10 text-right text-xs font-bold tabular-nums text-[var(--td-text-muted)]">
              {muted ? 'Mute' : <><NumberFlow value={volume} />%</>}
            </span>
          </div>

          {/* 2-col Pill Tiles */}
          <div className="grid grid-cols-2 gap-2.5">
            {model.modes.length > 0 ? (
              <button
                type="button"
                onClick={() => {
                  const i = model.modes.indexOf(noiseMode);
                  handleNoise(model.modes[(i + 1) % model.modes.length]);
                }}
                className={`flex items-center gap-2.5 rounded-full px-3.5 py-2.5 text-left transition-all cursor-pointer border ${
                  noiseMode !== 'Off'
                    ? 'bg-[var(--td-accent)] text-[var(--td-accent-text)] border-transparent'
                    : 'bg-[var(--td-surface-alt)] text-[var(--td-text)] border-[var(--td-border)] hover:border-[var(--td-accent)]'
                }`}
              >
                <Headphones className="h-4 w-4 shrink-0" />
                <div className="min-w-0">
                  <div className="text-xs font-bold leading-tight">Noise Mode</div>
                  <div className="text-[10px] opacity-80 truncate">{noiseMode}</div>
                </div>
              </button>
            ) : (
              <div className="flex items-center gap-2.5 rounded-full px-3.5 py-2.5 bg-[var(--td-surface)] border border-[var(--td-border)] opacity-55">
                <Waves className="h-4 w-4 shrink-0" />
                <div className="min-w-0">
                  <div className="text-xs font-bold leading-tight">No ANC</div>
                  <div className="text-[10px] truncate">Capability Gated</div>
                </div>
              </div>
            )}

            <button
              type="button"
              onClick={() => {
                const keys = Object.keys(PRESETS);
                const next = keys[(keys.indexOf(activePreset) + 1) % keys.length];
                applyPreset(next);
              }}
              className="flex items-center gap-2.5 rounded-full px-3.5 py-2.5 text-left bg-[var(--td-surface-alt)] border border-[var(--td-border)] hover:border-[var(--td-accent)] transition-all cursor-pointer"
            >
              <Sliders className="h-4 w-4 shrink-0 text-[var(--td-accent)]" />
              <div className="min-w-0">
                <div className="text-xs font-bold leading-tight">EQ Curve</div>
                <div className="text-[10px] text-[var(--td-text-muted)] truncate">{activePreset}</div>
              </div>
            </button>

            <button
              type="button"
              onClick={handleFocusToggle}
              className={`flex items-center gap-2.5 rounded-full px-3.5 py-2.5 text-left transition-all cursor-pointer border ${
                focusMode
                  ? 'bg-[var(--td-accent)] text-[var(--td-accent-text)] border-transparent'
                  : 'bg-[var(--td-surface-alt)] text-[var(--td-text)] border-[var(--td-border)] hover:border-[var(--td-accent)]'
              }`}
            >
              <Zap className="h-4 w-4 shrink-0" />
              <div className="min-w-0">
                <div className="text-xs font-bold leading-tight">Focus Mode</div>
                <div className="text-[10px] opacity-80 truncate">ANC · 60%</div>
              </div>
            </button>

            <button
              type="button"
              onClick={() => {
                if (model.modes.includes('TalkThru')) setNoiseMode('TalkThru');
                setVolume(25);
                setMuted(false);
                toast.success('Lua Action: Quick Chat', { description: 'TalkThru · 25% volume' });
              }}
              className="flex items-center gap-2.5 rounded-full px-3.5 py-2.5 text-left bg-[var(--td-surface-alt)] border border-[var(--td-border)] hover:border-[var(--td-accent)] transition-all cursor-pointer"
            >
              <MessageSquare className="h-4 w-4 shrink-0 text-[var(--td-secondary)]" />
              <div className="min-w-0">
                <div className="text-xs font-bold leading-tight">Quick Chat</div>
                <div className="text-[10px] text-[var(--td-text-muted)] truncate">TalkThru · 25%</div>
              </div>
            </button>
          </div>
        </div>

        {/* Interactive Spline EQ Canvas */}
        <div className="lg:col-span-7 rounded-2xl border border-[var(--td-border)] bg-[var(--td-bg)] p-4 flex flex-col justify-between gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Waves className="h-4 w-4 text-[var(--td-secondary)]" />
              <span className="text-xs font-bold tracking-wider uppercase text-[var(--td-text-muted)]">
                {visibleBands.length}-Band Spline Equalizer
              </span>
            </div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-[var(--td-surface-alt)] px-2.5 py-1 text-[11px] font-semibold border border-[var(--td-border)]">
              <Shield className="h-3 w-3 text-emerald-400" />
              <span>
                Headroom Trim:{' '}
                <strong className="text-[var(--td-text)] tabular-nums">
                  <NumberFlow value={headroomDb} format={{ minimumFractionDigits: 1, maximumFractionDigits: 1 }} /> dB
                </strong>
              </span>
            </div>
          </div>

          <svg
            viewBox={`0 0 ${svgW} ${svgH}`}
            className="w-full h-32 rounded-xl bg-[var(--td-surface)] border border-[var(--td-border)]"
          >
            <defs>
              <linearGradient id="tdEqGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--td-secondary)" stopOpacity="0.38" />
                <stop offset="100%" stopColor="var(--td-secondary)" stopOpacity="0.0" />
              </linearGradient>
            </defs>
            <line
              x1={10}
              y1={svgH / 2}
              x2={svgW - 10}
              y2={svgH / 2}
              stroke="rgba(255,255,255,0.12)"
              strokeDasharray="4 4"
            />
            {fillPath && <path d={fillPath} fill="url(#tdEqGrad)" />}
            {linePath && (
              <path
                d={linePath}
                fill="none"
                stroke="var(--td-secondary)"
                strokeWidth="2.8"
                strokeLinecap="round"
              />
            )}
            {pts.map((pt, idx) => (
              <g key={model.freqs[idx]}>
                <circle
                  cx={pt.x}
                  cy={pt.y}
                  r="4.5"
                  fill="var(--td-bg)"
                  stroke="var(--td-accent)"
                  strokeWidth="2.4"
                />
                <text
                  x={pt.x}
                  y={svgH - 4}
                  textAnchor="middle"
                  fontSize="9"
                  fill="var(--td-text-subtle)"
                >
                  {model.freqs[idx]}
                </text>
              </g>
            ))}
          </svg>

          {/* Band Sliders (scrollable on narrow mobile viewports) */}
          <div className="overflow-x-auto pb-1">
            <div
              className="grid gap-1.5 min-w-[300px]"
              style={{ gridTemplateColumns: `repeat(${visibleBands.length}, minmax(0, 1fr))` }}
            >
              {visibleBands.map((gain, i) => (
                <div key={model.freqs[i]} className="flex flex-col items-center gap-1">
                  <input
                    type="range"
                    min={-12}
                    max={12}
                    value={gain}
                    onChange={(e) => {
                      const next = [...bands];
                      next[i] = Number(e.target.value);
                      setBands(next);
                      setActivePreset('Custom');
                    }}
                    aria-label={`${model.freqs[i]} gain`}
                    className="h-12 w-3 cursor-pointer accent-[var(--td-accent)] [writing-mode:vertical-lr] [direction:rtl]"
                  />
                  <span className="text-[10px] font-semibold tabular-nums text-[var(--td-text-muted)]">
                    {gain > 0 ? `+${gain}` : gain}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
