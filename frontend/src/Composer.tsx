import {
  useState,
  useLayoutEffect,
  useImperativeHandle,
  useRef,
  useMemo,
  useDeferredValue,
  type Ref,
} from "react";
import {
  Paperclip,
  AtSign,
  BookOpen,
  Brain,
  ArrowUp,
  Square,
  X,
  FileText,
  Boxes,
  Wrench,
  Bot,
  Sparkles,
  CornerDownLeft,
} from "lucide-react";
import {
  useLang,
  upload,
  warn,
  type FileInfo,
  type State,
  type Row,
} from "./api";
import { Reflection } from "./Brand";
import { Rich, detect, hasFormatting, canDetectCode } from "./Rich";

export interface Draft {
  text: string;
  files: FileInfo[];
  excluded: string[];
}
export interface Editor {
  set: (value?: Partial<Draft>) => void;
  focus: () => void;
  add: (files: FileList) => void;
  append: (text: string) => void;
}
interface Props {
  ref: Ref<Editor>;
  state: State;
  busy: boolean;
  editing?: Row;
  cancelEdit: () => void;
  send: (draft: Draft) => void;
  stop: () => void;
  knowledge: () => void;
  memory: () => void;
}

export function sources(row: Row) {
  return row.events.find((e) => e.type === "context")?.excluded ?? [];
}

export function getTargets({ settings: s, skills }: State) {
  return [
    ...Object.keys(skills)
      .filter((id) => !skills[id].error)
      .map((id) => ({ id, kind: "skill" as const })),
    ...s.agents
      .filter((a) => a.enabled)
      .map((a) => ({ id: a.id, kind: "agent" as const })),
    ...s.plugins.map((id) => ({ id, kind: "python" as const })),
    ...s.servers
      .filter((x) => x.enabled)
      .flatMap((x) =>
        x.allowed.map((name) => ({
          id: x.id + ":" + name,
          kind: "mcp" as const,
        })),
      ),
  ];
}
export function selectedTargets(
  text: string,
  targets: ReturnType<typeof getTargets>,
) {
  const words = new Set(text.split(/\s+/));
  return targets.filter((x) => words.has("@" + x.id));
}

const icons = { skill: Sparkles, agent: Bot, mcp: Boxes, python: Wrench };

export function Composer({
  ref,
  state,
  busy,
  editing,
  cancelEdit,
  send,
  stop,
  knowledge,
  memory,
}: Props) {
  const t = useLang(),
    cfg = state.settings;
  const input = useRef<HTMLTextAreaElement>(null),
    file = useRef<HTMLInputElement>(null);
  const [text, draft] = useState(""),
    [files, attach] = useState<FileInfo[]>([]),
    [excluded, exclude] = useState<string[]>([]);
  const [caret, position] = useState(0),
    [index, select] = useState(0),
    [show, popup] = useState(false);
  const [loading, working] = useState(false);
  const version = useRef(0),
    selection = useRef<number | null>(null);
  const options = useMemo(() => getTargets(state), [state]);
  const chips = useMemo(() => selectedTargets(text, options), [text, options]);
  const kb = cfg.rag ? state.kb.filter((k) => !excluded.includes(k.id)) : [];
  const preview = useDeferredValue(text);
  const labels = {
    skill: t("Навык", "Skill"),
    agent: t("Агент", "Agent"),
    mcp: "MCP",
    python: "Python",
  };
  const match = show && text.slice(0, caret).match(/(?:^|\s)@([^\s@]*)$/);
  const query = match ? match[1].toLowerCase() : "";
  const choices = match
    ? options.filter((x) => x.id.toLowerCase().includes(query))
    : [];
  const active = index < choices.length ? index : 0;
  const canSend = !!text.trim() && !loading;
  const menu = useRef<HTMLDivElement>(null);
  const focus = () => input.current?.focus({ preventScroll: true });

  // Высота нужна и при отключённых анимациях. Пишем её только в соседнюю
  // панель, чтобы размер самого редактора не зависел от наблюдателя.
  useLayoutEffect(() => {
    const dock = input.current?.parentElement;
    const pane = dock?.previousElementSibling;
    if (!dock || !(pane instanceof HTMLElement)) return;
    const resize = new ResizeObserver(([entry]) => {
      const height = entry.borderBoxSize[0].blockSize;
      pane.style.setProperty("--dock-height", height + "px");
    });
    resize.observe(dock, { box: "border-box" });
    return () => resize.disconnect();
  }, []);

  // Положение курсора меняем только при явной вставке, не при рендере предпросмотра.
  useLayoutEffect(() => {
    const el = input.current!;
    if (!CSS.supports("field-sizing", "content")) {
      el.style.height = "auto";
      el.style.height = el.scrollHeight + "px";
    }
    if (selection.current !== null) {
      el.setSelectionRange(selection.current, selection.current);
      selection.current = null;
    }
  }, [text]);
  useLayoutEffect(() => {
    menu.current
      ?.querySelector('[aria-selected="true"]')
      ?.scrollIntoView({ block: "nearest" });
  }, [active, query, choices.length]);
  function set(value: Partial<Draft> = {}) {
    selection.current = null;
    version.current++;
    working(false);
    draft(value.text ?? "");
    attach(value.files ?? []);
    exclude(value.excluded ?? []);
    position(value.text?.length ?? 0);
    popup(false);
    focus();
  }
  async function add(items: FileList) {
    if (loading) return;
    const generation = version.current;
    working(true);
    try {
      for (const blob of Array.from(items).slice(0, 8 - files.length)) {
        const item = await upload(blob, "chat");
        if (generation !== version.current) return;
        attach((old) => [...old, item]);
      }
    } catch (error) {
      warn(error);
    } finally {
      if (generation === version.current) working(false);
    }
  }
  useImperativeHandle(ref, () => ({
    set,
    add,
    focus,
    append: (value: string) =>
      insert(
        (text && !/\s$/.test(text) ? " " : "") + value,
        text.length,
        text.length,
      ),
  }));
  function insert(value: string, start: number, end: number, open = false) {
    const next = text.slice(0, start) + value + text.slice(end);
    if (next.length > 60000) {
      warn(
        t(
          "Лимит сообщения — 60 000 символов",
          "Message limit is 60,000 characters",
        ),
      );
      return;
    }
    const pos = start + value.length;
    focus();
    if (next === text) input.current?.setSelectionRange(pos, pos);
    else selection.current = pos;
    draft(next);
    position(pos);
    select(0);
    popup(open);
  }
  function accept(id: string) {
    // Замена в середине сообщения не затрагивает последующий текст.
    const rest = text.slice(caret);
    const suffix = rest.match(/^[\p{L}\p{N}_.:-]+/u)?.[0] ?? "";
    const end =
      caret +
      (options.some(
        (x) => x.id.toLowerCase() === (query + suffix).toLowerCase(),
      )
        ? suffix.length
        : 0);
    insert(
      "@" + id + " ",
      caret - query.length - 1,
      end + (text[end] === " " ? 1 : 0),
    );
  }
  function remove(id: string) {
    const next = text
      .split(/(\s+)/)
      .filter((x) => x !== "@" + id)
      .join("")
      .replace(/^ /, "");
    draft(next);
    popup(false);
    focus();
  }
  const submit = () => {
    if (canSend && !busy) {
      popup(false);
      send({ text, files, excluded: cfg.rag ? excluded : [] });
    }
  };
  const action = busy ? t("Остановить", "Stop") : t("Отправить", "Send");
  return (
    <div className="composer shell">
      <Reflection />
      {(editing ||
        files.length > 0 ||
        chips.length > 0 ||
        kb.length > 0 ||
        loading ||
        (excluded.length > 0 && cfg.rag)) && (
        <div className="contextRow">
          {editing && (
            <button
              className="tag"
              onClick={() => {
                cancelEdit();
                set();
              }}
            >
              {t("Новая ветка", "New branch")}
              <X />
            </button>
          )}
          {chips.map(({ id, kind }) => {
            const Icon = icons[kind];
            return (
              <button
                key={kind + id}
                className="tag linked"
                onClick={() => remove(id)}
                title={t("Убрать ", "Remove ") + "@" + id}
              >
                <Icon />
                <span>@{id}</span>
                <X />
              </button>
            );
          })}
          {files.map((f) => (
            <button
              key={f.id}
              className="tag"
              onClick={() => attach(files.filter((x) => x !== f))}
              title={t("Убрать ", "Remove ") + f.name}
            >
              {f.mime.startsWith("image/") ? (
                <img src={"/api/files/" + f.id} alt="" />
              ) : (
                <FileText />
              )}
              <span>{f.name}</span>
              <X />
            </button>
          ))}
          {kb.map((k) => (
            <button
              key={k.id}
              className="tag"
              title={
                t("Исключить из запроса · ", "Exclude from request · ") + k.name
              }
              onClick={() => exclude((ids) => [...ids, k.id])}
            >
              <BookOpen />
              <span>{k.name}</span>
              <X />
            </button>
          ))}
          {cfg.rag && excluded.length > 0 && (
            <button className="restore" onClick={() => exclude([])}>
              {t("Вернуть источники", "Restore sources")}
            </button>
          )}
          {loading && <small>{t("Загрузка…", "Uploading…")}</small>}
        </div>
      )}
      {text && hasFormatting(preview) && (
        <div className="preview">
          <Rich text={preview} />
        </div>
      )}
      {choices.length > 0 && (
        <div
          className="menu glass mentions"
          id="targets"
          role="listbox"
          aria-label={t("Контекст", "Context")}
          ref={menu}
        >
          {choices.map(({ id, kind }, i) => {
            const Icon = icons[kind];
            return (
              <button
                id={"target-" + i}
                key={kind + id}
                role="option"
                aria-selected={active === i}
                tabIndex={-1}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => accept(id)}
              >
                <Icon />
                <strong>@{id}</strong>
                <small className="end">{labels[kind]}</small>
                {active === i && <CornerDownLeft />}
              </button>
            );
          })}
        </div>
      )}
      <textarea
        ref={input}
        rows={1}
        placeholder={t("Напишите сообщение…", "Message DUSHESS-AI…")}
        aria-label={t("Сообщение", "Message")}
        aria-autocomplete="list"
        aria-controls={choices.length ? "targets" : undefined}
        aria-activedescendant={choices.length ? "target-" + active : undefined}
        maxLength={60000}
        value={text}
        onChange={(e) => {
          draft(e.target.value);
          position(e.target.selectionStart);
          select(0);
          popup(true);
        }}
        onClick={(e) => {
          position(e.currentTarget.selectionStart);
          popup(true);
        }}
        onSelect={(e) => position(e.currentTarget.selectionStart)}
        onBlur={(e) => {
          if (!menu.current?.contains(e.relatedTarget)) popup(false);
        }}
        onPaste={(e) => {
          if (e.clipboardData.files.length) {
            e.preventDefault();
            add(e.clipboardData.files);
            return;
          }
          const s = e.clipboardData.getData("text/plain");
          if (!s.includes("\n") || !canDetectCode(s) || hasFormatting(text))
            return;
          const h = detect(s);
          if (h?.language && h.relevance > 3) {
            e.preventDefault();
            const b = String.fromCharCode(96).repeat(3);
            insert(
              "\n" + b + h.language + "\n" + s + "\n" + b + "\n",
              e.currentTarget.selectionStart,
              e.currentTarget.selectionEnd,
            );
          }
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (choices.length && !e.shiftKey) {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              popup(false);
              return;
            }
            if (e.key === "ArrowUp" || e.key === "ArrowDown") {
              e.preventDefault();
              select(
                (active + choices.length + (e.key === "ArrowDown" ? 1 : -1)) %
                  choices.length,
              );
              return;
            }
            if (e.key === "Enter" || e.key === "Tab") {
              e.preventDefault();
              accept(choices[active].id);
              return;
            }
          }
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
      />
      <div className="row composeTools">
        <input
          hidden
          type="file"
          ref={file}
          multiple
          onChange={(e) => {
            if (e.target.files) add(e.target.files);
            e.target.value = "";
          }}
        />
        <button
          disabled={loading || files.length >= 8}
          title={t("Прикрепить файл", "Attach file")}
          onClick={() => file.current?.click()}
        >
          <Paperclip />
        </button>
        <button
          title={t("Агенты и навыки", "Agents and skills")}
          onClick={() => {
            const el = input.current!;
            insert(
              el.selectionStart && !/\s/.test(text[el.selectionStart - 1])
                ? " @"
                : "@",
              el.selectionStart,
              el.selectionEnd,
              true,
            );
          }}
        >
          <AtSign />
        </button>
        <button
          className={cfg.rag ? "active" : ""}
          title={t("База знаний", "Knowledge base")}
          onClick={knowledge}
        >
          <BookOpen />
        </button>
        <button
          className="end memory"
          aria-pressed={cfg.memory}
          title={t("Использовать память", "Use memory")}
          onClick={memory}
        >
          <Brain />
          <span>
            {cfg.memory ? t("Память", "Memory") : t("Без памяти", "Memory off")}
          </span>
          {cfg.memory && <i className="dot" />}
        </button>
        <button
          className={"send" + (busy || canSend ? " ready" : "")}
          disabled={!busy && !canSend}
          title={action}
          aria-label={action}
          onClick={busy ? stop : submit}
        >
          {busy ? <Square /> : <ArrowUp />}
        </button>
      </div>
    </div>
  );
}
