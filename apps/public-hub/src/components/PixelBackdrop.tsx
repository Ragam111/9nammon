import { useEffect, useRef } from "react";
import {
  buildScene,
  drawStyle,
  type FxMode,
  type FxStyle,
  INTRO_MS,
  introProgress,
  Pacer,
  type Scene,
  sceneSize,
  takeIntro,
} from "../lib/pixelScene";

interface Props {
  mode: FxMode;
  style?: FxStyle;
}

function media(query: string): MediaQueryList | null {
  try {
    return globalThis.matchMedia?.(query) ?? null;
  } catch {
    return null;
  }
}

/**
 * Decorative pixel landscape behind the home hero. Renders nothing when off.
 * - prefers-reduced-motion: one static frame, never a loop
 * - hidden tab or hero scrolled away: the loop stops until it is visible again
 * - "intro": plays once per tab (about 2.6 s), then stays as a still picture
 */
export function PixelBackdrop({ mode, style = "nature" }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d", { alpha: false });
    if (!canvas || !ctx || mode === "off") return;

    const reduce = media("(prefers-reduced-motion: reduce)");
    const dark = media("(prefers-color-scheme: dark)");
    const forced = document.documentElement.dataset.theme;
    const isDark = () => (forced === "light" ? false : forced === "dark" || !!dark?.matches);

    let scene: Scene | null = null;
    let raf = 0;
    let visible = true;
    let last = 0;
    let elapsed = 0; // ms of animation time, frozen while paused
    const playIntro = mode === "intro" && takeIntro();
    const pacer = new Pacer();

    const still = () => {
      if (scene) drawStyle(ctx, scene, style, isDark(), 1, elapsed / 1000);
    };
    const animating = () =>
      !reduce?.matches && visible && !document.hidden && (mode === "live" || (playIntro && elapsed < INTRO_MS));

    const frame = (now: number) => {
      raf = 0;
      if (!scene || !animating()) return still();
      const dt = last ? now - last : 16.7;
      last = now;
      elapsed += Math.min(dt, 100); // a long stall must not skip the intro
      if (pacer.tick(dt)) {
        const intro = playIntro ? introProgress(elapsed) : 1;
        drawStyle(ctx, scene, style, isDark(), intro, elapsed / 1000);
      }
      raf = requestAnimationFrame(frame);
    };
    const start = () => {
      if (raf || !animating()) return still();
      last = 0;
      raf = requestAnimationFrame(frame);
    };
    const stop = () => {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    };

    const resize = () => {
      const box = canvas.getBoundingClientRect();
      const { w, h } = sceneSize(box.width, box.height);
      if (scene && scene.w === w && scene.h === h) return;
      canvas.width = w;
      canvas.height = h;
      scene = buildScene(w, h);
      if (!playIntro) elapsed = Math.max(elapsed, INTRO_MS);
      still();
      start();
    };

    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    const io = new IntersectionObserver(([entry]) => {
      visible = entry?.isIntersecting ?? true;
      visible ? start() : stop();
    });
    io.observe(canvas);
    const onVisibility = () => (document.hidden ? stop() : start());
    document.addEventListener("visibilitychange", onVisibility);
    const onMotion = () => {
      if (!reduce?.matches) return start();
      stop();
      still();
    };
    reduce?.addEventListener?.("change", onMotion);
    const onScheme = () => still();
    dark?.addEventListener?.("change", onScheme);
    resize();

    return () => {
      stop();
      ro.disconnect();
      io.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      reduce?.removeEventListener?.("change", onMotion);
      dark?.removeEventListener?.("change", onScheme);
    };
  }, [mode, style]);

  if (mode === "off") return null;
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10">
      <canvas ref={ref} className="h-full w-full [image-rendering:pixelated]" />
    </div>
  );
}
