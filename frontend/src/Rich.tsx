import { revealComponents, useTip } from "./Reveal";
import {
  useLayoutEffect,
  useMemo,
  useEffect,
  useRef,
  useState,
  memo,
  type ReactNode,
} from "react";
import Markdown, { type Components } from "react-markdown";
import gfm from "remark-gfm";
import math from "remark-math";
import katex from "rehype-katex";
import "katex/dist/katex.min.css";
import hljs from "highlight.js/lib/common";
import "highlight.js/styles/github-dark.css";
import Anser from "anser";
import { Copy, Check, ChevronRight, Orbit } from "lucide-react";
import { useLang, warn } from "./api";
import type { Terminal } from "@xterm/xterm";

export function CopyBtn({ text }: { text: string }) {
  const t = useLang(),
    [ok, set] = useState(false);
  return (
    <button
      title={t("Скопировать", "Copy")}
      onClick={() =>
        navigator.clipboard
          .writeText(text)
          .then(() => {
            set(true);
            setTimeout(() => set(false), 1300);
          })
          .catch(warn)
      }
    >
      {ok ? <Check /> : <Copy />}
    </button>
  );
}
const normalize = (s: string) =>
  s.replace(/\x9b/g, "\x1b[").replace(/\\(?:033|x1b|u001b|e)(?=\[)/gi, "\x1b");
const ansiPattern = /[\x1b\x9b]|\\(?:033|x1b|u001b|e)(?=\[)/i;

export function canDetectCode(text: string) {
  return !ansiPattern.test(text) && !/(?:\x60{3}|~{3})/.test(text);
}

export function hasFormatting(text: string) {
  return (
    ansiPattern.test(text) ||
    /^(?: {0,3}(?:[#>]|[-*+]\s|\d+[.)]\s|~~~|\|?\s*:?-{3,}\s*\|))|\x60|\*\*|~~|__|(?:^|\s)_[^_\n]+_|\*[^*\n]+\*|\]\(|\$\$|\$[^$\n]+\$|<think>/im.test(
      text,
    )
  );
}

const AnsiRun = memo(function AnsiRun({ text }: { text: string }) {
  // Управление терминалом и незаконченные коды не выводим как текст.
  const clean = normalize(text)
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)/g, "")
    .replace(/\x1b\[[\d;?]*[@-~]/g, (m) => (m.endsWith("m") ? m : ""))
    .replace(/\x1b(?:\[[\d;?]*)?$/, "");
  return (
    <>
      {Anser.ansiToJson(clean, { remove_empty: true }).map((v, i) => {
        const d = v.decorations || [];
        return (
          <span
            key={i}
            style={{
              color: v.fg ? "rgb(" + v.fg + ")" : undefined,
              backgroundColor: v.bg ? "rgb(" + v.bg + ")" : undefined,
              opacity: d.includes("dim") ? 0.55 : 1,
              fontWeight: d.includes("bold") ? 700 : undefined,
              fontStyle: d.includes("italic") ? "italic" : undefined,
              textDecoration: d.includes("underline") ? "underline" : undefined,
            }}
          >
            {v.content}
          </span>
        );
      })}
    </>
  );
});

// Завершённые участки хранятся в компонентах с постоянными ключами.
// Разделяем только по полному сбросу SGR, сохраняя цвет между строками.
export const Ansi = memo(function Ansi({ text }: { text: string }) {
  const ref = useRef<Blocks>(empty);
  const old = text.startsWith(ref.current.text) ? ref.current : empty;
  const parts = old.parts.slice();
  let offset = old.offset;
  const reset = /(?:(?:\x1b|\\(?:033|x1b|u001b|e))\[|\x9b)0?m/gi;
  reset.lastIndex = offset;
  while (reset.exec(text)) {
    parts.push(text.slice(offset, reset.lastIndex));
    offset = reset.lastIndex;
  }
  useLayoutEffect(() => {
    ref.current = { text, parts, offset };
  }, [text, parts, offset]);
  return (
    <>
      {[...parts, text.slice(offset)].map((part, i) =>
        part ? <AnsiRun key={i} text={part} /> : null,
      )}
    </>
  );
});
export function Console({ lines }: { lines: string[] }) {
  const host = useRef<HTMLDivElement>(null),
    term = useRef<Terminal | null>(null),
    old = useRef("");
  useEffect(() => {
    let dispose = () => {};
    let alive = true;
    Promise.all([
      import("@xterm/xterm"),
      import("@xterm/addon-fit"),
      import("@xterm/xterm/css/xterm.css"),
    ]).then(([{ Terminal }, { FitAddon }]) => {
      if (!alive) return;
      const x = new Terminal({
        disableStdin: true,
        convertEol: true,
        fontSize: 12,
        allowTransparency: true,
        theme: { background: "#00000000", foreground: "#dfdcff" },
        cursorInactiveStyle: "none",
        scrollback: 2000,
      });
      term.current = x;
      const fit = new FitAddon();
      x.loadAddon(fit);
      x.open(host.current!);
      const ro = new ResizeObserver(() => {
        if (host.current?.clientWidth) fit.fit();
      });
      ro.observe(host.current!);
      x.write(old.current);
      dispose = () => {
        ro.disconnect();
        x.dispose();
        old.current = "";
        term.current = null;
      };
    });
    return () => {
      alive = false;
      dispose();
    };
  }, []);
  useEffect(() => {
    const next = normalize(lines.join("\r\n"));
    if (!next.startsWith(old.current)) {
      term.current?.reset();
      old.current = "";
    }
    term.current?.write(next.slice(old.current.length));
    old.current = next;
  }, [lines]);
  return <div ref={host} className="console" />;
}
export function detect(s: string) {
  return s.length < 40000
    ? hljs.highlightAuto(s, [
        "python",
        "javascript",
        "typescript",
        "css",
        "json",
        "xml",
        "java",
        "sql",
        "bash",
        "cpp",
        "go",
        "rust",
      ])
    : null;
}
const Highlight = memo(function Highlight({ html }: { html: string }) {
  return <code dangerouslySetInnerHTML={{ __html: html }} />;
});

const Code = memo(function Code({
  text,
  lang,
  incomplete = false,
}: {
  text: string;
  lang: string;
  incomplete?: boolean;
}) {
  const ansi = ansiPattern.test(text);
  // Пока блок растёт, подсвечиваем крупные порции. Последние символы
  // видны сразу. Для блока без языка полный перебор нужен только в конце.
  let length =
    incomplete && text.length > 1024
      ? 1024 * Math.floor(text.length / 1024)
      : text.length;
  // Не разрываем пару UTF-16 между цветным и обычным фрагментом.
  if (length < text.length && /[\uD800-\uDBFF]/.test(text[length - 1]))
    length--;
  const prefix = ansi || text.length > 60000 ? "" : text.slice(0, length);
  const h = useMemo(() => {
    if (!prefix) return null;
    if (hljs.getLanguage(lang))
      return hljs.highlight(prefix, { language: lang });
    return incomplete ? null : detect(prefix);
  }, [prefix, lang, incomplete]);
  return (
    <div className="code">
      <div className="row">
        {lang || h?.language || "text"}
        <CopyBtn text={text} />
      </div>
      <pre>
        {ansi ? (
          <Ansi text={text} />
        ) : h ? (
          <>
            <Highlight html={h.value} />
            {text.slice(length)}
          </>
        ) : (
          text
        )}
      </pre>
    </div>
  );
});
function flatten(n: ReactNode): string {
  return Array.isArray(n)
    ? n.map(flatten).join("")
    : typeof n === "object" && n && "props" in n
      ? flatten((n.props as { children: ReactNode }).children)
      : String(n ?? "");
}
const components: Components = {
  img: ({ alt }) => <span>{alt}</span>,
  a: ({ href, children }) => {
    // Относительные пути из текста модели не должны открывать локальный API.
    if (!href) return <>{children}</>;
    if (href.startsWith("#")) return <a href={href}>{children}</a>;
    let url: URL;
    try {
      url = new URL(href, location.href);
      if (
        !["http:", "https:"].includes(url.protocol) ||
        url.username ||
        url.password ||
        (url.origin === location.origin
          ? /^\/api(?:\/|$)/i.test(decodeURIComponent(url.pathname))
          : !/^https?:\/\/[^/\\]/i.test(href))
      )
        return <>{children}</>;
    } catch {
      return <>{children}</>;
    }
    return (
      <a
        href={url.origin === location.origin ? href : url.href}
        title={url.host}
        target="_blank"
        rel="noopener noreferrer"
      >
        {children}
      </a>
    );
  },
  table: ({ children }) => (
    <div className="table">
      <table>{children}</table>
    </div>
  ),
  pre: ({ children }) => {
    const el = children as { props?: { className?: string } };
    return (
      <Code
        text={flatten(children).replace(/\n$/, "")}
        lang={el?.props?.className?.split("language-")[1] || ""}
      />
    );
  },
};
const streamingComponents = revealComponents(components);
const MarkdownBlock = memo(function MarkdownBlock({
  body,
  animate,
}: {
  body: string;
  animate: boolean;
}) {
  return (
    <Markdown
      remarkPlugins={[gfm, math]}
      rehypePlugins={[
        [katex, { trust: false, strict: false, throwOnError: false }],
      ]}
      components={animate ? streamingComponents : components}
    >
      {body}
    </Markdown>
  );
});

type Blocks = { text: string; offset: number; parts: string[] };
const empty: Blocks = { text: "", offset: 0, parts: [] };

// Повторно просматриваем только незавершённый хвост. Пустая строка внутри
// кода, формулы или вложенного списка не завершает сам блок.
function scan(body: string, previous: Blocks): Blocks {
  const cache = body.startsWith(previous.text) ? previous : empty;
  let offset = cache.offset;
  const parts = cache.parts.slice();
  let fence = "",
    math = false,
    list = false;
  const lines = /([^\n]*)\n/g;
  lines.lastIndex = offset;
  let m: RegExpExecArray | null;
  while ((m = lines.exec(body))) {
    const line = m[1].trimEnd();
    if (fence) {
      if (
        line.trimStart().startsWith(fence) &&
        line.trim().split(fence[0]).join("") === ""
      )
        fence = "";
      continue;
    }
    if (!math) {
      const code = /^ {0,3}(\x60{3,}|~{3,})/.exec(line);
      if (code) {
        fence = code[1];
        continue;
      }
    }
    if (/^ {0,3}\$\$\s*$/.test(line)) math = !math;
    if (math) continue;
    if (/^ {0,3}(?:[-+*]|\d+[.)])\s+/.test(line)) list = true;
    if (line || lines.lastIndex === body.length) continue;
    if (list) {
      const next = body.slice(lines.lastIndex, lines.lastIndex + 24);
      if (/^(?:\s|[-+*]|\d)/.test(next)) continue;
    }
    const part = body.slice(offset, m.index).trimEnd();
    if (part) parts.push(part);
    offset = lines.lastIndex;
    list = false;
  }
  return { text: body, parts, offset };
}

const Block = memo(function Block({
  body,
  live,
  animate,
}: {
  body: string;
  live: boolean;
  animate: boolean;
}) {
  const ref = useRef<Blocks>(empty);
  const ansi = ansiPattern.test(body) && !/^(?:~~~|\x60{3})/m.test(body);
  // Если есть ссылки по меткам, сноски или отступы с продолжением кода,
  // обрабатываем весь документ при завершении. Для обычного текста и кода
  // сохраняем готовые узлы, включая выделение текста и состояние кнопок.
  const reuse =
    !live && ref.current.offset > 0 && !/^(?: {0,3}\[| {4}|\t)/m.test(body);
  const parsed = !ansi && (live || reuse) ? scan(body, ref.current) : empty;
  useLayoutEffect(() => {
    ref.current = parsed;
  }, [parsed]);
  if (ansi)
    return (
      <pre>
        <Ansi text={body} />
      </pre>
    );
  const rest = body.slice(parsed.offset);
  const tail = live || parsed.offset ? rest.trimEnd() : rest;
  // Простой открытый блок без отступов не требует полного прохода
  // Markdown на каждую порцию. Списки, цитаты, закрывающую строку
  // и окончательную разметку по-прежнему разбирает общий обработчик.
  const fence = live && /^(\x60{3}|~{3})([\w+-]*)[ \t]*\r?\n/.exec(tail);
  const raw = fence ? rest.slice(fence[0].length) : "";
  const pending = fence && !/^ {0,3}(?:\x60{3,}|~{3,})[ \t]*\r?$/m.test(raw);
  return (
    <>
      {[...parsed.parts, tail].map((part, i) =>
        pending && i === parsed.parts.length ? (
          <Code
            key={i}
            text={raw.replace(/\r?\n$/, "")}
            lang={fence[2]}
            incomplete
          />
        ) : part ? (
          <MarkdownBlock key={i} body={part} animate={animate} />
        ) : null,
      )}
    </>
  );
});
function Thought({
  text,
  active,
  animate,
}: {
  text: string;
  active: boolean;
  animate: boolean;
}) {
  const t = useLang();
  const [open, setOpen] = useState(false);
  const tip = useTip(active && open, text);
  return (
    <details
      className={"thought" + (active ? " thinking" : "")}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>
        <Orbit />
        {active
          ? t("Размышляет…", "Thinking…")
          : t("Размышление модели", "Model reasoning")}
        <ChevronRight />
      </summary>
      {open && (
        <div className="thoughtText" ref={tip}>
          <Block body={text} live={active} animate={animate} />
        </div>
      )}
    </details>
  );
}

export const Rich = memo(function Rich({
  text,
  live = false,
  animate = false,
}: {
  text: string;
  live?: boolean;
  animate?: boolean;
}) {
  const parts = text.split(/(<think>[\s\S]*?(?:<\/think>|$))/i);
  const thinking = parts.length > 1 && !parts.at(-1)?.trim();
  const tip = useTip(live && !thinking, text);
  return (
    <div className="rich" ref={tip}>
      {parts.map((part, i) =>
        i % 2 ? (
          <Thought
            key={i}
            text={part.replace(/<\/?think>/gi, "")}
            animate={animate}
            active={live && !/<\/think>$/i.test(part)}
          />
        ) : (
          <Block
            key={i}
            body={part}
            live={live && i === parts.length - 1}
            animate={animate}
          />
        ),
      )}
    </div>
  );
});
