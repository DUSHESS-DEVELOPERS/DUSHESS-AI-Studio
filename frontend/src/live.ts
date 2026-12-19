import { useCallback, useLayoutEffect, useRef } from "react";
import type { Row } from "./api";

// Снимки получает только активный ответ. Завершение не зависит от таймера
// вкладки, последняя версия сразу записывается в общее дерево.
export function liveRow(initial: Row) {
  let snapshot = initial;
  const listeners = new Set<() => void>();
  let frame = 0,
    last = 0;
  let pending: Row | undefined;
  function flush(now: number) {
    if (now - last < 32) {
      frame = requestAnimationFrame(flush);
      return;
    }
    frame = 0;
    last = now;
    if (!pending) return;
    snapshot = { ...pending };
    pending = undefined;
    listeners.forEach((fn) => fn());
  }
  return {
    read: () => snapshot,
    subscribe(fn: () => void) {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
    schedule(row: Row) {
      pending = row;
      if (!frame) frame = requestAnimationFrame(flush);
    },
    stop() {
      cancelAnimationFrame(frame);
      pending = undefined;
    },
  };
}
export type LiveRow = ReturnType<typeof liveRow>;

// Стабильная ссылка для обработчиков в сохранённых сообщениях.
// При вызове используется последняя зафиксированная версия состояния.
export function useHandler<A extends unknown[], R>(fn: (...args: A) => R) {
  const current = useRef(fn);
  useLayoutEffect(() => {
    current.current = fn;
  });
  return useCallback((...args: A) => current.current(...args), []);
}

export function useFollow(leaf: number | null, visible: boolean) {
  const scroll = useRef<HTMLDivElement>(null);
  const jumpButton = useRef<HTMLButtonElement>(null);
  const follow = useRef(true);
  const jump = useRef(false);
  const toEnd = useCallback(() => {
    follow.current = true;
    jump.current = true;
  }, []);
  useLayoutEffect(() => {
    const el = scroll.current;
    const body = el?.querySelector(".transcript");
    const button = jumpButton.current;
    if (!el || !body || !visible) return;
    let frame = 0,
      previous = el.scrollTop,
      previousTime = 0,
      nextTick = 0,
      touch = 0;
    const interval = 1000 / 60;
    let height = el.clientHeight;
    let goal = el.scrollHeight - height;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    function stop() {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      previousTime = nextTick = 0;
    }
    function detach() {
      follow.current = false;
      stop();
    }
    function paint(now: number) {
      frame = 0;
      if (!el || !follow.current) return;
      // На быстрых экранах ограничиваем только запись scrollTop. Кадры
      // анимаций идут с частотой экрана, пропущенная запись переносится.
      if (now + 0.5 < nextTick && !reduced.matches) {
        frame = requestAnimationFrame(paint);
        return;
      }
      nextTick = (now - nextTick < interval ? nextTick : now) + interval;
      const top = el.scrollTop;
      const gap = goal - top;
      const dt = previousTime ? Math.max(1, now - previousTime) : 16;
      previousTime = now;
      const step = gap * (1 - Math.exp(-dt / 39));
      const instant = reduced.matches || gap <= 2 || gap > height;
      previous = instant
        ? goal
        : Math.min(goal, Math.round(top + Math.max(1, step)));
      if (previous !== top) el.scrollTop = previous;
      if (previous < goal) frame = requestAnimationFrame(paint);
      else previousTime = nextTick = 0;
    }
    function updateButton(top: number) {
      if (!button) return;
      const hidden = follow.current || goal - top <= 12;
      if (button.hidden !== hidden) button.hidden = hidden;
    }
    function resume() {
      follow.current = true;
      changed();
    }
    // Раскрытие журнала не должно утаскивать его заголовок за верх экрана.
    let restore = 0;
    function inspect(event: MouseEvent) {
      if (
        !(event.target instanceof Element) ||
        !event.target.closest(".traceToggle,.stageTitle,.thought > summary")
      )
        return;
      detach();
      cancelAnimationFrame(restore);
      restore = requestAnimationFrame(() => {
        if (el && el.scrollHeight - el.clientHeight - el.scrollTop <= 12)
          resume();
      });
    }
    function changed() {
      if (!el) return;
      // Геометрию перечитываем после раскладки, когда изменилась высота.
      height = el.clientHeight;
      goal = el.scrollHeight - height;
      updateButton(el.scrollTop);
      if (!frame && follow.current) frame = requestAnimationFrame(paint);
    }
    function moved() {
      if (!el) return;
      const top = el.scrollTop;
      // Увеличение высоты само по себе не означает, что пользователь ушёл вверх.
      if (top < previous - 1 && top < el.scrollHeight - el.clientHeight - 1)
        detach();
      if (
        !follow.current &&
        top > previous &&
        el.scrollHeight - el.clientHeight - top <= 12
      ) {
        follow.current = true;
        changed();
      }
      previous = top;
      updateButton(top);
    }
    function wheel(e: WheelEvent) {
      if (e.deltaY < 0 && el?.scrollTop) detach();
    }
    function start(e: TouchEvent) {
      touch = e.touches[0]?.clientY ?? 0;
    }
    function move(e: TouchEvent) {
      const y = e.touches[0]?.clientY ?? 0;
      if (y > touch && el?.scrollTop) detach();
      touch = y;
    }
    function key(e: KeyboardEvent) {
      if (el?.scrollTop && ["ArrowUp", "PageUp", "Home"].includes(e.key))
        detach();
    }
    if (jump.current) {
      jump.current = false;
      previous = goal;
      el.scrollTop = previous;
    }
    // В редакторе меняется только нижний отступ ленты. При наблюдении
    // за содержимым без отступов последний ответ уходил под капсулу.
    let inset: number | undefined;
    const ro = new ResizeObserver((entries) => {
      const row = entries.find((entry) => entry.target === body);
      if (row) {
        const padding =
          row.borderBoxSize[0].blockSize - row.contentBoxSize[0].blockSize;
        if (
          inset !== undefined &&
          Math.abs(padding - inset) > 0.5 &&
          follow.current
        ) {
          stop();
          previous = Math.max(0, el.scrollHeight - el.clientHeight);
          el.scrollTop = previous;
        }
        inset = padding;
      }
      changed();
    });
    ro.observe(body, { box: "border-box" });
    ro.observe(el);
    el.addEventListener("scroll", moved, { passive: true });
    el.addEventListener("wheel", wheel, { passive: true });
    el.addEventListener("touchstart", start, { passive: true });
    el.addEventListener("touchmove", move, { passive: true });
    el.addEventListener("keydown", key);
    el.addEventListener("click", inspect, true);
    button?.addEventListener("click", resume);
    return () => {
      stop();
      ro.disconnect();
      el.removeEventListener("scroll", moved);
      el.removeEventListener("wheel", wheel);
      el.removeEventListener("touchstart", start);
      el.removeEventListener("touchmove", move);
      cancelAnimationFrame(restore);
      el.removeEventListener("click", inspect, true);
      button?.removeEventListener("click", resume);
      el.removeEventListener("keydown", key);
    };
  }, [leaf, visible]);
  return { scroll, toEnd, jumpButton };
}
