import { memo, useEffect, useRef } from "react";

// Перемещаем небольшой блик поверх материала, не меняя фильтры,
// градиенты и состояние React при движении мыши.
export const Reflection = memo(function Reflection() {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const layer = ref.current;
    const surface = layer?.parentElement;
    if (!layer || !surface) return;
    let frame = 0,
      x = 0,
      y = 0;
    const motion = matchMedia(
      "(hover: hover) and (prefers-reduced-motion: no-preference)",
    );
    function move(e: PointerEvent) {
      if (!motion.matches || e.pointerType === "touch") return;
      x = e.clientX;
      y = e.clientY;
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const rect = layer!.getBoundingClientRect();
        const glint = layer!.firstElementChild as HTMLElement;
        glint.style.transform =
          "translate3d(" + (x - rect.left) + "px," + (y - rect.top) + "px,0)";
      });
    }
    surface.addEventListener("pointermove", move, { passive: true });
    return () => {
      surface.removeEventListener("pointermove", move);
      cancelAnimationFrame(frame);
    };
  }, []);
  return (
    <span className="reflection" ref={ref} aria-hidden="true">
      <i />
    </span>
  );
});
const version = import.meta.env.VITE_STUDIO_VERSION as string;
const channel = /(?:^|-)beta/i.test(version)
  ? "Beta"
  : /(?:^|-)rc/i.test(version)
    ? "RC"
    : "Release";

export function StudioRelease() {
  return (
    <span className="studioRelease">
      <b data-stage={channel}>{channel}</b>
      <span>{version}</span>
      <span className="studioCredit" title="Автор DUSHESS-AI Studio">by DUSHESS-DEV</span>
    </span>
  );
}

export function Wordmark() {
  return (
    <span className="identityStack">
      <span className="wordmark">
        <span className="brandName">DUSHESS-AI</span>{" "}
        <span className="studioCapsule">Studio</span>
      </span>
      <StudioRelease />
    </span>
  );
}

export function Mark({ id }: { id: string }) {
  return (
    <svg viewBox="0 0 100 100" fill="none" aria-hidden="true" className="mark">
      <defs>
        <linearGradient id={id} x1="0%" y1="0%" x2="95%" y2="100%">
          <stop stopColor="#ffffff" />
          <stop offset=".37" stopColor="#d2c4ff" />
          <stop offset=".7" stopColor="#9480fb" />
          <stop offset="1" stopColor="#5855ce" />
        </linearGradient>
        <linearGradient id={id + "b"} x1="100%" y1="0%" x2="0%" y2="90%">
          <stop stopColor="white" />
          <stop offset=".46" stopColor="#aca0ff" />
          <stop offset="1" stopColor="#7651e4" />
        </linearGradient>
      </defs>
      {[0, 90, 180, 270].map((n) => (
        <g key={n} transform={"rotate(" + n + " 50 50)"}>
          <path
            d="M50 3 C54 27 61 39 85 46 L60 45 Q46 43 50 3"
            fill={"url(#" + id + ")"}
          />
          <path
            d="M50 3 C46 29 40 36 23 43 Q47 38 53 53 Q45 37 50 3"
            fill={"url(#" + id + "b)"}
          />
        </g>
      ))}
      <path
        d="M50 12 Q50 48 88 50 Q50 51 50 88 Q50 52 12 50 Q50 49 50 12"
        fill={"url(#" + id + ")"}
      />
    </svg>
  );
}
// Пейзаж остаётся неподвижным, даже когда лента прокручивается.
export const Sky = memo(function Sky() {
  return <div className="sky" aria-hidden="true" />;
});
