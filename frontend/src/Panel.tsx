import { useEffect, useState } from "react";
import {
  api,
  endpoint,
  localServer,
  upload,
  useLang,
  size,
  warn,
  type Settings,
  type State,
  type Health,
  type Provider,
  type Agent,
  type Server,
} from "./api";
import { Console, Rich } from "./Rich";
import {
  Save,
  Plus,
  Trash2,
  Play,
  RefreshCw,
  Upload,
  ChevronRight,
  Check,
  Cpu,
} from "lucide-react";
import CodeMirror from "@uiw/react-codemirror";
import { markdown } from "@codemirror/lang-markdown";

interface Props {
  panel: string;
  initialTab: number;
  state: State;
  health?: Health;
  save: (s: Settings) => Promise<void>;
  refresh: () => Promise<void>;
  prov: string;
  select: (p: string) => void;
  close: () => void;
  reset: () => void;
}
const toggle = (v: string[], x: string) =>
  v.includes(x) ? v.filter((y) => y !== x) : [...v, x];
function Switch({
  value,
  label,
  change,
}: {
  value: boolean;
  label: string;
  change: (v: boolean) => void;
}) {
  return (
    <label className="toggle">
      {label}
      <input
        type="checkbox"
        checked={value}
        onChange={(e) => change(e.target.checked)}
      />
    </label>
  );
}
function Secrets({
  target,
  saved = false,
  commit,
}: {
  target: Provider | Server;
  saved?: boolean;
  commit: () => Promise<void>;
}) {
  const t = useLang(),
    server = "address" in target,
    [key, set] = useState(""),
    [h, headers] = useState(""),
    [saving, wait] = useState(false),
    [ok, status] = useState(saved);
  async function save(clear = false) {
    if (saving) return;
    let values: unknown = {};
    if (clear) {
      if (
        !confirm(
          t("Очистить секреты подключения?", "Clear connection secrets?"),
        )
      )
        return;
    } else {
      // Текст SyntaxError может содержать фрагмент секретного значения.
      try {
        if (h) values = JSON.parse(h);
      } catch {
        values = null;
      }
      if (
        !values ||
        typeof values !== "object" ||
        Array.isArray(values) ||
        Object.values(values).some((v) => typeof v !== "string") ||
        (!key && !Object.keys(values).length)
      ) {
        warn(
          t(
            "Укажите JSON-объект со строковыми значениями.",
            "Enter a JSON object with string values.",
          ),
        );
        return;
      }
    }
    wait(true);
    try {
      await commit();
      await api("secret", {
        id: target.id,
        expected: endpoint(target),
        server,
        key: clear ? "" : key,
        headers: values,
      });
      status(!clear);
      set("");
      headers("");
    } finally {
      wait(false);
    }
  }
  return (
    <details>
      <summary>
        <ChevronRight />
        {server
          ? t("Переменные окружения или заголовки", "Environment or headers")
          : t("API-ключ и заголовки", "API key and headers")}
        {ok && <Check />}
      </summary>
      <div className="stack">
        <small>
          {server && target.kind === "stdio"
            ? t(
                "Studio привязывает переменные в хранилище ОС к команде и её аргументам. После перехода со старой версии введите их заново. Сохранение заменяет все поля.",
                "Variables in the OS vault are tied to this command and its arguments. Re-enter them once when upgrading from an older version. Saving replaces all fields.",
              )
            : t(
                "Секреты привязаны к адресу и сохраняются в хранилище ОС. При сохранении заменяются все поля.",
                "Secrets are stored in the OS vault for this address. Saving replaces all fields.",
              )}
        </small>
        {!server && (
          <input
            type="password"
            autoComplete="off"
            disabled={saving}
            placeholder="API Key"
            value={key}
            onChange={(e) => set(e.target.value)}
          />
        )}
        <input
          type="password"
          autoComplete="off"
          disabled={saving}
          placeholder='{"X-Header": "value"}'
          value={h}
          onChange={(e) => headers(e.target.value)}
        />
        <div className="row">
          <button disabled={saving || (!h && !key)} onClick={() => save()}>
            {t("Сохранить секреты", "Save secrets")}
          </button>
          <button disabled={saving} onClick={() => save(true)}>
            {t("Очистить", "Clear")}
          </button>
        </div>
      </div>
    </details>
  );
}
export default function Panel(props: Props) {
  const { panel, state, health, save, refresh, close, select, prov, reset } =
    props;
  const [s, set] = useState(state.settings),
    [id, choose] = useState(prov),
    [tab, show] = useState(props.initialTab),
    [list, models] = useState<string[]>([]),
    [loading, busy] = useState(false),
    [info, report] = useState(""),
    [scope, area] = useState("workspace"),
    [rules, write] = useState(state.rules);
  const t = useLang();
  const p = s.providers.find((x) => x.id === id) || s.providers[0];
  const sameEndpoint = state.settings.providers.some(
    (x) => x.id === p.id && x.url === p.url && x.kind === p.kind,
  );
  const missingWeights =
    p.kind === "mini" ? !state.model : p.kind === "local" && !state.local;
  const selectable =
    p.kind === "mini" ||
    (p.kind === "local" ? state.local : !!p.model.trim() && !!p.url.trim());
  const change = (patch: Partial<Settings>) => set({ ...s, ...patch });
  const update = (patch: Partial<Provider>) =>
    change({
      providers: s.providers.map((x) =>
        x.id === p.id ? { ...x, ...patch } : x,
      ),
    });
  const commit = async () => {
    await save(s);
  };
  const remove = (key: string) => {
    if (confirm(t("Удалить?", "Delete?")))
      api("actions", {
        op: key.startsWith("kb:") ? "file" : "forget",
        id: key.slice(3),
      }).then(refresh);
  };
  const apply = async () => {
    await commit();
    if (panel === "models" && selectable) {
      select(p.id);
      localStorage.provider = p.id;
    }
    close();
  };
  async function discover(load = false, auto = false) {
    busy(true);
    report("");
    try {
      if (!auto) await commit();
      const found = await api<string[]>("models", {
        id: p.id,
        expected: endpoint(p),
        load,
      });
      models(found);
      report(
        found.length
          ? t("Доступно моделей — ", "Available models · ") + found.length
          : t("Список пуст", "No models"),
      );
    } catch (e) {
      models([]);
      report(e instanceof Error ? e.message : String(e));
    } finally {
      busy(false);
    }
  }
  useEffect(() => {
    models([]);
    report("");
    if (
      panel === "models" &&
      sameEndpoint &&
      (p.kind === "mini" || p.kind === "local" || localServer(p))
    )
      discover(false, true);
  }, [id]);
  return (
    <>
      {panel === "models" && (
        <>
          <div className="tile">
            <div className="row">
              <Cpu />
              {health?.gpu || "CPU"}
              <small className="end">
                RAM {size(health?.ram)} / {size(health?.total)} GB
              </small>
            </div>
            {health?.gpu && (
              <>
                <small>
                  VRAM {size(health.vram)} / {size(health.vtotal)} GB
                </small>
                <progress max={health.vtotal} value={health.vram} />
              </>
            )}
          </div>
          <div className="grid">
            <label>
              {t("Провайдер", "Provider")}
              <select
                disabled={loading}
                value={p.id}
                onChange={(e) => choose(e.target.value)}
              >
                {s.providers.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.id === "custom"
                      ? t("Совместимый API", "Compatible API")
                      : x.name}
                  </option>
                ))}
              </select>
            </label>
            <button
              disabled={loading}
              onClick={() => {
                const name = prompt(
                  t("Название подключения", "Connection name"),
                );
                if (name) {
                  const id = crypto.randomUUID();
                  change({
                    providers: [
                      ...s.providers,
                      {
                        ...s.providers.find((x) => x.kind === "custom")!,
                        name,
                        id,
                        url: "",
                        model: "",
                      },
                    ],
                  });
                  choose(id);
                }
              }}
            >
              <Plus />
              {t("Свой API", "Custom API")}
            </button>
          </div>
          {p.kind === "local" ? (
            <div className="tile">
              <h3>Qwen2.5 · 0.5B Instruct</h3>
              <small>
                {t(
                  "Работает на этом компьютере без сети. Доступны инструкции, навыки и агенты. Только текст.",
                  "On-device, offline. Supports instructions, skills and agents. Text only.",
                )}
              </small>
              <label>
                LoRA
                <select
                  disabled={!state.local}
                  value={state.adapter}
                  onChange={async (e) => {
                    await api("adapter", { name: e.target.value });
                    refresh();
                  }}
                >
                  <option value="">{t("Базовая модель", "Base model")}</option>
                  {state.adapters.map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              </label>
            </div>
          ) : p.kind !== "mini" ? (
            <>
              <label>
                Base URL
                <input
                  value={p.url}
                  disabled={loading}
                  spellCheck={false}
                  onChange={(e) => {
                    models([]);
                    report("");
                    update({ url: e.target.value });
                  }}
                />
              </label>
              <Secrets
                key={JSON.stringify([p.id, p.kind, p.url])}
                target={p}
                saved={sameEndpoint && state.keys.includes(p.id)}
                commit={commit}
              />
              <label>
                {t("Модель", "Model")}
                <input
                  list="models"
                  value={p.model}
                  onChange={(e) => update({ model: e.target.value })}
                  placeholder="Model ID"
                />
                <datalist id="models">
                  {list.map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </datalist>
              </label>
              {list.length > 0 && (
                <select
                  value={p.model}
                  onChange={(e) => update({ model: e.target.value })}
                >
                  <option value="">
                    {t("Выбрать из списка", "Choose a model")}
                  </option>
                  {list.map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              )}
            </>
          ) : (
            <small>
              {t(
                "Локальная учебная модель. Контекст и словарь зависят от весов. Системные инструкции и изображения не поддерживаются.",
                "Local educational model. Context and vocabulary depend on the weights. No system instructions or images.",
              )}
            </small>
          )}
          {missingWeights && (
            <div className="modelHint" role="status">
              {p.kind === "local"
                ? t(
                    "Для Qwen нужны веса, конфигурация и токенизатор в папке models/Qwen2.5-0.5B-Instruct внутри каталога данных. После установки нажмите «Обнаружить».",
                    "Place Qwen weights, configuration and tokenizer in models/Qwen2.5-0.5B-Instruct under the data directory. Then click Discover.",
                  )
                : t(
                    "Для генерации обучите DUSHESS-AI в Студии. Команды /calc и /find работают уже сейчас.",
                    "Train DUSHESS-AI in Studio to generate replies. You can already use /calc and /find.",
                  )}
            </div>
          )}
          <div className="row">
            <button disabled={loading} onClick={() => discover()}>
              <RefreshCw />
              {t("Обнаружить", "Discover")}
            </button>
            {["mini", "local", "ollama", "lmstudio"].includes(p.kind) && (
              <button
                disabled={loading || !p.model || missingWeights}
                onClick={() => discover(true)}
              >
                <Play />
                {t("Загрузить", "Load")}
              </button>
            )}
            <small aria-live="polite">{loading ? "…" : info}</small>
          </div>
          <div className="grid">
            {(
              [
                "temp",
                "top_p",
                "limit",
                ...(["mini", "local", "ollama", "gemini"].includes(p.kind)
                  ? ["top_k"]
                  : []),
                ...(["mini", "local", "ollama"].includes(p.kind)
                  ? ["penalty"]
                  : []),
              ] as const
            ).map((x) => {
              const k = x as "temp" | "top_p" | "top_k" | "limit" | "penalty";
              return (
                <label key={k}>
                  {
                    {
                      temp: t("Температура", "Temperature"),
                      top_p: "Top-P",
                      top_k: "Top-K",
                      limit: t("Лимит токенов", "Max tokens"),
                      penalty: t("Штраф за повторы", "Repetition penalty"),
                    }[k]
                  }
                  <input
                    type="number"
                    step={["limit", "top_k"].includes(k) ? 1 : 0.05}
                    value={p[k]}
                    onChange={(e) => update({ [k]: Number(e.target.value) })}
                  />
                </label>
              );
            })}
          </div>
          {!["mini", "local", "ollama", "anthropic", "gemini"].includes(
            p.kind,
          ) && (
            <label>
              {t("Уровень рассуждения", "Reasoning effort")}
              <select
                value={p.reasoning}
                onChange={(e) => update({ reasoning: e.target.value })}
              >
                <option value="">{t("По умолчанию", "Default")}</option>
                {["minimal", "low", "medium", "high", "xhigh"].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
          )}
          {p.kind !== "mini" && (
            <label>
              {t("Системная инструкция", "System prompt")}
              <textarea
                value={p.system}
                onChange={(e) => update({ system: e.target.value })}
              />
            </label>
          )}
          {p.kind === "custom" && p.id !== "custom" && (
            <button
              className="danger"
              onClick={() => {
                change({ providers: s.providers.filter((x) => x.id !== p.id) });
                choose("mini");
              }}
            >
              {t("Удалить профиль", "Delete profile")}
            </button>
          )}
          {!["mini", "local"].includes(p.kind) && (
            <small>
              {t(
                "Адресат получит запрос, активные правила, контекст и выбранные файлы. Учитывайте тариф провайдера.",
                "The endpoint receives prompts, active rules, context and selected files. Provider charges may apply.",
              )}
            </small>
          )}
        </>
      )}
      {panel === "settings" && (
        <>
          <div className="tile">
            <h3>{t("Память и ответы", "Memory and replies")}</h3>
            <Switch
              label={t(
                "Использовать историю и запоминать факты",
                "Use history and remember facts",
              )}
              value={s.memory}
              change={(memory) => change({ memory })}
            />
            <Switch
              label={t(
                "Справочники и проверка ответов DUSHESS-AI",
                "Use guides and check DUSHESS-AI replies",
              )}
              value={s.smart}
              change={(smart) => change({ smart })}
            />
            <Switch
              label={t(
                "Дообучать DUSHESS-AI каждые 5 подходящих сообщений",
                "Train DUSHESS-AI every 5 eligible prompts",
              )}
              value={s.learn}
              change={(learn) => change({ learn })}
            />
            <Switch
              label={t(
                "Дообучать DUSHESS-AI после одобрения ответа, если модель свободна",
                "Fine-tune DUSHESS-AI on approval when idle",
              )}
              value={s.approve_train}
              change={(approve_train) => change({ approve_train })}
            />
            <small>
              {t(
                "Обучение может сохранить фрагменты ваших сообщений в весах. Удаление чата не отменяет обучение.",
                "Training can retain message excerpts in model weights. Deleting a chat does not undo training.",
              )}
            </small>
            {Object.entries(state.facts).map(([k, v]) => (
              <div className="row" key={k}>
                {k} · {v}
                <button
                  className="end"
                  title={t("Забыть", "Forget")}
                  onClick={() => remove("db:" + k)}
                >
                  <Trash2 />
                </button>
              </div>
            ))}
          </div>
          <div className="tile">
            <h3>{t("База знаний", "Knowledge base")}</h3>
            <Switch
              label={t(
                "Подбирать фрагменты документов для ответа",
                "Retrieve document passages for replies",
              )}
              value={s.rag}
              change={(rag) => change({ rag })}
            />
            <small>
              {t(
                "Локальный поиск по словам и триграммам. При включении фрагменты попадут в запрос к выбранной модели.",
                "Local word and trigram retrieval. Selected passages will be sent to the active model.",
              )}
            </small>
            <label className="fileButton">
              <Upload />
              {t("Добавить документ", "Add document")}
              <input
                hidden
                type="file"
                accept=".txt,.md,.docx,.pdf,.json,.jsonl"
                onChange={async (e) => {
                  const f = e.target.files?.[0];
                  if (f) {
                    await upload(f, "kb");
                    await refresh();
                  }
                }}
              />
            </label>
            {state.kb.map((x) => (
              <div key={x.id} className="row">
                {x.name}
                <button
                  title={t("Удалить", "Delete")}
                  className="end"
                  onClick={() => remove("kb:" + x.id)}
                >
                  <Trash2 />
                </button>
              </div>
            ))}
          </div>
          <button
            className="danger"
            onClick={async () => {
              if (
                confirm(
                  t(
                    "Удалить все переписки, факты и оценки?",
                    "Delete all chats, facts and ratings?",
                  ),
                )
              ) {
                await api("actions", { op: "clear" });
                await refresh();
                reset();
              }
            }}
          >
            {t("Очистить историю и факты", "Clear chats and facts")}
          </button>
        </>
      )}
      {panel === "agents" && (
        <>
          <div className="tabs">
            {[
              t("Мини-агенты", "Mini-agents"),
              t("Навыки", "Skills"),
              "MCP",
              "Python",
              "Agent.md",
            ].map((x, i) => (
              <button
                key={x}
                className={tab === i ? "chosen" : ""}
                onClick={() => show(i)}
              >
                {x}
              </button>
            ))}
          </div>
          <Switch
            value={s.auto}
            label={t(
              "Автовыбор агентов, навыков и разрешённых функций",
              "Auto-select agents, skills and authorized tools",
            )}
            change={(auto) => change({ auto })}
          />
          <small>
            {t(
              "Вызов через @. Делегирование передаёт запрос выбранным моделям и может увеличить расходы. Включайте только доверенные функции.",
              "Invoke via @. Delegation sends prompts to assigned models and can increase costs. Enable only trusted tools.",
            )}
          </small>
          {tab === 0 && (
            <>
              <Switch
                value={s.parallel}
                label={t("Параллельное выполнение", "Run in parallel")}
                change={(parallel) => change({ parallel })}
              />
              {s.agents.map((a, i) => {
                const upd = (patch: Partial<Agent>) =>
                  change({
                    agents: s.agents.map((x, j) =>
                      i === j ? { ...x, ...patch } : x,
                    ),
                  });
                return (
                  <details key={i}>
                    <summary>
                      <ChevronRight />@{a.id}
                      <span className="end">{a.enabled ? "●" : "○"}</span>
                    </summary>
                    <div className="stack">
                      <Switch
                        label={t("Включён", "Enabled")}
                        value={a.enabled}
                        change={(enabled) => upd({ enabled })}
                      />
                      <input
                        value={a.id}
                        onChange={(e) => upd({ id: e.target.value })}
                      />
                      <select
                        value={a.provider}
                        onChange={(e) => upd({ provider: e.target.value })}
                      >
                        <option value="">
                          {t("Текущая модель", "Current model")}
                        </option>
                        {s.providers.map((x) => (
                          <option key={x.id} value={x.id}>
                            {x.name}
                          </option>
                        ))}
                      </select>
                      <textarea
                        value={a.persona}
                        onChange={(e) => upd({ persona: e.target.value })}
                      />
                      {[
                        ...s.plugins,
                        ...s.servers.flatMap((x) =>
                          x.allowed.map((y) => x.id + ":" + y),
                        ),
                      ].map((k) => (
                        <Switch
                          key={k}
                          label={k}
                          value={a.tools.includes(k)}
                          change={() => upd({ tools: toggle(a.tools, k) })}
                        />
                      ))}
                      <button
                        onClick={() =>
                          change({ agents: s.agents.filter((x) => x !== a) })
                        }
                      >
                        {t("Удалить", "Remove")}
                      </button>
                    </div>
                  </details>
                );
              })}
              <button
                onClick={() =>
                  change({
                    agents: [
                      ...s.agents,
                      {
                        id: "Agent" + (s.agents.length + 1),
                        provider: "",
                        tools: [],
                        persona: "",
                        enabled: true,
                      },
                    ],
                  })
                }
              >
                <Plus />
                {t("Создать агента", "New agent")}
              </button>
            </>
          )}
          {tab === 1 && (
            <>
              {Object.entries(state.skills).map(([k, v]) => (
                <div className="tile" key={k}>
                  <Switch
                    label={"@" + k}
                    value={s.enabled.includes(k)}
                    change={() => change({ enabled: toggle(s.enabled, k) })}
                  />
                  <small>{v.instructions || v.error}</small>
                </div>
              ))}
              <button onClick={() => refresh()}>
                {t("Обновить список", "Refresh skills")}
              </button>
            </>
          )}
          {tab === 2 && (
            <>
              <small>
                {t(
                  "Локальная команда запускается с правами вашего пользователя при подключении. Проверяйте путь и аргументы перед запуском.",
                  "Connecting starts local commands with your user privileges. Check executable and arguments first.",
                )}
              </small>
              {s.servers.map((x, i) => (
                <Mcp
                  key={i}
                  x={x}
                  connected={health?.servers[x.id]}
                  commit={commit}
                  update={(patch) =>
                    change({
                      servers: s.servers.map((a, j) =>
                        j === i ? { ...a, ...patch } : a,
                      ),
                    })
                  }
                  remove={() =>
                    change({ servers: s.servers.filter((a) => a !== x) })
                  }
                />
              ))}
              <button
                onClick={() =>
                  change({
                    servers: [
                      ...s.servers,
                      {
                        id: "server" + (s.servers.length + 1),
                        kind: "stdio",
                        address: "",
                        args: [],
                        enabled: false,
                        allowed: [],
                      },
                    ],
                  })
                }
              >
                <Plus />
                {t("Добавить сервер", "Add server")}
              </button>
            </>
          )}
          {tab === 3 && (
            <>
              <small>
                extensions/python_tools ·{" "}
                {state.wasm
                  ? "Python 3.15 · WASI"
                  : t(
                      "Отсутствует data/runtime/python.zip",
                      "Missing data/runtime/python.zip",
                    )}
              </small>
              {Object.entries(state.plugins).map(([k, v]) => (
                <div className="tile" key={k}>
                  <Switch
                    label={"@" + k}
                    value={s.plugins.includes(k)}
                    change={() => change({ plugins: toggle(s.plugins, k) })}
                  />
                  <small>{v.description}</small>
                  <pre>{JSON.stringify(v.schema, null, 2)}</pre>
                </div>
              ))}
              <button onClick={() => refresh()}>
                <RefreshCw />
                {t("Обновить", "Refresh")}
              </button>
            </>
          )}
          {tab === 4 && (
            <>
              <Switch
                label={t(
                  "Подключать инструкции к модели",
                  "Apply instructions to model",
                )}
                value={s.rules}
                change={(rules) => change({ rules })}
              />
              <select value={scope} onChange={(e) => area(e.target.value)}>
                <option value="global">
                  {t("Глобальные правила", "Global rules")}
                </option>
                <option value="workspace">Agent.md</option>
                <option value="AGENTS">AGENTS.md</option>
              </select>
              <CodeMirror
                theme="dark"
                height="180px"
                value={rules[scope]}
                extensions={[markdown()]}
                onChange={(v) => write({ ...rules, [scope]: v })}
              />
              <Rich text={rules[scope]} />
              <button
                onClick={async () => {
                  await api("rules", { scope, text: rules[scope] });
                  await refresh();
                  warn(t("Инструкции записаны", "Instructions saved"));
                }}
              >
                {t("Записать файл", "Write file")}
              </button>
            </>
          )}
        </>
      )}
      <button className="primary" onClick={apply}>
        <Save />
        {panel === "models" && selectable
          ? t("Сохранить и выбрать", "Save and select")
          : t("Сохранить", "Save")}
      </button>
    </>
  );
}

interface McpProps {
  x: Server;
  connected?: boolean;
  commit: () => Promise<void>;
  update: (p: Partial<Server>) => void;
  remove: () => void;
}

function Mcp(props: McpProps) {
  const { x, connected, update } = props;
  const t = useLang();
  return (
    <div className="tile">
      <Switch
        label={
          x.id +
          " · " +
          (connected ? t("Подключён", "Connected") : t("Нет связи", "Offline"))
        }
        value={x.enabled}
        change={(enabled) => update({ enabled })}
      />
      <div className="grid">
        <input value={x.id} onChange={(e) => update({ id: e.target.value })} />
        <select
          value={x.kind}
          onChange={(e) => update({ kind: e.target.value, allowed: [] })}
        >
          {["stdio", "http", "sse"].map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </div>
      <input
        placeholder={x.kind === "stdio" ? t("Команда", "Command") : "https://…"}
        value={x.address}
        spellCheck={false}
        onChange={(e) => update({ address: e.target.value, allowed: [] })}
      />
      {x.kind !== "stdio" && (
        <small>
          {t(
            "Для удалённого сервера нужен HTTPS. HTTP доступен только для localhost, 127.0.0.1 и [::1].",
            "Remote servers require HTTPS. HTTP is limited to localhost, 127.0.0.1 and [::1].",
          )}
        </small>
      )}
      {x.kind === "stdio" && (
        <textarea
          placeholder={t(
            "По одному аргументу на строку",
            "One argument per line",
          )}
          value={x.args.join("\n")}
          onChange={(e) =>
            update({
              args: e.target.value ? e.target.value.split("\n") : [],
              allowed: [],
            })
          }
        />
      )}
      <McpSession key={JSON.stringify([x.id, endpoint(x)])} {...props} />
    </div>
  );
}

// При смене получателя сбрасываем вместе секреты, журнал и список инструментов.
function McpSession({ x, commit, update, remove }: McpProps) {
  const t = useLang(),
    [ins, set] = useState<{
      tools: { name: string }[];
      prompts: unknown[];
      resources: unknown[];
    }>();
  const [logs, log] = useState("");
  useEffect(() => {
    if (!ins || !x.enabled) return;
    const tick = () =>
      api<string>("mcp/" + encodeURIComponent(x.id) + "/logs")
        .then(log)
        .catch(warn);
    tick();
    const id = setInterval(tick, 1200);
    return () => clearInterval(id);
  }, [ins, x.enabled, x.id]);
  return (
    <>
      <Secrets target={x} commit={commit} />
      <div className="row">
        <button
          disabled={!x.enabled}
          onClick={async () => {
            await commit();
            set(await api("mcp", { id: x.id, expected: endpoint(x) }));
          }}
        >
          {t("Подключить и проверить", "Connect and inspect")}
        </button>
        <button onClick={remove}>
          <Trash2 />
        </button>
      </div>
      {logs && <Console lines={[logs]} />}
      {ins && (
        <>
          {ins.tools.map((k) => (
            <Switch
              key={k.name}
              label={k.name}
              value={x.allowed.includes(k.name)}
              change={() => update({ allowed: toggle(x.allowed, k.name) })}
            />
          ))}
          <pre>{JSON.stringify(ins, null, 2)}</pre>
        </>
      )}
    </>
  );
}
