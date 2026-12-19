import { Message, Generating } from "./Message";
import { useFollow, useHandler, liveRow, type LiveRow } from "./live";
import {
  useCallback,
  useMemo,
  useEffect,
  useRef,
  useState,
  lazy,
  Suspense,
} from "react";
import { createRoot } from "react-dom/client";
import { AnimatePresence, motion, MotionConfig } from "motion/react";
import {
  PanelLeft,
  SquarePen,
  Search,
  MessageSquare,
  Boxes,
  SlidersHorizontal,
  Settings,
  ChevronDown,
  ArrowDown,
  Plus,
  Trash2,
  X,
  Calculator,
  Brain,
  Languages,
  Download,
  Upload,
  MoreHorizontal,
  Cpu,
  Check,
  Network,
  GraduationCap,
} from "lucide-react";
import {
  api,
  Locale,
  warn,
  stream,
  asMD,
  download,
  importRows,
  size,
  type Health,
  type State,
  type Row,
  type Settings as Config,
} from "./api";
import {
  Composer,
  getTargets,
  selectedTargets,
  sources,
  type Draft,
  type Editor,
} from "./Composer";
import { Mark, Sky, Reflection, Wordmark } from "./Brand";
import "@fontsource-variable/inter";
import "@fontsource-variable/manrope";
import "./style.css";
const Studio = lazy(() => import("./Studio"));
const Panel = lazy(() => import("./Panel"));
const spring = { type: "spring", stiffness: 290, damping: 27 } as const;
const narrow = () => window.innerWidth < 820;
function App() {
  const [nearby, available] = useState<Record<string, string[]>>({});
  const [lang, setLang] = useState(localStorage.lang || "ru");
  const t = useCallback(
    (r: string, e: string) => (lang === "ru" ? r : e),
    [lang],
  );
  const [state, set] = useState<State>(),
    [health, setHealth] = useState<Health>();
  const [bootError, setBootError] = useState("");
  const [studio, workshop] = useState(false);
  const [panel, show] = useState(""),
    [initialTab, setInitialTab] = useState(0),
    [pop, popup] = useState(""),
    [side, sidebar] = useState(!narrow()),
    [msg, notify] = useState(""),
    [search, filter] = useState("");
  const [prov, select] = useState(localStorage.provider || "local"),
    [cid, chat] = useState(0),
    [leaf, focus] = useState<number | null>(null),
    [rows, tree] = useState<Row[]>([]);
  const [busy, run] = useState(false),
    [editing, edit] = useState<Row>(),
    [fix, correct] = useState<Row>(),
    [drag, dragging] = useState(false);
  const editor = useRef<Editor>(null),
    imp = useRef<HTMLInputElement>(null),
    abort = useRef<AbortController | null>(null),
    seq = useRef(0),
    searchRef = useRef(""),
    modal = useRef<HTMLDialogElement>(null);
  const cfg = state?.settings;
  const [live, setLive] = useState<LiveRow>();
  const { scroll, toEnd, jumpButton } = useFollow(leaf, !!cfg);
  // При быстром повторном открытии используем тот же поиск локальных моделей.
  const scans = useRef(
    new Map<string, { time: number; url: string; result: Promise<string[]> }>(),
  );
  useEffect(() => {
    if (pop !== "models" || !cfg) return;
    let cancelled = false;
    const entries = cfg.providers.filter(
      (x) =>
        ["ollama", "lmstudio", "llama", "localai"].includes(x.kind) &&
        /^http:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(x.url),
    );
    const now = performance.now();
    for (const x of entries) {
      let entry = scans.current.get(x.id);
      if (!entry || entry.url !== x.url || now - entry.time > 6000) {
        entry = {
          time: now,
          url: x.url,
          result: api<string[]>("models", { id: x.id }),
        };
        scans.current.set(x.id, entry);
      }
      entry.result.then(
        (found) => {
          if (!cancelled)
            available((old) =>
              old[x.id] === found ? old : { ...old, [x.id]: found },
            );
        },
        () => {
          // Необязательный сервер выключен. Проверка вручную доступна в параметрах модели.
          if (!cancelled)
            available((old) =>
              old[x.id]?.length ? { ...old, [x.id]: [] } : old,
            );
        },
      );
    }
    return () => {
      cancelled = true;
    };
  }, [pop, cfg]);
  const p = cfg?.providers.find((x) => x.id === prov) || cfg?.providers[0];
  async function refresh(q = searchRef.current) {
    const n = ++seq.current;
    const next = await api<State>("state?q=" + encodeURIComponent(q));
    if (n === seq.current) {
      set(next);
      if (
        (!next.local && prov === "local") ||
        !next.settings.providers.some((x) => x.id === prov)
      )
        select("mini");
    }
  }
  async function save(settings: Config) {
    await api("settings", settings);
    scans.current.clear();
    available({});
    await refresh();
  }
  function open(tab: string, index = 0) {
    setInitialTab(index);
    popup("");
    if (tab === "studio") workshop(true);
    else show(tab);
    if (narrow()) sidebar(false);
  }
  useEffect(() => {
    localStorage.lang = lang;
    document.documentElement.lang = lang;
  }, [lang]);
  useEffect(() => {
    searchRef.current = search;
    const timer = setTimeout(
      () =>
        refresh(search).catch((e) => {
          if (state) warn(e);
          else setBootError(e instanceof Error ? e.message : String(e));
        }),
      search ? 170 : 0,
    );
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    let timer: number;
    const onMsg = (e: Event) => {
      notify((e as CustomEvent).detail);
      clearTimeout(timer);
      timer = window.setTimeout(() => notify(""), 4800);
    };
    const reject = (e: PromiseRejectionEvent) => {
      warn(e.reason);
      e.preventDefault();
    };
    const keys = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        popup("");
        if (!document.querySelector("dialog[open]")) {
          edit(undefined);
          abort.current?.abort();
        }
      }
      if (e.ctrlKey && e.key === "k") {
        e.preventDefault();
        sidebar(true);
        setTimeout(() => document.getElementById("search")?.focus(), 50);
      }
    };
    const tick = () =>
      api<Health>("health")
        .then(setHealth)
        .catch(() => setHealth(undefined));
    tick();
    const id = setInterval(tick, 12000);
    window.addEventListener("notify", onMsg);
    window.addEventListener("unhandledrejection", reject);
    window.addEventListener("keydown", keys);
    return () => {
      clearInterval(id);
      window.removeEventListener("notify", onMsg);
      window.removeEventListener("unhandledrejection", reject);
      window.removeEventListener("keydown", keys);
    };
  }, []);
  useEffect(() => {
    const id = setInterval(async () => {
      if (document.hidden) return;
      const data = await api<Pick<State, "skills" | "plugins">>(
        "extensions",
      ).catch(() => null);
      if (data)
        set((old) =>
          old &&
          JSON.stringify(data) !==
            JSON.stringify({ skills: old.skills, plugins: old.plugins })
            ? { ...old, ...data }
            : old,
        );
    }, 3500);
    return () => clearInterval(id);
  }, []);
  useEffect(() => {
    if (panel || fix) modal.current?.showModal();
    else modal.current?.close();
  }, [panel, !!fix]);
  // Индекс веток строится только при изменении дерева, за один проход.
  const { byId, groups, positions } = useMemo(() => {
    const byId = new Map<number, Row>(),
      groups = new Map<number | null, number[]>(),
      positions = new Map<number, number>();
    for (const row of rows) {
      byId.set(row.id, row);
      const group = groups.get(row.parent) ?? [];
      positions.set(row.id, group.length);
      group.push(row.id);
      groups.set(row.parent, group);
    }
    return { byId, groups, positions };
  }, [rows]);
  const path = useMemo(() => {
    const result: Row[] = [];
    let pos = leaf;
    while (pos && byId.has(pos)) {
      const row = byId.get(pos)!;
      result.push(row);
      pos = row.parent;
    }
    return result.reverse();
  }, [byId, leaf]);
  const branch = useHandler(async (id: number) => {
    while (groups.has(id)) id = groups.get(id)!.at(-1)!;
    await api("actions", { op: "branch", id });
    toEnd();
    focus(id);
    refresh();
  });
  const startEdit = useHandler((n: Row) => {
    edit(n);
    editor.current?.set({
      text: n.question,
      files: n.files.map((id) => ({ id, name: id.slice(0, 6), mime: "" })),
      excluded: sources(n),
    });
  });
  const retry = useHandler((n: Row) =>
    send({ text: n.question, files: [], excluded: sources(n) }, n),
  );
  const act = useHandler(action);
  async function navigate(id = 0, to?: number | null) {
    if (busy) return;
    const r = id ? await api<Row[]>("tree/" + id) : [];
    tree(r);
    focus(to === undefined ? (r.at(-1)?.id ?? null) : to);
    chat(id);
    editor.current?.set();
    edit(undefined);
    popup("");
    toEnd();
    if (narrow()) sidebar(false);
    editor.current?.focus();
  }
  async function action(op: string, id: number, extra = {}) {
    await api("actions", { op, id, ...extra });
    await refresh();
    if (op === "delete" && cid === id) await navigate();
    else if (cid) {
      const r = await api<Row[]>("tree/" + cid);
      tree(r);
      if (!r.some((n) => n.id === leaf)) focus(r.at(-1)?.id ?? null);
    }
  }
  async function send(value: Draft, redo?: Row) {
    const question = value.text.trim();
    if (!question || busy || abort.current || !p || !state) return;
    const mentions = selectedTargets(question, getTargets(state)).map(
      (x) => x.id,
    );
    const excluded = state.settings.rag ? value.excluded : [];
    const parent = redo ? redo.parent : editing ? editing.parent : leaf;
    const ids = redo?.files ?? value.files.map((f) => f.id);
    const controller = (abort.current = new AbortController());
    const node: Row = {
      request_id: crypto.randomUUID(),
      question,
      parent,
      chat: cid,
      id: -1,
      answer: "",
      model: p.id,
      events: excluded.length ? [{ type: "context", text: "", excluded }] : [],
      vote: 0,
      correction: "",
      files: ids,
      status: "running",
    };
    const pending = { ...node };
    const updates = liveRow(pending);
    setLive(updates);
    tree((old) => [...old, pending]);
    focus(-1);
    run(true);
    if (!redo) editor.current?.set();
    popup("");
    edit(undefined);
    toEnd();
    try {
      await stream(
        {
          question,
          parent,
          chat: cid,
          request_id: node.request_id,
          lang,
          files: ids,
          provider: p.id,
          mentions,
          excluded,
        },
        controller.signal,
        (e) => {
          if (e.type === "begin") {
            node.chat = e.chat!;
            node.id = e.id!;
          } else if (e.type === "delta") node.answer += e.text;
          else if (e.type === "replace") node.answer = e.text;
          else if (e.type === "finish") node.status = e.status!;
          else if (
            e.type === "log" &&
            node.events.at(-1)?.type === "log" &&
            node.events.at(-1)?.name === e.name &&
            node.events.at(-1)?.call_id === e.call_id
          ) {
            node.events = [
              ...node.events.slice(0, -1),
              { ...e, text: node.events.at(-1)!.text + e.text },
            ];
          } else node.events = [...node.events, e];
          updates.schedule(node);
        },
      );
    } catch (e) {
      if (!controller.signal.aborted) warn(e);
      node.status = "interrupted";
      if (node.id === -1 && !redo) {
        editor.current?.set(value);
        edit(editing);
      }
    } finally {
      updates.stop();
      setLive(undefined);
      if (node.id !== -1) {
        tree((old) => old.map((r) => (r === pending ? node : r)));
        chat(node.chat);
        focus(node.id);
      } else {
        tree(rows);
        focus(leaf);
      }
      run(false);
      abort.current = null;
      refresh();
      editor.current?.focus();
    }
  }
  const currentRow = (r: Row) => (r.id === -1 && live ? live.read() : r);
  const close = () => {
    show("");
    correct(undefined);
  };
  const tabs = [
    ["models", Boxes, t("Модели", "Models")],
    ["agents", Network, t("Агенты", "Agents")],
    ["studio", GraduationCap, t("Студия", "Studio")],
    ["settings", Settings, t("Настройки", "Settings")],
  ] as const;
  if (!state || !cfg || !p)
    return (
      <div className="boot">
        <Mark id="boot" />
        <Wordmark />
        {bootError && (
          <div className="bootRecovery" role="alert">
            <strong>
              {t(
                "Студия не получила данные сервера",
                "Studio could not load server data",
              )}
            </strong>
            <small>{bootError}</small>
            <p>
              {t(
                "Проверьте, запущен ли Chat.py на этом компьютере.",
                "Make sure Chat.py is running on this computer.",
              )}
            </p>
            <button className="primary" onClick={() => location.reload()}>
              {t("Повторить", "Retry")}
            </button>
          </div>
        )}
      </div>
    );
  const untrained = p.kind === "mini" && !state.model;
  const grammar =
    !untrained ||
    (cfg.smart &&
      state.datasets.includes(
        lang === "ru" ? "russian.jsonl" : "english.jsonl",
      ));
  const suggestions: [typeof Search, string, string][] = [
    [
      Calculator,
      t("Посчитать", "Calculate"),
      t("Сколько будет 15% от 2400?", "What is 15% of 2400?"),
    ],
    grammar
      ? [
          Languages,
          t("Разобрать правило", "Explore grammar"),
          t(
            "Как проверить безударную гласную?",
            "Past Simple vs Present Perfect",
          ),
        ]
      : [Search, t("Найти в файле", "Search a file"), "/find "],
  ];
  if (cfg.memory)
    suggestions.push([
      Brain,
      t("Запомнить факт", "Remember a fact"),
      t("Запомни: проект = ", "Remember: project = "),
    ]);
  return (
    <Locale.Provider value={t}>
      <MotionConfig reducedMotion="user" transition={spring}>
        <div
          className="app"
          onClick={() => popup("")}
          onDragOver={(e) => {
            e.preventDefault();
            dragging(true);
          }}
          onDrop={(e) => {
            e.preventDefault();
            dragging(false);
            editor.current?.add(e.dataTransfer.files);
          }}
        >
          {drag && (
            <div className="drop" onDragLeave={() => dragging(false)}>
              <Upload />
              {t("Отпустите файлы здесь", "Drop files here")}
            </div>
          )}
          <AnimatePresence>
            {side && (
              <>
                <div className="shade" onClick={() => sidebar(false)} />
                <motion.aside
                  className="glass"
                  initial={{ x: -80, opacity: 0 }}
                  animate={{ x: 0, opacity: 1 }}
                  exit={{ x: -80, opacity: 0 }}
                >
                  <div className="brand">
                    <Mark id="logo" />
                    <Wordmark />
                    <button
                      className="icon end"
                      title={t("Свернуть", "Collapse")}
                      onClick={() => sidebar(false)}
                    >
                      <PanelLeft />
                    </button>
                  </div>
                  <button
                    className="new"
                    disabled={busy}
                    onClick={() => navigate()}
                  >
                    <Reflection />
                    <SquarePen />
                    {t("Новый чат", "New chat")}
                    <Plus className="end" />
                  </button>
                  <label className="search">
                    <Search />
                    <input
                      aria-label={t("Поиск чатов", "Search chats")}
                      placeholder={t("Поиск чатов", "Search chats")}
                      id="search"
                      value={search}
                      onChange={(e) => filter(e.target.value)}
                    />
                    {search ? (
                      <button
                        aria-label={t("Очистить поиск", "Clear search")}
                        onClick={() => filter("")}
                      >
                        <X />
                      </button>
                    ) : (
                      <kbd>Ctrl K</kbd>
                    )}
                  </label>
                  <div className="label">
                    {search
                      ? t("Результаты", "Results")
                      : t("Недавние", "Recent")}
                  </div>
                  <div className="history">
                    {state.chats.map((c) => (
                      <div
                        key={c.id}
                        className={"item " + (c.id === cid ? "chosen" : "")}
                      >
                        <button
                          disabled={busy}
                          onClick={() => navigate(c.id, c.hit || c.leaf)}
                        >
                          <MessageSquare />
                          <span>{c.title}</span>
                        </button>
                        <button
                          className="remove"
                          disabled={busy}
                          title={t("Удалить", "Delete")}
                          onClick={() =>
                            confirm(
                              t(
                                "Удалить чат со всеми ветками?",
                                "Delete all branches?",
                              ),
                            ) && action("delete", c.id)
                          }
                        >
                          <Trash2 />
                        </button>
                      </div>
                    ))}
                    {!state.chats.length && (
                      <small>
                        {search
                          ? t("Ничего не найдено", "No matches")
                          : t(
                              "Здесь появятся ваши чаты",
                              "Your chats will appear here",
                            )}
                      </small>
                    )}
                  </div>
                  <button
                    className="nav"
                    disabled={busy}
                    onClick={() => imp.current?.click()}
                  >
                    <Upload />
                    {t("Импорт чата", "Import chat")}
                  </button>
                  <input
                    hidden
                    ref={imp}
                    type="file"
                    accept=".json,.md"
                    onChange={async (e) => {
                      const f = e.target.files?.[0];
                      e.target.value = "";
                      if (f) {
                        const id = await api<number>("import", {
                          rows: importRows(await f.text()),
                        });
                        await refresh();
                        await navigate(id);
                      }
                    }}
                  />
                  {tabs.map(([id, Icon, label]) => (
                    <button key={id} className="nav" onClick={() => open(id)}>
                      <Icon />
                      {label}
                      {id === "studio" && (
                        <span aria-hidden="true" className="end badge">
                          AI
                        </span>
                      )}
                    </button>
                  ))}
                  <button className="machine" onClick={() => open("models")}>
                    <span className="chip">
                      <Cpu />
                    </span>
                    <div>
                      <strong>{t("Локальная система", "Local system")}</strong>
                      <small>
                        {health
                          ? "RAM " +
                            size(health.ram) +
                            " / " +
                            size(health.total) +
                            " GB"
                          : "…"}
                      </small>
                    </div>
                    <i className={health ? "dot end" : "end"} />
                  </button>
                </motion.aside>
              </>
            )}
          </AnimatePresence>
          <main>
            <header className="shell">
              {!side && (
                <button title={t("Меню", "Menu")} onClick={() => sidebar(true)}>
                  <PanelLeft />
                </button>
              )}
              <div className="relative">
                <button
                  className="picker"
                  aria-expanded={pop === "models"}
                  title={
                    untrained
                      ? t("Модель ещё не обучена", "Model not trained yet")
                      : p.model || p.name
                  }
                  onClick={(e) => {
                    e.stopPropagation();
                    popup(pop === "models" ? "" : "models");
                  }}
                >
                  <span
                    aria-hidden="true"
                    className={untrained ? "dot untrained" : "dot"}
                  />
                  {state.profiles?.[p.id] && (
                    <span
                      title={
                        t("Учебный профиль", "Training profile") +
                        " · " +
                        state.profiles[p.id].file
                      }
                    >
                      <GraduationCap
                        aria-label={t("Профиль активен", "Profile active")}
                      />
                    </span>
                  )}
                  <span className="modelName">{p.model || p.name}</span>
                  <ChevronDown />
                </button>
                {pop === "models" && (
                  <div className="menu glass">
                    {cfg.providers
                      .filter((x) =>
                        x.kind === "local"
                          ? state.local
                          : x.model || x.id === "mini",
                      )
                      .map((x) => (
                        <button
                          key={x.id}
                          onClick={() => {
                            localStorage.provider = x.id;
                            select(x.id);
                          }}
                        >
                          {x.id === "custom"
                            ? t("Совместимый API", "Compatible API")
                            : x.name}
                          {x.kind !== "mini" && " · " + x.model}
                          {p.id === x.id && <Check className="end" />}
                        </button>
                      ))}
                    {cfg.providers.flatMap((x) =>
                      (nearby[x.id] || [])
                        .filter((model) => model && x.model !== model)
                        .map((model) => (
                          <button
                            key={x.id + model}
                            onClick={async () => {
                              await save({
                                ...cfg,
                                providers: cfg.providers.map((v) =>
                                  v.id === x.id ? { ...v, model } : v,
                                ),
                              });
                              localStorage.provider = x.id;
                              select(x.id);
                            }}
                          >
                            {x.name} · {model}
                          </button>
                        )),
                    )}
                    <button onClick={() => open("models")}>
                      <Plus />
                      {t("Подключить модель", "Connect model")}
                    </button>
                  </div>
                )}
              </div>
              <button
                className="icon tune"
                title={t("Параметры модели", "Model settings")}
                onClick={() => open("models")}
              >
                <SlidersHorizontal />
              </button>
              <div className="end row">
                <div className="lang">
                  {["ru", "en"].map((l) => (
                    <button
                      key={l}
                      aria-pressed={lang === l}
                      className={lang === l ? "on" : ""}
                      onClick={() => setLang(l)}
                    >
                      <span>{l.toUpperCase()}</span>
                    </button>
                  ))}
                </div>
                <div className="relative">
                  <button
                    title={t("Действия", "Actions")}
                    onClick={(e) => {
                      e.stopPropagation();
                      popup(pop === "export" ? "" : "export");
                    }}
                  >
                    <MoreHorizontal />
                  </button>
                  {pop === "export" && (
                    <div className="menu glass right">
                      <button onClick={() => open("settings")}>
                        <Settings />
                        {t("Настройки", "Settings")}
                      </button>
                      {["json", "md", "txt"].map((x) => (
                        <button
                          key={x}
                          disabled={!cid}
                          onClick={() =>
                            download(
                              "Dushess-" + cid + "." + x,
                              x === "json"
                                ? JSON.stringify(rows.map(currentRow), null, 2)
                                : asMD(path.map(currentRow)),
                            )
                          }
                        >
                          <Download />
                          {t("Экспорт", "Export") + " " + x.toUpperCase()}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </header>
            <section
              className={"shell chatPane" + (!path.length ? " welcome" : "")}
            >
              <Sky />
              <div
                className={"viewport" + (!path.length ? " landing" : "")}
                ref={scroll}
              >
                {!path.length ? (
                  <motion.div
                    className="hero"
                    initial={{ opacity: 0, y: 16 }}
                    animate={{ opacity: 1, y: 0 }}
                  >
                    <div className="crystal">
                      <Mark id="hero" />
                    </div>
                    <h1>{t("Чем могу помочь?", "How can I help?")}</h1>
                    <div className="suggest">
                      {suggestions.map(([Icon, label, q]) => (
                        <button
                          key={label}
                          onClick={() => {
                            editor.current?.append(q);
                            if (q === "/find ")
                              warn(
                                t(
                                  "Прикрепите файл и введите слово после /find.",
                                  "Attach a file and type a keyword after /find.",
                                ),
                              );
                          }}
                        >
                          <Icon />
                          {label}
                          <Reflection />
                        </button>
                      ))}
                    </div>
                    {untrained && !studio && (
                      <div className="modelSetup">
                        <p>
                          {t(
                            "Калькулятор и поиск по файлам уже работают. Для свободного диалога подключите модель или обучите DUSHESS-AI.",
                            "Calculations and file search are ready. Connect a model or train DUSHESS-AI for open-ended chat.",
                          )}
                        </p>
                        <div className="row">
                          <button onClick={() => open("models")}>
                            <Boxes />
                            {t("Модели и API", "Models & API")}
                          </button>
                          <button onClick={() => open("studio")}>
                            <GraduationCap />
                            {t("Обучить DUSHESS-AI", "Train DUSHESS-AI")}
                          </button>
                        </div>
                      </div>
                    )}
                  </motion.div>
                ) : (
                  <Generating.Provider value={busy}>
                    <div className="transcript">
                      {path.map((n) => {
                        const choices = groups.get(n.parent)!;
                        const index = positions.get(n.id)!;
                        return (
                          <Message
                            key={n.request_id || n.id}
                            row={n}
                            live={n.id === -1 ? live : undefined}
                            model={
                              cfg.providers.find((v) => v.id === n.model)
                                ?.name || n.model
                            }
                            idx={index}
                            total={choices.length}
                            prev={choices[index - 1]}
                            next={choices[index + 1]}
                            canRemove={n.id === leaf && !groups.has(n.id)}
                            branch={branch}
                            onEdit={startEdit}
                            send={retry}
                            action={act}
                            correct={correct}
                          />
                        );
                      })}
                    </div>
                  </Generating.Provider>
                )}
              </div>
              {path.length > 0 && (
                <button
                  className="jumpEnd glass"
                  ref={jumpButton}
                  hidden
                  title={t("К последнему ответу", "Jump to latest reply")}
                >
                  <ArrowDown />
                </button>
              )}
            </section>
            <Composer
              ref={editor}
              state={state}
              busy={busy}
              editing={editing}
              send={send}
              stop={() => abort.current?.abort()}
              cancelEdit={() => edit(undefined)}
              knowledge={() => open("settings")}
              memory={() => save({ ...cfg, memory: !cfg.memory })}
            />
          </main>
          {studio && (
            <Suspense fallback={null}>
              <Studio
                state={state}
                health={health}
                refresh={refresh}
                close={() => workshop(false)}
                covered={!!(panel || fix)}
                open={open}
                notice={msg}
                path={path}
                editor={editor}
                busy={busy}
                provider={p}
                newChat={() => navigate()}
                select={(id) => {
                  select(id);
                  localStorage.provider = id;
                }}
              />
            </Suspense>
          )}
          <dialog
            ref={modal}
            className="glass"
            onCancel={close}
            onClick={(e) => {
              if (e.target === modal.current) close();
            }}
          >
            {(panel || fix) && (
              <div className="dialogBody">
                <div className="row heading">
                  <h2>
                    {fix
                      ? t("Исправить ответ", "Correct answer")
                      : tabs.find((x) => x[0] === panel)?.[2]}
                  </h2>
                  <button
                    className="end"
                    title={t("Закрыть", "Close")}
                    onClick={close}
                  >
                    <X />
                  </button>
                </div>
                {fix ? (
                  <>
                    <textarea
                      value={fix.correction}
                      onChange={(e) =>
                        correct({ ...fix, correction: e.target.value })
                      }
                    />
                    <button
                      className="primary"
                      disabled={!fix.correction.trim()}
                      onClick={async () => {
                        await action("vote", fix.id, {
                          vote: 1,
                          correction: fix.correction,
                        });
                        close();
                      }}
                    >
                      {t("Сохранить для обучения", "Save for training")}
                    </button>
                  </>
                ) : (
                  <Suspense fallback="…">
                    <Panel
                      {...{
                        panel,
                        initialTab,
                        state,
                        health,
                        save,
                        refresh,
                        prov,
                        select,
                        close,
                        reset: () => navigate(),
                      }}
                    />
                  </Suspense>
                )}
                {msg && <div className="notice">{msg}</div>}
              </div>
            )}
          </dialog>
          {msg && !panel && !fix && !studio && (
            <div className="notice glass">{msg}</div>
          )}
        </div>
      </MotionConfig>
    </Locale.Provider>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
