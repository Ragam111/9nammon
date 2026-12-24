import { useEffect, useRef } from "react";

type Limb = { x: number; y: number; length: number; width: number; angle: number };

export function BiomeCanvas() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let frame = 0;
    let raf = 0;
    let width = 0;
    let height = 0;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = rect.width;
      height = rect.height;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const mountain = (base: number, color: string, offset: number, scale: number) => {
      ctx.beginPath();
      ctx.moveTo(0, height);
      ctx.lineTo(0, base);
      for (let x = 0; x <= width + 80; x += 80) {
        const y = base - (Math.sin(x * 0.011 + offset) * 26 + Math.cos(x * 0.004 + offset) * 55) * scale;
        ctx.lineTo(x, y);
      }
      ctx.lineTo(width, height);
      ctx.closePath();
      ctx.fillStyle = color;
      ctx.fill();
    };

    const limb = (rootX: number, rootY: number, spec: Limb, phase: number) => {
      const endX = rootX + Math.cos(spec.angle + phase) * spec.length;
      const endY = rootY + Math.sin(spec.angle + phase) * spec.length;
      ctx.save();
      ctx.translate(rootX, rootY);
      ctx.rotate(spec.angle + phase);
      ctx.fillStyle = "rgba(26, 38, 42, 0.92)";
      ctx.fillRect(-spec.width / 2, 0, spec.width, spec.length);
      ctx.restore();
      ctx.beginPath();
      ctx.arc(endX, endY, spec.width * 0.52, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(88, 116, 110, 0.95)";
      ctx.fill();
    };

    const drawEntity = (x: number, y: number, phase: number) => {
      ctx.save();
      ctx.translate(x, y);
      ctx.shadowColor = "rgba(80, 180, 160, 0.16)";
      ctx.shadowBlur = 18;

      ctx.fillStyle = "rgba(25, 44, 48, 0.96)";
      ctx.beginPath();
      ctx.arc(0, -68, 12, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "rgba(52, 76, 75, 0.98)";
      ctx.fillRect(-15, -54, 30, 48);
      limb(0, -52, { x: 0, y: 0, length: 44, width: 8, angle: Math.PI * 0.72 }, phase);
      limb(0, -52, { x: 0, y: 0, length: 44, width: 8, angle: Math.PI * 0.28 }, -phase);
      limb(0, -8, { x: 0, y: 0, length: 50, width: 10, angle: Math.PI * 0.58 }, -phase);
      limb(0, -8, { x: 0, y: 0, length: 50, width: 10, angle: Math.PI * 0.42 }, phase);
      ctx.restore();
    };

    const render = () => {
      frame += reduceMotion ? 0 : 0.012;
      ctx.clearRect(0, 0, width, height);
      const sky = ctx.createLinearGradient(0, 0, 0, height);
      sky.addColorStop(0, "#07151a");
      sky.addColorStop(0.55, "#10252a");
      sky.addColorStop(1, "#1b3031");
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, width, height);

      for (let i = 0; i < 15; i++) {
        const x = (i * 97 + frame * 11) % (width + 180) - 90;
        const y = 72 + (i * 67) % Math.max(180, height * 0.48);
        ctx.beginPath();
        ctx.arc(x, y, 2 + (i % 3), 0, Math.PI * 2);
        ctx.fillStyle = `rgba(170, 220, 194, ${0.05 + (i % 4) * 0.025})`;
        ctx.fill();
      }

      mountain(height * 0.58, "#13282b", 0.2, 0.8);
      mountain(height * 0.72, "#1a3434", 2.1, 1);
      mountain(height * 0.84, "#29413d", 4.2, 0.72);

      ctx.fillStyle = "rgba(92, 154, 137, 0.12)";
      ctx.beginPath();
      ctx.ellipse(width * 0.68, height * 0.76, 220, 42, -0.08, 0, Math.PI * 2);
      ctx.fill();

      const speed = reduceMotion ? 0 : frame;
      const entityX = width * (0.68 + Math.sin(speed * 0.23) * 0.08);
      const entityY = height * 0.79;
      drawEntity(entityX, entityY, reduceMotion ? 0 : Math.sin(speed * 5) * 0.18);

      if (!reduceMotion) raf = window.requestAnimationFrame(render);
    };

    resize();
    window.addEventListener("resize", resize);
    render();
    return () => {
      window.removeEventListener("resize", resize);
      window.cancelAnimationFrame(raf);
    };
  }, []);

  return <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" aria-hidden="true" />;
}
