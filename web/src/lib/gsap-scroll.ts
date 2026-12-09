import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { ScrollToPlugin } from 'gsap/ScrollToPlugin';

gsap.registerPlugin(ScrollTrigger, ScrollToPlugin);

let activeCtx: gsap.Context | null = null;
let tabCleanup: (() => void) | null = null;

const TAB_LEAVE_PUNS = [
  '🎧 ANC at 100% — still heard you abandon this tab',
  '😒 Wait… why did you even change tabs?',
  '🎚️ Bold move leaving the only tab with a 10-band EQ',
  '🔇 You switched tabs and voided your bass boost',
  '🔋 Your headset stayed loyal. You switched tabs.',
  '👀 That other tab does not even have Lua hooks',
  '💀 Left TuneDeck to stare at another tab? Tragic.',
];

function initTabTitlePuns(): void {
  tabCleanup?.();

  let baseTitle = document.title;
  let leaveIdx = Math.floor(Math.random() * TAB_LEAVE_PUNS.length);
  let rotateTimer: number | null = null;
  let welcomeTimer: number | null = null;

  const clearTimers = () => {
    if (rotateTimer !== null) {
      window.clearInterval(rotateTimer);
      rotateTimer = null;
    }
    if (welcomeTimer !== null) {
      window.clearTimeout(welcomeTimer);
      welcomeTimer = null;
    }
  };

  const applyLeavePun = () => {
    leaveIdx = (leaveIdx + 1) % TAB_LEAVE_PUNS.length;
    document.title = TAB_LEAVE_PUNS[leaveIdx];
  };

  const onVisibilityChange = () => {
    if (document.hidden) {
      clearTimers();
      if (!TAB_LEAVE_PUNS.includes(document.title) && !document.title.startsWith('✨ ')) {
        baseTitle = document.title;
      }
      applyLeavePun();
      rotateTimer = window.setInterval(applyLeavePun, 4500);
    } else {
      clearTimers();
      document.title = '✨ Welcome back. Your EQ forgives you.';
      welcomeTimer = window.setTimeout(() => {
        document.title = baseTitle;
      }, 1700);
    }
  };

  document.addEventListener('visibilitychange', onVisibilityChange);
  tabCleanup = () => {
    clearTimers();
    document.removeEventListener('visibilitychange', onVisibilityChange);
  };
}

/**
 * Acoustic Boot Preloader:
 * Sweeps 32 Hz -> 16 kHz across an 18-band spectrum + SVG phase ring (~1.2s),
 * supports instant click/Esc skip, and bypasses automatically on reduced motion.
 */
function initAcousticPreloader(): void {
  const loader = document.getElementById('td-preloader');
  if (!loader || loader.style.display === 'none') return;

  const ring = document.getElementById('td-loader-ring') as SVGCircleElement | null;
  const pctEl = document.getElementById('td-loader-pct');
  const freqEl = document.getElementById('td-loader-freq');
  const stepEl = document.getElementById('td-loader-step');
  const coreEl = document.getElementById('td-loader-core');
  const skipBtn = document.getElementById('td-loader-skip');

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced) {
    loader.style.display = 'none';
    return;
  }

  let dismissed = false;
  const circumference = 276.46;
  const freqBands = ['32 Hz', '64 Hz', '125 Hz', '250 Hz', '500 Hz', '1 kHz', '2 kHz', '4 kHz', '8 kHz', '16 kHz'];
  const bootSteps = [
    'PROBING RFCOMM STACK',
    'MOUNTING LUA 5.4 SANDBOX',
    'CALIBRATING 10-BAND SPLINE',
    'HEADSET AUDIO READY',
  ];

  const dismissLoader = () => {
    if (dismissed) return;
    dismissed = true;
    window.removeEventListener('keydown', onEscSkip);

    const out = gsap.timeline({
      onComplete: () => {
        loader.style.display = 'none';
        ScrollTrigger.refresh();
      },
    });
    if (coreEl) {
      out.to(coreEl, { scale: 1.08, opacity: 0, duration: 0.34, ease: 'power2.in' }, 0);
    }
    out.to(
      loader,
      {
        clipPath: 'inset(50% 0% 50% 0%)',
        opacity: 0,
        duration: 0.48,
        ease: 'power3.inOut',
      },
      0.08
    );
  };

  const onEscSkip = (e: KeyboardEvent) => {
    if (e.key === 'Escape') dismissLoader();
  };

  skipBtn?.addEventListener('click', dismissLoader);
  window.addEventListener('keydown', onEscSkip);

  // Sweep progress 0 -> 100 in ~1.15s
  const progressObj = { val: 0 };
  gsap.set(loader, { clipPath: 'inset(0% 0% 0% 0%)' });
  gsap.to(progressObj, {
    val: 100,
    duration: 1.15,
    ease: 'power2.inOut',
    onUpdate: () => {
      const p = progressObj.val;
      if (ring) {
        ring.style.strokeDashoffset = (circumference * (1 - p / 100)).toFixed(2);
      }
      if (pctEl) {
        pctEl.textContent = `${Math.round(p)}%`;
      }
      if (freqEl) {
        const fIdx = Math.min(freqBands.length - 1, Math.floor((p / 100) * freqBands.length));
        freqEl.textContent = freqBands[fIdx];
      }
      if (stepEl) {
        const sIdx = Math.min(bootSteps.length - 1, Math.floor((p / 100) * bootSteps.length));
        stepEl.textContent = bootSteps[sIdx];
      }
    },
    onComplete: dismissLoader,
  });

  // Safety timeout so loader can never hang
  window.setTimeout(dismissLoader, 2400);
}

function initFloatingNavbar(): void {
  const dock = document.getElementById('td-navbar-dock');
  const nav = document.getElementById('td-nav-links');
  const pill = document.getElementById('td-nav-pill');
  const scrollRing = document.getElementById('td-scroll-ring') as SVGCircleElement | null;
  const scrollPct = document.getElementById('td-scroll-pct');

  const ringCircumference = 43.98;
  ScrollTrigger.create({
    trigger: document.documentElement,
    start: 'top top',
    end: 'bottom bottom',
    onUpdate: (self) => {
      const p = Math.min(1, Math.max(0, self.progress));
      if (scrollRing) {
        scrollRing.style.strokeDashoffset = (ringCircumference * (1 - p)).toFixed(2);
      }
      if (scrollPct) {
        scrollPct.textContent = `${Math.round(p * 100)}%`;
      }
    },
  });

  if (dock) {
    ScrollTrigger.create({
      start: 'top -32',
      end: 'max',
      onToggle: (self) => {
        gsap.to(dock, {
          maxWidth: self.isActive ? 1040 : 1152,
          duration: 0.32,
          ease: 'power2.out',
          overwrite: 'auto',
        });
      },
    });
  }

  if (nav && pill) {
    const links = Array.from(nav.querySelectorAll<HTMLAnchorElement>('[data-nav-item]'));
    const activeLink = links.find((a) => a.dataset.active === 'true') || null;

    const movePillTo = (el: HTMLElement | null, immediate = false) => {
      if (!el) {
        gsap.to(pill, { opacity: 0, duration: 0.2, overwrite: 'auto' });
        return;
      }
      const x = el.offsetLeft - 4;
      const width = el.offsetWidth;
      if (immediate) {
        gsap.set(pill, { x, width, opacity: 1 });
      } else {
        gsap.to(pill, {
          x,
          width,
          opacity: 1,
          duration: 0.32,
          ease: 'power3.out',
          overwrite: 'auto',
        });
      }
    };

    if (activeLink) {
      movePillTo(activeLink, true);
    }

    links.forEach((link) => {
      link.addEventListener('mouseenter', () => movePillTo(link));
      link.addEventListener('focus', () => movePillTo(link));
    });

    nav.addEventListener('mouseleave', () => movePillTo(activeLink));
    window.addEventListener('resize', () => {
      if (activeLink) movePillTo(activeLink, true);
    });
  }
}

/**
 * Spatial VR Orientation + Velocity-Aware Camera Reading Stops:
 * - Tilts the workspace slightly when in "Desk Mode" until headset is put on.
 * - While scrolling rapidly between sections, adds smooth velocity-proportional camera drift.
 * - Whenever scroll settles near or enters a [data-reading-stop] checkpoint, smoothly brakes
 *   camera rotation back to flat 0° so text is crisp and updates the right-edge Camera Rail.
 */
function initSpatialOrientationAndReadingStops(isDesktop: boolean): void {
  const world = document.getElementById('td-spatial-world');
  const wearBtn = document.getElementById('td-wear-headset-btn');
  const wearLabel = document.getElementById('td-wear-headset-label');
  const statusDot = document.getElementById('td-orientation-dot');
  const statusText = document.getElementById('td-orientation-status');
  const hud = document.getElementById('td-vr-hud');
  const hudText = document.getElementById('td-vr-hud-text');
  const storyAxis = document.getElementById('td-story-axis');
  const camStateDot = document.getElementById('td-cam-state-dot');
  const camStateText = document.getElementById('td-cam-state-text');
  const camRail = document.getElementById('td-camera-rail');
  const footer = document.getElementById('td-footer');
  const railItems = Array.from(document.querySelectorAll<HTMLElement>('[data-cam-rail-item]'));
  const readingStops = gsap.utils.toArray<HTMLElement>('[data-reading-stop]');

  if (!world) return;

  let headsetWorn = false;
  let activeStopIdx = 0;
  let brakeTimer: number | null = null;
  let isOrbiting = false;
  let footerVisible = false;

  const updateRailVisibility = () => {
    if (!camRail) return;
    // Show neatly centered bottom capsule only after leaving top hero and before reaching footer
    const shouldShow = window.scrollY > 140 && !footerVisible;
    if (shouldShow) {
      camRail.classList.remove('opacity-0', 'pointer-events-none', 'translate-y-2');
      camRail.classList.add('opacity-100', 'pointer-events-auto', 'translate-y-0');
    } else {
      camRail.classList.add('opacity-0', 'pointer-events-none', 'translate-y-2');
      camRail.classList.remove('opacity-100', 'pointer-events-auto', 'translate-y-0');
    }
  };

  if (footer && 'IntersectionObserver' in window) {
    const obs = new IntersectionObserver(
      (entries) => {
        footerVisible = entries.some((e) => e.isIntersecting);
        updateRailVisibility();
      },
      { threshold: 0.05 }
    );
    obs.observe(footer);
  }

  const setViewportOrigin = () => {
    const centerY = window.scrollY + window.innerHeight * 0.45;
    gsap.set(world, { transformOrigin: `50% ${centerY}px` });
  };

  const setRailActive = (idx: number, locked: boolean) => {
    activeStopIdx = idx;
    railItems.forEach((item, i) => {
      const dot = item.querySelector<HTMLElement>('[data-cam-dot]');
      if (i === idx) {
        item.classList.remove('text-[var(--td-text-subtle)]');
        item.classList.add('text-[var(--td-text)]', 'font-bold', 'bg-[var(--td-surface-alt)]');
        if (dot) {
          dot.className = 'h-2 w-2 rounded-full bg-[var(--td-accent)] shadow-[0_0_8px_var(--td-accent)] transition-all';
        }
      } else {
        item.classList.add('text-[var(--td-text-subtle)]');
        item.classList.remove('text-[var(--td-text)]', 'font-bold', 'bg-[var(--td-surface-alt)]');
        if (dot) {
          dot.className = 'h-1.5 w-1.5 rounded-full bg-[var(--td-border)] transition-all';
        }
      }
    });

    if (camStateDot && camStateText) {
      if (locked) {
        camStateDot.className = 'h-2 w-2 rounded-full bg-emerald-400';
        camStateText.textContent = `STOP 0${idx + 1} · READING`;
      } else {
        camStateDot.className = 'h-2 w-2 rounded-full bg-[var(--td-accent)] animate-pulse';
        camStateText.textContent = 'ORBITING…';
      }
    }
  };

  const brakeCameraToReadingStop = () => {
    isOrbiting = false;
    setViewportOrigin();
    gsap.to(world, {
      rotateX: 0,
      rotateY: 0,
      rotateZ: 0,
      scale: 1,
      duration: 0.45,
      ease: 'power3.out',
      overwrite: 'auto',
    });
    if (storyAxis) storyAxis.textContent = `LOCKED · STOP 0${activeStopIdx + 1}`;
    setRailActive(activeStopIdx, true);
  };

  const applyDeskRestTilt = (animate = false) => {
    setViewportOrigin();
    const props = isDesktop
      ? { rotateX: 2.8, rotateY: -4.2, rotateZ: -0.75, scale: 0.985 }
      : { rotateX: 1.8, rotateY: 0, rotateZ: 0, scale: 0.99 };
    if (animate) {
      gsap.to(world, { ...props, duration: 0.85, ease: 'power3.out', overwrite: 'auto' });
    } else {
      gsap.set(world, props);
    }
    if (wearLabel) wearLabel.textContent = 'Put On Headset · Enter Product View';
    if (statusDot) statusDot.className = 'h-2 w-2 rounded-full bg-amber-400';
    if (statusText) statusText.textContent = 'DESK TILT ACTIVE · SCROLL THROUGH ORIGIN TO CALIBRATE VIEW';
  };

  const flashHud = (message: string) => {
    if (!hud || !hudText) return;
    hudText.textContent = message;
    hud.style.opacity = '1';
    window.setTimeout(() => {
      hud.style.opacity = '0';
    }, 1050);
  };

  const calibrateHeadsetOn = (scrollToStory = false) => {
    headsetWorn = true;
    wearBtn?.setAttribute('data-wearing', 'true');
    setViewportOrigin();
    flashHud('CALIBRATING SPATIAL AUDIO · ANC LOCKED');

    const tl = gsap.timeline({ overwrite: 'auto' });
    tl.to(world, {
      rotateY: 9,
      rotateX: -4.5,
      rotateZ: 2.2,
      scale: 0.955,
      duration: 0.36,
      ease: 'power2.in',
    })
      .to(world, {
        rotateY: -4,
        rotateX: 2,
        rotateZ: -0.9,
        scale: 1.015,
        duration: 0.32,
        ease: 'power2.out',
      })
      .to(world, {
        rotateY: 0,
        rotateX: 0,
        rotateZ: 0,
        scale: 1,
        duration: 0.55,
        ease: 'elastic.out(1, 0.75)',
        onComplete: () => {
          if (scrollToStory) {
            const target = document.getElementById('hero-studio') || document.getElementById('narrative-sequence');
            if (target) {
              gsap.to(window, {
                duration: 0.9,
                scrollTo: { y: target, offsetY: 84, autoKill: true },
                ease: 'power3.inOut',
              });
            }
          }
        },
      });

    if (wearLabel) wearLabel.textContent = 'Headset On · Reset Desk Tilt';
    if (statusDot) statusDot.className = 'h-2 w-2 rounded-full bg-emerald-400';
    if (statusText) statusText.textContent = 'HEADSET LOCKED · 0° SPATIAL HORIZON';
  };

  const toggleDeskHeadset = () => {
    if (!headsetWorn) {
      calibrateHeadsetOn(true);
    } else {
      headsetWorn = false;
      wearBtn?.setAttribute('data-wearing', 'false');
      flashHud('HEADSET SET DOWN · DESK PERSPECTIVE RESTORED');
      applyDeskRestTilt(true);
    }
  };

  applyDeskRestTilt(false);
  setRailActive(0, true);
  updateRailVisibility();
  wearBtn?.addEventListener('click', toggleDeskHeadset);

  // Track which reading-stop checkpoint is currently framed in the viewport
  readingStops.forEach((stopEl, idx) => {
    ScrollTrigger.create({
      trigger: stopEl,
      start: 'top 52%',
      end: 'bottom 48%',
      onEnter: () => setRailActive(idx, false),
      onEnterBack: () => setRailActive(idx, false),
    });
  });

  // Velocity-aware camera motion + automatic deceleration reading brake
  ScrollTrigger.create({
    trigger: document.documentElement,
    start: 'top top',
    end: 'bottom bottom',
    onUpdate: (self) => {
      updateRailVisibility();
      const vel = self.getVelocity();
      const absVel = Math.abs(vel);

      if (brakeTimer !== null) {
        window.clearTimeout(brakeTimer);
      }

      if (absVel > 240 && !isOrbiting) {
        isOrbiting = true;
        const dir = vel > 0 ? 1 : -1;
        setViewportOrigin();
        gsap.to(world, {
          rotateX: dir * (isDesktop ? -1.8 : -1.1),
          rotateY: isDesktop ? (activeStopIdx % 2 === 0 ? -1.4 : 1.4) : 0,
          scale: 0.992,
          duration: 0.28,
          ease: 'power2.out',
          overwrite: 'auto',
        });
        if (storyAxis) storyAxis.textContent = 'ORBITING';
        setRailActive(activeStopIdx, false);
      }

      // Whenever scroll slows/pauses inside any checkpoint, brake camera level cleanly to 0°
      brakeTimer = window.setTimeout(() => {
        if (headsetWorn || window.scrollY > 120) {
          if (!headsetWorn && window.scrollY > 120) {
            headsetWorn = true;
            wearBtn?.setAttribute('data-wearing', 'true');
            if (wearLabel) wearLabel.textContent = 'Headset On · Reset Desk Tilt';
            if (statusDot) statusDot.className = 'h-2 w-2 rounded-full bg-emerald-400';
            if (statusText) statusText.textContent = 'HEADSET LOCKED · CAMERA READING STOP';
          }
          brakeCameraToReadingStop();
        }
      }, 170);
    },
  });

  // Individual 3D directional entry for the 4 spatial story cards
  const beats = gsap.utils.toArray<HTMLElement>('[data-gsap="story-beat"]');
  beats.forEach((beat, idx) => {
    const dir = idx % 2 === 0 ? -1 : 1;
    gsap.from(beat, {
      rotateY: dir * 16,
      rotateX: 10,
      y: 36,
      opacity: 0,
      duration: 0.78,
      ease: 'power3.out',
      clearProps: 'transform,opacity',
      scrollTrigger: {
        trigger: beat,
        start: 'top 88%',
        once: true,
      },
    });
  });
}

export function initTuneDeckScroll(): void {
  activeCtx?.revert();
  initTabTitlePuns();
  initAcousticPreloader();

  const mm = gsap.matchMedia();

  activeCtx = gsap.context(() => {
    // 1. Floating glass navbar pill + circular scroll telemetry ring
    initFloatingNavbar();

    // 2. Smooth GSAP anchor scrolling for same-page #hash links (including Camera Rail links)
    document.querySelectorAll<HTMLAnchorElement>('a[href^="#"], a[href^="/#"]').forEach((link) => {
      link.addEventListener('click', (e) => {
        const rawHref = link.getAttribute('href') || '';
        const hashIndex = rawHref.indexOf('#');
        if (hashIndex === -1) return;

        const targetId = rawHref.slice(hashIndex);
        if (targetId.length <= 1) return;

        const isRootHash = rawHref.startsWith('/#');
        if (isRootHash && window.location.pathname !== '/') return;

        const target = document.querySelector(targetId);
        if (!target) return;

        e.preventDefault();
        gsap.to(window, {
          duration: 0.95,
          scrollTo: { y: target, offsetY: 84, autoKill: true },
          ease: 'power3.inOut',
        });
        history.pushState(null, '', targetId);
      });
    });

    // 3. VR orientation + camera reading stops (desktop & mobile)
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      initSpatialOrientationAndReadingStops(window.innerWidth >= 768);
    });

    // 4. General entrance & scroll choreography (all screen widths, non-reduced motion)
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      const heroItems = gsap.utils.toArray<HTMLElement>('[data-gsap="hero"]');
      if (heroItems.length > 0) {
        gsap.from(heroItems, {
          y: 22,
          opacity: 0,
          duration: 0.72,
          delay: 0.35,
          stagger: 0.08,
          ease: 'power3.out',
          clearProps: 'transform,opacity',
        });
      }

      const heroGlow = document.querySelector<HTMLElement>('[data-gsap="hero-glow"]');
      if (heroGlow) {
        gsap.to(heroGlow, {
          y: 90,
          scale: 1.12,
          opacity: 0.35,
          ease: 'none',
          scrollTrigger: {
            trigger: heroGlow.parentElement || heroGlow,
            start: 'top top',
            end: 'bottom top',
            scrub: 0.8,
          },
        });
      }

      const heroStudio = document.querySelector<HTMLElement>('[data-gsap="hero-studio"]');
      if (heroStudio) {
        gsap.from(heroStudio, {
          y: 28,
          opacity: 0,
          duration: 0.85,
          delay: 0.55,
          ease: 'power3.out',
          clearProps: 'opacity',
        });
        gsap.to(heroStudio, {
          y: -18,
          ease: 'none',
          scrollTrigger: {
            trigger: heroStudio,
            start: 'top 65%',
            end: 'bottom top',
            scrub: 0.7,
          },
        });
      }

      gsap.utils.toArray<HTMLElement>('[data-gsap="section-head"]').forEach((head) => {
        gsap.from(head.children, {
          y: 24,
          opacity: 0,
          duration: 0.65,
          stagger: 0.09,
          ease: 'power3.out',
          clearProps: 'transform,opacity',
          scrollTrigger: {
            trigger: head,
            start: 'top 86%',
            once: true,
          },
        });
      });

      const bentoCards = gsap.utils.toArray<HTMLElement>('[data-gsap="bento-card"]');
      if (bentoCards.length > 0) {
        gsap.set(bentoCards, { y: 34, opacity: 0, scale: 0.975 });
        ScrollTrigger.batch(bentoCards, {
          start: 'top 88%',
          once: true,
          onEnter: (batch) => {
            gsap.to(batch, {
              y: 0,
              opacity: 1,
              scale: 1,
              duration: 0.75,
              stagger: 0.11,
              ease: 'power3.out',
              clearProps: 'transform,opacity',
            });
          },
        });
      }

      gsap.utils.toArray<HTMLElement>('[data-gsap="parallax-img"]').forEach((img) => {
        gsap.fromTo(
          img,
          { yPercent: -2.5, scale: 1.03 },
          {
            yPercent: 2.5,
            scale: 1.03,
            ease: 'none',
            scrollTrigger: {
              trigger: img.parentElement || img,
              start: 'top bottom',
              end: 'bottom top',
              scrub: 0.75,
            },
          }
        );
      });

      const featureCards = gsap.utils.toArray<HTMLElement>('[data-gsap="feature-card"]');
      if (featureCards.length > 0) {
        gsap.set(featureCards, { y: 24, opacity: 0 });
        ScrollTrigger.batch(featureCards, {
          start: 'top 90%',
          once: true,
          onEnter: (batch) => {
            gsap.to(batch, {
              y: 0,
              opacity: 1,
              duration: 0.62,
              stagger: 0.08,
              ease: 'power2.out',
              clearProps: 'transform,opacity',
            });
          },
        });
      }

      const installBlock = document.querySelector<HTMLElement>('[data-gsap="install-reveal"]');
      if (installBlock) {
        gsap.from(installBlock, {
          y: 26,
          opacity: 0,
          duration: 0.7,
          ease: 'power3.out',
          clearProps: 'transform,opacity',
          scrollTrigger: {
            trigger: installBlock,
            start: 'top 88%',
            once: true,
          },
        });
      }
    });
  });

  window.addEventListener('load', () => ScrollTrigger.refresh(), { once: true });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initTuneDeckScroll, { once: true });
} else {
  initTuneDeckScroll();
}
document.addEventListener('astro:page-load', initTuneDeckScroll);
