import { useState, type RefObject } from "react";
import {
  ArrowLeft,
  BookOpen,
  Boxes,
  Bot,
  Brain,
  ChevronDown,
  Code2,
  Database,
  FileText,
  GraduationCap,
  ListFilter,
  Network,
  Plus,
  Search,
  Settings,
  Sparkles,
  X,
  Wrench,
  Calculator,
  CircleHelp,
} from "lucide-react";
import {
  api,
  type Health,
  type State,
  type Row,
  type Provider,
  useLang,
  warn,
} from "./api";
import { getTargets, type Editor } from "./Composer";

export interface StudioProps {
  state: State;
  refresh: () => Promise<void>;
  close: () => void;
  open: (id: string, index?: number) => void;
  notice: string;
  path: Row[];
  busy: boolean;
  provider: Provider;
  select: (id: string) => void;
  health?: Health;
  covered: boolean;
  editor: RefObject<Editor | null>;
  newChat: () => Promise<void>;
}

const toolTabs = { agent: 0, skill: 1, mcp: 2, python: 3 };
const symbols = { agent: Bot, skill: Sparkles, mcp: Network, python: Code2 };

export default function StudioChat({
  state,
  editor,
  provider,
  path,
  open,
  close,
  back,
  newChat,
  refresh,
  busy,
  notice,
  covered,
}: StudioProps & { back: (file?: string) => void }) {
  const t = useLang();
  const [query, search] = useState(""),
    [expanded, toggle] = useState(
      !window.matchMedia("(max-width: 1000px)").matches,
    ),
    [pending, wait] = useState(false);
  const targets = getTargets(state);
  const s = state.settings;
  const match = (name: string) =>
    name.toLowerCase().includes(query.trim().toLowerCase());
  const groups = {
    agent: t("Агенты", "Agents"),
    skill: t("Навыки", "Skills"),
    python: "Python",
    mcp: "MCP",
  };
  const append = (x: string) => {
    if (window.matchMedia("(max-width:1000px)").matches) toggle(false);
    editor.current?.append(x);
  };
  const pairs = path
    .filter((r) => r.status === "done" && r.answer.trim() && r.vote !== -1)
    .map((r) => ({ question: r.question, answer: r.correction || r.answer }));
  const save = async () => {
    wait(true);
    try {
      const data = await api<{ name: string }>("studio/dataset", {
        pairs,
        prefer_last: true,
      });
      await refresh();
      back(data.name);
    } catch (e) {
      warn(e);
    } finally {
      wait(false);
    }
  };
  const actions = [
    { icon: Calculator, name: t("Вычисления", "Calculator"), value: "/calc " },
    {
      icon: Search,
      name: t("Поиск по документам", "Document search"),
      value: "/find ",
    },
    {
      icon: Brain,
      name: t("Запомнить факт", "Remember a fact"),
      value: t("Запомни: проект = ", "Remember: project = "),
    },
    {
      icon: BookOpen,
      name: t("База знаний", "Knowledge base"),
      panel: "settings",
    },
    { icon: FileText, name: "Agent.md", panel: "agents", index: 4 },
    { icon: Boxes, name: t("Модели и API", "Models & API"), panel: "models" },
    { icon: Settings, name: t("Настройки", "Settings"), panel: "settings" },
  ];
  return (
    <>
      <section
        className={"glass labTools" + (expanded ? " wide" : "")}
        aria-label={t("Возможности ИИ-чата", "AI chat tools")}
      >
        <div className="row">
          <button
            title={t("К обучению", "Back to training")}
            onClick={() => back()}
          >
            <ArrowLeft />
          </button>
          <button
            className="labToolsToggle"
            aria-expanded={expanded}
            onClick={() => toggle(!expanded)}
          >
            <Wrench />
            {t("ИИ-чат", "AI chat")}
            <ChevronDown />
          </button>
          <button
            className="end"
            title={t("Закрыть студию", "Close studio")}
            onClick={close}
          >
            <X />
          </button>
        </div>
        {expanded && (
          <>
            <div className="studioInset stack">
              <strong>{provider.model || provider.name}</strong>
              {state.profiles?.[provider.id] && (
                <small className="activeProfile">
                  <GraduationCap />
                  {t(
                    "Активен учебный профиль",
                    "Training profile active",
                  )} · {state.profiles[provider.id].file}
                </small>
              )}
              <small>
                {t(
                  "Здесь работает основной чат. Выбери инструмент, допиши задание и отправь сообщение.",
                  "This is the main chat. Pick a tool, complete the prompt and send it.",
                )}
              </small>
              <div className="row">
                <button disabled={busy} onClick={newChat}>
                  <Plus />
                  {t("Новый диалог", "New conversation")}
                </button>
                <button onClick={() => open("models")}>
                  <Boxes />
                  {t("Модели", "Models")}
                </button>
              </div>
            </div>
            <label className="search">
              <ListFilter />
              <input
                value={query}
                onChange={(e) => search(e.target.value)}
                placeholder={t("Найти инструмент", "Search tools")}
              />
            </label>
            <div className="labToolList">
              {actions
                .filter((x) => match(x.name + " " + (x.value || "")))
                .map((x) => (
                  <button
                    key={x.name}
                    onClick={() =>
                      x.panel ? open(x.panel, x.index) : append(x.value!)
                    }
                  >
                    <x.icon />
                    {x.name}
                  </button>
                ))}
              {(Object.keys(groups) as (keyof typeof groups)[]).map((k) => {
                const list = targets.filter(
                  (x) => x.kind === k && match(x.id + " " + groups[k]),
                );
                const Icon = symbols[k];
                if (!list.length && query && !match(groups[k])) return null;
                return (
                  <div key={k}>
                    <button
                      className="toolGroup"
                      onClick={() => open("agents", toolTabs[k])}
                    >
                      <Icon />
                      {groups[k]} · {list.length}
                      <Settings className="end" />
                    </button>
                    {list.map((x) => {
                      const description =
                        s.agents.find((a) => a.id === x.id)?.persona ||
                        state.skills[x.id]?.instructions ||
                        state.plugins[x.id]?.description;
                      const schema = state.plugins[x.id]?.schema;
                      return (
                        <div className="toolOption" key={x.id}>
                          <button
                            onClick={() => append("@" + x.id + " ")}
                            title={description}
                          >
                            <Plus />@{x.id}
                          </button>
                          {(description || !!schema) && (
                            <details>
                              <summary
                                aria-label={t("Описание", "Description")}
                              >
                                <CircleHelp />
                              </summary>
                              <small>{description}</small>
                              {!!schema && (
                                <pre>{JSON.stringify(schema, null, 2)}</pre>
                              )}
                            </details>
                          )}
                        </div>
                      );
                    })}
                    {!list.length && (
                      <small>
                        {t(
                          "Подключить в настройках агентов",
                          "Enable in agent settings",
                        )}
                      </small>
                    )}
                  </div>
                );
              })}
              <details>
                <summary>{t("Как использовать чат", "Using the chat")}</summary>
                <small>
                  {t(
                    "Добавляй файлы скрепкой или перетаскиванием. Через @ можно объединять агентов и навыки. Для функций добавляй аргументы JSON. Под ответом доступны повтор, оценка и исправление. В меню ⋯ можно выгрузить чат.",
                    "Attach files or drop them into chat. Combine agents and skills with @. Provide JSON arguments for tools. Retry, rate and correct replies below each answer. Export via ⋯.",
                  )}
                </small>
              </details>
            </div>
            <div className="studioInset stack">
              <div className="row">
                <GraduationCap />
                {t("Диалог для обучения", "Conversation for training")}
              </div>
              <small>
                {t(
                  "Текущая ветка, без отклонённых ответов и вложений. Для повторов сохраняется последний ответ.",
                  "Current branch without rejected answers or attachments. Repeated questions keep the last answer.",
                )}
              </small>
              <button
                className="primary"
                disabled={
                  busy || pending || !pairs.length || pairs.length > 500
                }
                onClick={save}
              >
                <Database />
                {t("Создать датасет", "Create dataset")} · {pairs.length}
              </button>
              {pairs.length > 500 && (
                <small>
                  {t("До 500 пар за раз.", "Up to 500 pairs at once.")}
                </small>
              )}
            </div>
          </>
        )}
      </section>
      {notice && !covered && <div className="notice glass">{notice}</div>}
    </>
  );
}
