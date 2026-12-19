import {
  createElement,
  Fragment,
  Children,
  memo,
  useLayoutEffect,
  useRef,
  type ReactNode,
} from "react";
import type { Components } from "react-markdown";

interface Tail {
  value: string;
  cuts: number[];
}
const initial: Tail = { value: "", cuts: [] };

// Только последние несколько порций имеют собственные узлы. Когда порция
// переходит в начало строки, браузер уже завершил её анимацию.
const Reveal = memo(function Reveal({ text }: { text: string }) {
  const previous = useRef(initial);
  const { value, cuts } = previous.current;
  const ends = text.startsWith(value)
    ? [...cuts.slice(-7), text.length]
    : [text.length];
  useLayoutEffect(() => {
    previous.current = { value: text, cuts: ends };
  }, [text, ends]);
  const base = ends.length === 8 ? ends[0] : 0;
  return (
    <>
      {text.slice(0, base)}
      {ends.map((end, i) => {
        const start = ends[i - 1] ?? 0;
        if (end <= base) return null;
        const piece = text.slice(start, end);
        if (!piece.trim()) return piece;
        // Пробелы вне анимируемого слова сохраняют переносы с обеих сторон.
        const word = piece.trim();
        if (word.length <= 40 && !/\s/.test(word)) {
          const offset = piece.indexOf(word);
          return (
            <Fragment key={start}>
              {piece.slice(0, offset)}
              <span className="emerge atom">{word}</span>
              {piece.slice(offset + word.length)}
            </Fragment>
          );
        }
        return (
          <span key={start} className="emerge">
            {piece}
          </span>
        );
      })}
    </>
  );
});

export function revealComponents(base: Components): Components {
  const tags = [
    "p",
    "em",
    "strong",
    "del",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "td",
    "th",
  ];
  const animated = Object.fromEntries(
    tags.map((tag) => [
      tag,
      function AnimatedText({
        node: _node,
        children,
        ...rest
      }: {
        node?: unknown;
        children?: ReactNode;
      }) {
        return createElement(
          tag,
          rest,
          Children.map(children, (child) =>
            typeof child === "string" && child.trim() ? (
              <Reveal text={child} />
            ) : (
              child
            ),
          ),
        );
      },
    ]),
  );
  return { ...base, ...animated };
}

// Ставим курсор на последний видимый фрагмент, включая списки и код.
// Геометрия текста не измеряется, положение определяет строчная вёрстка.
export function useTip(live: boolean, text: string) {
  const host = useRef<HTMLDivElement>(null);
  const tip = useRef<Element | null>(null);
  useLayoutEffect(() => {
    function move(node: Element | null) {
      if (tip.current === node) return;
      tip.current?.removeAttribute("data-tip");
      node?.setAttribute("data-tip", "");
      tip.current = node;
    }
    if (!live || !host.current || !text.trim()) return move(null);
    let node: Element = host.current;
    while (node.lastChild) {
      let last: ChildNode | null = node.lastChild;
      while (last?.nodeType === Node.TEXT_NODE && !last.textContent?.trim())
        last = last.previousSibling;
      if (!last || !(last instanceof Element)) break;
      if (last.matches("details:not([open])")) return move(null);
      // Привязка к абзацу сохраняет фазу пульсации при добавлении слов.
      if (last.matches(".emerge,.katex,.katex-display,br,hr,svg")) break;
      node = last;
      if (node.matches("code,pre")) break;
    }
    move(node);
  }, [text, live]);
  return host;
}
