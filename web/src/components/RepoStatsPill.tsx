import React, { useEffect, useState } from 'react';
import NumberFlow from '@number-flow/react';
import { Eye, Star } from 'lucide-react';

interface RepoStatsPillProps {
  variant?: 'nav' | 'footer';
}

const CACHE_KEY_STARS = 'tunedeck_gh_stars_v1';
const CACHE_KEY_VISITS = 'tunedeck_visits_v1';

export function RepoStatsPill({ variant = 'footer' }: RepoStatsPillProps) {
  const [stars, setStars] = useState<number | null>(null);
  const [visits, setVisits] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), 4000);

    // 1. GitHub repository stargazers_count (cached 10m in sessionStorage)
    const loadStars = async () => {
      try {
        const raw = sessionStorage.getItem(CACHE_KEY_STARS);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (typeof parsed?.val === 'number' && Date.now() - (parsed?.ts || 0) < 600_000) {
            if (!cancelled) setStars(parsed.val);
            return;
          }
        }
        const res = await fetch('https://api.github.com/repos/KVLNK12305/TuneDeck', {
          signal: ctrl.signal,
          headers: { Accept: 'application/vnd.github+json' },
        });
        if (!res.ok) return;
        const json = await res.json();
        if (typeof json?.stargazers_count === 'number' && !cancelled) {
          setStars(json.stargazers_count);
          sessionStorage.setItem(
            CACHE_KEY_STARS,
            JSON.stringify({ val: json.stargazers_count, ts: Date.now() })
          );
        }
      } catch {
        // Offline or rate-limited: leave null for clean fallback label
      }
    };

    // 2. Session-deduplicated public visitor counter
    const loadVisits = async () => {
      try {
        const cached = sessionStorage.getItem(CACHE_KEY_VISITS);
        if (cached) {
          const n = Number(cached);
          if (Number.isFinite(n) && n > 0 && !cancelled) {
            setVisits(n);
            return;
          }
        }
        const res = await fetch('https://api.counterapi.dev/v1/kvlnk12305-tunedeck/visits/up', {
          signal: ctrl.signal,
        });
        if (!res.ok) return;
        const json = await res.json();
        if (typeof json?.count === 'number' && !cancelled) {
          setVisits(json.count);
          sessionStorage.setItem(CACHE_KEY_VISITS, String(json.count));
        }
      } catch {
        // Adblocker/offline fallback
      }
    };

    loadStars();
    loadVisits();

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, []);

  if (variant === 'nav') {
    return (
      <div className="hidden lg:inline-flex items-center gap-1.5">
        <a
          href="https://github.com/KVLNK12305/TuneDeck"
          target="_blank"
          rel="noreferrer"
          title="Star TuneDeck on GitHub"
          className="inline-flex items-center gap-1.5 rounded-full border border-[var(--td-border)] bg-[var(--td-bg)]/70 px-2.5 py-1 text-[11px] font-semibold text-[var(--td-text-muted)] hover:border-[var(--td-accent)] hover:text-[var(--td-text)] transition-colors"
        >
          <Star className="h-3.5 w-3.5 text-amber-400 fill-amber-400/30" />
          <span className="tabular-nums font-mono">
            {stars !== null ? <NumberFlow value={stars} /> : 'Star'}
          </span>
        </a>
        {visits !== null && (
          <span
            title="Total site visits"
            className="inline-flex items-center gap-1.5 rounded-full border border-[var(--td-border)] bg-[var(--td-bg)]/70 px-2.5 py-1 text-[11px] font-mono font-semibold text-[var(--td-text-muted)]"
          >
            <Eye className="h-3.5 w-3.5 text-[var(--td-secondary)]" />
            <NumberFlow value={visits} />
          </span>
        )}
      </div>
    );
  }

  return (
    <div className="inline-flex flex-wrap items-center gap-2">
      <a
        href="https://github.com/KVLNK12305/TuneDeck"
        target="_blank"
        rel="noreferrer"
        className="inline-flex items-center gap-1.5 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)] px-3 py-1 text-xs font-semibold text-[var(--td-text)] hover:border-[var(--td-accent)] transition-colors"
      >
        <Star className="h-3.5 w-3.5 text-amber-400 fill-amber-400/30" />
        <span>GitHub Stars</span>
        {stars !== null && (
          <span className="ml-0.5 rounded-full bg-[var(--td-bg)] px-2 py-0.5 font-mono text-[11px] text-[var(--td-accent)] tabular-nums">
            <NumberFlow value={stars} />
          </span>
        )}
      </a>

      <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--td-border)] bg-[var(--td-surface-alt)] px-3 py-1 text-xs font-semibold text-[var(--td-text-muted)]">
        <Eye className="h-3.5 w-3.5 text-[var(--td-secondary)]" />
        <span>Visitors</span>
        <span className="ml-0.5 rounded-full bg-[var(--td-bg)] px-2 py-0.5 font-mono text-[11px] text-[var(--td-text)] tabular-nums">
          {visits !== null ? <NumberFlow value={visits} /> : '—'}
        </span>
      </span>
    </div>
  );
}
