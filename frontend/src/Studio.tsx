import { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleStop,
  Database,
  Download,
  FileText,
  FlaskConical,
  GraduationCap,
  MessagesSquare,
  Pause,
  Play,
  Plus,
  Save,
  Settings2,
  Sparkles,
  Upload,
  X,
  Zap,
} from "lucide-react";
import {
  api,
  request,
  size,
  upload,
  useLang,
  warn,
  type State,
  type Provider,
} from "./api";
import { StudioRelease } from "./Brand";
import { Console } from "./Rich";
import StudioChat, { type StudioProps } from "./StudioChat";
import "./studio.css";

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

function Curve({ points }: { points: number[][] }) {
  const max = Math.max(
    0.0001,
    ...points.flatMap((p) => p.slice(1)).filter(Number.isFinite),
  );
  return (
    <svg
      viewBox="0 0 600 100"
      style={{ width: "100%" }}
      role="img"
      aria-label="Loss"
    >
      {[1, 2, 3].map((k, i) => (
        <polyline
          key={k}
          stroke={["#68637c", "#c3aeff", "#84dfbe"][i]}
          strokeWidth="2"
          fill="none"
          points={points
            .map((p, j) =>
              Number.isFinite(p[k])
                ? (j * 600) / (points.length - 1) +
                  "," +
                  (98 - (94 * p[k]) / max)
                : "",
            )
            .join(" ")}
        />
      ))}
    </svg>
  );
}

interface ProgressData {
  phase: string;
  stage?: string;
  log: string[];
  job_id?: string;
  mode?: string;
  completed?: number;
  total?: number;
  error?: string;
  loss?: number;
  validation?: number;
  accuracy?: number;
  file?: string;
  curve?: number[][];
  epoch?: number;
  teacher?: string;
  student?: string;
  calls?: number;
  budget?: number;
  attempted?: number;
  accepted?: number;
  skipped?: number;
  average_score?: number;
  adapter?: string;
  bootstrap?: boolean;
  last_pair?: RecordRow;
  best?: number;
  baseline?: number;
  best_epoch?: number;
  best_loss?: number;
}
type RecordRow = {
  question?: string;
  answer?: string;
  draft?: string;
  student?: string;
  critique?: string;
  score?: number;
  reference?: string;
  text?: string;
  truncated?: boolean;
};
type Page = {
  items: RecordRow[];
  more: boolean;
  size: number;
  revision: string;
};
type ReviewState = "clean" | "dirty" | "saving";

function Preview({
  file,
  onSaved,
  onReview,
  canLeave,
  tryQuestion,
  version,
}: {
  file: string;
  onSaved: (name: string) => void;
  onReview: (state: ReviewState) => void;
  canLeave: () => boolean;
  tryQuestion: (question: string) => void;
  version?: number;
}) {
  const t = useLang();
  const [data, set] = useState<Page & { offset: number }>(),
    [requested, pos] = useState(0),
    [attempt, retry] = useState(0),
    [failure, fail] = useState(""),
    [saving, save] = useState(false);
  const [excluded, exclude] = useState<number[]>([]);
  const [edits, edit] = useState<Record<number, RecordRow>>({});
  const revision = useRef("");
  const dirty = excluded.length > 0 || Object.keys(edits).length > 0;
  useEffect(() => {
    onReview(saving ? "saving" : dirty ? "dirty" : "clean");
  }, [dirty, saving, onReview]);
  useEffect(() => () => onReview("clean"), [onReview]);
  useEffect(() => {
    const c = new AbortController();
    fail("");
    request(
      "studio/dataset?name=" +
        encodeURIComponent(file) +
        "&offset=" +
        requested,
      undefined,
      c.signal,
    )
      .then((r) => r.json())
      .then((page) => {
        if (c.signal.aborted) return;
        if (
          version == null &&
          revision.current &&
          revision.current !== page.revision
        ) {
          fail(
            t("Файл изменился. Открой его заново.", "File changed. Reopen it."),
          );
          return;
        }
        if (!page.revision) {
          exclude([]);
          edit({});
        }
        revision.current = page.revision;
        set({ ...page, offset: requested });
      })
      .catch((e) => {
        if (!c.signal.aborted) fail(e.message);
      });
    return () => c.abort();
  }, [file, requested, version, attempt]);
  const issue = failure && (
    <div className="row" role="alert">
      <small className="error">{failure}</small>
      <button
        type="button"
        onClick={() => {
          if (revision.current || canLeave()) retry(attempt + 1);
        }}
      >
        {t("Повторить", "Retry")}
      </button>
    </div>
  );
  if (!data || (!failure && data.offset !== requested))
    return issue || <small>{t("Читаю примеры…", "Loading samples…")}</small>;
  const { offset } = data;
  const items = data.items.map((row, i) => ({ ...row, ...edits[offset + i] }));
  const selected = items.filter(
    (r, i) =>
      !excluded.includes(offset + i) &&
      !r.truncated &&
      r.question?.trim() &&
      r.answer?.trim(),
  );
  const invalid = Object.entries(edits).some(
    ([i, row]) =>
      !excluded.includes(Number(i)) &&
      (!row.question?.trim() || !row.answer?.trim()),
  );
  const change = (i: number, patch: RecordRow) => {
    const { question, answer } = { ...items[i], ...patch };
    const original = data.items[i];
    const next = { ...edits };
    if (question === original.question && answer === original.answer)
      delete next[offset + i];
    else next[offset + i] = { question, answer };
    edit(next);
  };
  const full = !!data.revision;
  const move = (to: number) => {
    if (!full && !canLeave()) return;
    pos(to);
    if (to === requested) retry(attempt + 1);
  };
  const changes = {
    ...edits,
    ...Object.fromEntries(excluded.map((i) => [i, null])),
  };
  return (
    <div className="inspection stack">
      {issue}
      <div className="row">
        <strong>{t("Проверка примеров", "Review examples")}</strong>
        <small>
          {Math.ceil(data.size / 1024)} {t("КБ", "KB")}
        </small>
        <button
          type="button"
          className="end"
          disabled={saving || !offset}
          aria-label={t("Предыдущие примеры", "Previous examples")}
          onClick={() => move(offset - 10)}
        >
          <ChevronLeft />
        </button>
        <small>
          {offset + Number(!!data.items.length)}–{offset + data.items.length}
        </small>
        <button
          type="button"
          disabled={saving || !data.more}
          aria-label={t("Следующие примеры", "Next examples")}
          onClick={() => move(offset + 10)}
        >
          <ChevronRight />
        </button>
      </div>
      {!data.items.length && (
        <small>
          {t("В файле нет примеров.", "File contains no examples.")}
        </small>
      )}
      {items.map((r, i) => (
        <details key={offset + i} inert={saving}>
          <summary>
            <ChevronRight />
            <span>{r.question || r.text}</span>
            {r.score != null && <b className="end">{r.score}/100</b>}
          </summary>
          <div className="stack">
            {r.text ? (
              <pre>{r.text}</pre>
            ) : (
              <>
                <label>
                  {t("Вопрос", "Question")}
                  <textarea
                    readOnly={r.truncated || version != null}
                    maxLength={32000}
                    value={r.question}
                    onChange={(e) => change(i, { question: e.target.value })}
                  />
                </label>
                {r.student && (
                  <small>
                    {t("Ученик", "Student")} · {r.student}
                  </small>
                )}
                {r.draft && (
                  <small>
                    {t("Черновик", "Draft")} · {r.draft}
                  </small>
                )}
                {r.reference && (
                  <small>
                    {t("Эталон", "Reference")} · {r.reference}
                  </small>
                )}
                {r.critique && (
                  <small>
                    {t("Разбор", "Review")} · {r.critique}
                  </small>
                )}
                <label>
                  {t("Целевой ответ", "Target answer")}
                  <textarea
                    readOnly={r.truncated || version != null}
                    maxLength={32000}
                    value={r.answer}
                    onChange={(e) => change(i, { answer: e.target.value })}
                  />
                </label>
                {!r.truncated && version == null && (
                  <div className="row">
                    <Switch
                      label={t("Включить в копию", "Include in copy")}
                      value={!excluded.includes(offset + i)}
                      change={(v) =>
                        exclude(
                          v
                            ? excluded.filter((k) => k !== offset + i)
                            : [...excluded, offset + i],
                        )
                      }
                    />
                    <button
                      type="button"
                      onClick={() => tryQuestion(r.question!)}
                    >
                      <MessagesSquare />
                      {t("Проверить в чате", "Test in chat")}
                    </button>
                  </div>
                )}
              </>
            )}
            {r.truncated && (
              <small>
                {t(
                  "Слишком длинная запись. Показано начало.",
                  "Long record. Showing beginning only.",
                )}
              </small>
            )}
          </div>
        </details>
      ))}
      {version != null && (
        <small>
          {t(
            "Редактирование откроется после завершения записи.",
            "Editing unlocks when generation finishes.",
          )}
        </small>
      )}
      {version == null && data.items.some((x) => x.question) && (
        <>
          <small>
            {t(
              full
                ? "В копию войдут пары со всех страниц с учётом правок и исключений. Сохрани её перед обучением."
                : "Для импортированного файла в копию попадут выбранные пары этой страницы. Сохрани их перед переходом.",
              full
                ? "The copy includes pairs from all pages with your edits and exclusions. Save it before training."
                : "For imported files, only selected pairs on this page are copied. Save before changing pages.",
            )}
          </small>
          {invalid && (
            <small className="error">
              {t(
                "Дополни пустые поля или исключи пару.",
                "Fill in blank fields or exclude the pair.",
              )}
            </small>
          )}
          <button
            type="button"
            className="saveCopy"
            disabled={saving || invalid || (!full && !selected.length)}
            onClick={async () => {
              save(true);
              try {
                const r = full
                  ? await api<{ name: string }>("studio/revise", {
                      name: file,
                      revision: data.revision,
                      edits: changes,
                    })
                  : await api<{ name: string }>("studio/dataset", {
                      pairs: selected.map(({ question, answer }) => ({
                        question,
                        answer,
                      })),
                    });
                onSaved(r.name);
              } catch (e) {
                warn(e);
              } finally {
                save(false);
              }
            }}
          >
            <Save />
            {saving
              ? t("Сохраняю…", "Saving…")
              : t("Сохранить копию", "Save copy")}{" "}
            {full
              ? excluded.length
                ? " · −" + excluded.length
                : ""
              : " · " + selected.length}
          </button>
          {dirty && (
            <button
              type="button"
              disabled={saving}
              onClick={() => {
                if (!canLeave()) return;
                exclude([]);
                edit({});
              }}
            >
              {t("Сбросить правки", "Discard edits")}
            </button>
          )}
        </>
      )}
    </div>
  );
}

const terminal = ["idle", "failed", "done", "early", "retained", "stopped"];
const providerLabel = (p: Provider) =>
  p.name === p.model ? p.name : p.name + " · " + p.model;
const isApi = (p: Provider) => !["mini", "local"].includes(p.kind);
const canUse = (p: Provider, s: State) =>
  !!p.model.trim() &&
  (p.kind === "local" ? s.local : p.kind === "mini" ? s.model : !!p.url.trim());
const dl = (name: string, label: string) => (
  <a href={"/api/download?name=" + encodeURIComponent(name)} download>
    <Download />
    {label}
  </a>
);

function Profile({
  state,
  student,
  refresh,
  tryStudent,
  choose,
}: {
  state: State;
  student: Provider;
  tryStudent: () => void;
  choose: (file: string) => void;
  refresh: () => Promise<void>;
}) {
  const t = useLang();
  const profile = state.profiles?.[student.id];
  const files = state.datasets
    .filter((n) => /^(coach|self|distill|curated)-\d+\.jsonl$/.test(n))
    .sort((a, b) => b.split("-")[1].localeCompare(a.split("-")[1]));
  const [chosen, select] = useState(profile?.file || ""),
    [text, write] = useState(profile?.instruction || ""),
    [pending, wait] = useState(false);
  const file = chosen || files[0] || "";
  async function save(enabled: boolean) {
    if (
      enabled &&
      !confirm(
        t(
          "Инструкция и подходящие примеры будут отправляться модели в чате. Подключить?",
          "Instructions and matching examples will be sent to this model in chat. Enable?",
        ),
      )
    )
      return;
    wait(true);
    try {
      await api("studio/profile", {
        provider: student.id,
        model: student.model,
        url: student.url,
        file: enabled ? file : "",
        instruction: enabled ? text : "",
      });
      await refresh();
    } catch (e) {
      warn(e);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="studioInset stack">
      <strong>{t("Профиль API-ученика", "API student profile")}</strong>
      <small>
        {t(
          "Веса на сервере провайдера не меняются. После проверки подключи инструкцию и до трёх близких примеров к новым сообщениям этой модели.",
          "Remote weights stay unchanged. After review, enable instructions and up to three related examples per new chat message for this model.",
        )}
      </small>
      {profile && (
        <small className="good">
          {t("Активен", "Active")} · {profile.file}
        </small>
      )}
      <select
        aria-label={t("Примеры профиля", "Profile examples")}
        value={file}
        onChange={(e) => select(e.target.value)}
      >
        {!files.length && (
          <option value="">
            {t("Сначала создай примеры", "Generate samples first")}
          </option>
        )}
        {files.map((n) => (
          <option key={n}>{n}</option>
        ))}
      </select>
      <textarea
        aria-label={t("Инструкция для чата", "Chat instructions")}
        maxLength={4000}
        placeholder={t(
          "Как ученик должен отвечать в чате",
          "How the student should respond in chat",
        )}
        value={text}
        onChange={(e) => write(e.target.value)}
      />
      <div className="row profileControls">
        <button
          type="button"
          disabled={pending || !file || !files.includes(file)}
          onClick={() => choose(file)}
        >
          <FileText />
          {t("Проверить примеры", "Review samples")}
        </button>
        <button
          type="button"
          disabled={pending || !file || !files.includes(file)}
          onClick={() => save(true)}
        >
          <Check />
          {t("Применить к чату", "Apply to chat")}
        </button>
        {profile && (
          <button type="button" disabled={pending} onClick={() => save(false)}>
            {t("Отключить", "Disable")}
          </button>
        )}
        {profile && (
          <button type="button" onClick={tryStudent}>
            <MessagesSquare />
            {t("Чат с учеником", "Chat with student")}
          </button>
        )}
      </div>
    </div>
  );
}

function Monitor({
  job,
  state,
  choose,
  connected,
  refresh,
}: {
  job: ProgressData;
  state: State;
  choose: (name: string) => void;
  connected: boolean;
  refresh: () => Promise<void>;
}) {
  const t = useLang(),
    live = !terminal.includes(job.phase);
  const stages: Record<string, string> = {
    idle: t("Ожидание", "Idle"),
    setup: t("Подготовка", "Setup"),
    distill: t("Дистилляция", "Distilling"),
    self: t("Генерация", "Generating"),
    coach: t("Урок", "Coaching"),
    train: t("Обучение", "Training"),
    training: t("Обучение", "Training"),
    valid: t("Валидация", "Validating"),
    checking: t("Проверка", "Checking"),
    paused: t("Пауза", "Paused"),
    done: t("Готово", "Done"),
    failed: t("Ошибка", "Failed"),
    stopped: t("Остановлено", "Stopped"),
    retained: t("Сохранена предыдущая версия", "Previous version kept"),
    early: t("Досрочное завершение", "Early stop"),
    publishing: t("Сохранение", "Saving"),
    saving: t("Сохранение", "Saving"),
    example: t("Создание задания", "Creating exercise"),
    student: t("Ответ ученика", "Student attempt"),
    review: t("Проверка учителем", "Teacher review"),
    saved: t("Запись примера", "Saving example"),
  };
  const generating = job.mode && job.stage !== "weights";
  const count = generating
    ? (job.accepted || 0) + (job.skipped || 0)
    : job.completed || 0;
  const metrics =
    job.phase === "idle"
      ? [
          [t("Датасеты", "Datasets"), state.datasets.length],
          [t("Одобренные", "Approved"), state.feedback],
          [t("Адаптеры", "Adapters"), state.adapters.length],
          [
            t("Модели API", "API models"),
            state.settings.providers.filter((p) => isApi(p) && canUse(p, state))
              .length,
          ],
        ]
      : generating
        ? [
            [t("Принято", "Accepted"), job.accepted || 0],
            [t("Пропущено", "Skipped"), job.skipped || 0],
            [
              t("Средняя оценка", "Mean score"),
              job.average_score == null ? "—" : job.average_score + "/100",
            ],
            [t("Вызовы", "Calls"), (job.calls || 0) + " / " + job.budget],
          ]
        : [
            [t("Эпоха", "Epoch"), job.epoch || "—"],
            ["Loss", job.loss?.toFixed(4) ?? "—"],
            [t("Валидация", "Validation"), job.validation?.toFixed(4) ?? "—"],
            [
              t("Точность", "Accuracy"),
              job.accuracy == null
                ? "—"
                : (job.accuracy * 100).toFixed(1) + "%",
            ],
          ];
  return (
    <div className="monitor">
      <div className="row">
        <Activity />
        <strong>
          {live || job.phase === "idle"
            ? t("Ход работы", "Run monitor")
            : t("Последнее задание", "Last run")}
        </strong>
        <i className={"end dot" + (live ? " liveDot" : "")} />
      </div>
      <div className="row statusLine">
        <strong aria-live="polite">{stages[job.phase] || job.phase}</strong>
        <small className="end">
          {count} / {job.total || 0}
        </small>
      </div>
      <progress value={count} max={job.total || 1} />
      {!connected && (
        <small className="error">
          {t("Восстановление соединения…", "Reconnecting…")}
        </small>
      )}
      {generating && live && job.stage && <small>{stages[job.stage]}</small>}
      {job.teacher && (
        <small>
          {job.teacher}
          {job.student ? " → " + job.student : ""}
        </small>
      )}
      <div className="jobMetrics">
        {metrics.map(([label, value]) => (
          <div key={label}>
            <small>{label}</small>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      {job.curve && job.curve.length > 1 && <Curve points={job.curve} />}
      {live && (
        <div className="row">
          <button
            onClick={() =>
              api(
                "job/" + (job.phase === "paused" ? "resume" : "pause"),
                {},
              ).catch(warn)
            }
          >
            {job.phase === "paused" ? <Play /> : <Pause />}
            {job.phase === "paused"
              ? t("Продолжить", "Resume")
              : t("Пауза", "Pause")}
          </button>
          <button
            className="danger"
            onClick={() => api("job/stop", {}).catch(warn)}
          >
            <CircleStop />
            {t("Остановить", "Stop")}
          </button>
        </div>
      )}
      {job.error && <p className="error">{job.error}</p>}
      {job.file && (
        <div className="studioInset stack">
          <small>
            {job.file} · {t("Пар в файле", "Pairs in file")} —{" "}
            {job.accepted ?? job.completed}
          </small>
          <div className="row">
            {dl(job.file, "JSONL")}
            <button className="end" onClick={() => choose(job.file!)}>
              {t("Открыть датасет", "Open dataset")}
              <ArrowRight />
            </button>
          </div>
        </div>
      )}
      {job.last_pair && (
        <details className="studioInset pairSummary">
          <summary>
            {t("Последний пример", "Latest sample")} · {job.last_pair.score}/100
          </summary>
          <div className="stack">
            <strong>{job.last_pair.question}</strong>
            <span>{job.last_pair.answer}</span>
            <small>{job.last_pair.critique}</small>
          </div>
        </details>
      )}
      {!!job.best_epoch && (
        <small>
          {t("Лучшая эпоха", "Best epoch")} {job.best_epoch} · Loss{" "}
          {(job.best_loss ?? job.best)?.toFixed(4)}
          {job.baseline != null &&
            " · " +
              t("до обучения", "before training") +
              " " +
              job.baseline.toFixed(4)}
        </small>
      )}
      {job.adapter && (
        <button
          disabled={state.adapter === job.adapter}
          onClick={async () => {
            await api("adapter", { name: job.adapter });
            await refresh();
          }}
        >
          <Check />
          {state.adapter === job.adapter
            ? t("Активен", "Active")
            : t("Включить адаптер", "Enable adapter")}{" "}
          · {job.adapter}
        </button>
      )}
      {state.model && dl("weights", t("Скачать веса", "Download weights"))}
      {job.phase === "idle" && (
        <small>
          {t(
            "Создай примеры в генераторе или сохрани диалог из ИИ-чата. Затем проверь ответы и запусти обучение.",
            "Generate samples or save a conversation from AI chat. Review the answers, then start training.",
          )}
        </small>
      )}
      <small>{t("Журнал", "Log")}</small>
      <Console lines={job.log} />
    </div>
  );
}
export default function Studio(props: StudioProps) {
  const { state, health, open, close, refresh, covered, notice } = props;
  const t = useLang();
  const modal = useRef<HTMLDialogElement>(null);
  const [chat, setChat] = useState(false);
  const providers = state.settings.providers;
  const active = providers.filter((p) => canUse(p, state));
  const teachers = active.filter((p) => p.kind !== "mini");
  const apiTeachers = teachers.filter(isApi);
  const defaults = {
    source: "file",
    query: "",
    file: state.datasets[0] || "",
    teacher: "",
    teacher_model: "",
    student: "mini",
    ref: "HEAD",
    split: "train",
    count: 3,
    epochs: 1,
    batch: 4,
    rate: 0.0003,
    width: 128,
    layers: 2,
    heads: 4,
    dim: 128,
    validate_set: true,
    resume: true,
    base_adapter: state.adapter || "",
    follow: false,
    finetune: false,
    lora: false,
    min_score: 0,
    selected: [] as string[],
  };
  const [j, set] = useState({
    ...defaults,
    lora:
      state.local &&
      !state.model &&
      !!defaults.file &&
      !defaults.file.toLowerCase().endsWith(".txt"),
    width: state.local && !state.model ? 512 : 128,
  });
  const saved = useRef(new Map<string, typeof defaults>());
  const upd = (patch: Partial<typeof j>) =>
    set((old) => ({ ...old, ...patch }));
  const [preview, pages] = useState<{
    pages: { url: string; title: string; text: string }[];
    errors: string[];
  }>();
  const [paths, show] = useState<string[]>([]),
    [pending, waiting] = useState(false),
    [connected, connect] = useState(false);
  const [job, status] = useState<ProgressData>({ phase: "idle", log: [] });
  const recent = useRef("");
  const [inspect, read] = useState(false);
  const [review, setReview] = useState<ReviewState>("clean");
  const [uploading, setUploading] = useState(false);
  const saving = review === "saving" || uploading;
  const canLeave = () => {
    if (saving) {
      warn(
        t(
          "Дождитесь сохранения датасета.",
          "Wait for the dataset to finish saving.",
        ),
      );
      return false;
    }
    return (
      review !== "dirty" ||
      confirm(
        t(
          "Отменить несохранённые правки и исключения? Чтобы оставить их, нажмите «Отмена» и сохраните копию.",
          "Discard unsaved edits and exclusions? To keep them, cancel and save a copy.",
        ),
      )
    );
  };
  const closeStudio = () => {
    if (canLeave()) close();
  };
  useEffect(() => {
    if (!saving && review !== "dirty") return;
    const protect = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = true;
    };
    window.addEventListener("beforeunload", protect);
    return () => window.removeEventListener("beforeunload", protect);
  }, [saving, review]);
  const [error, setError] = useState("");
  const live = !terminal.includes(job.phase);
  useEffect(() => {
    const s = new EventSource("/api/job");
    s.onmessage = (e) => {
      const x: ProgressData = JSON.parse(e.data);
      status(x);
      connect(true);
      if (
        terminal.includes(x.phase) &&
        x.phase !== "idle" &&
        recent.current !== x.job_id
      ) {
        recent.current = x.job_id || "";
        refresh().catch(warn);
      }
    };
    s.onerror = () => connect(false);
    return () => s.close();
  }, []);
  useEffect(() => {
    const dialog = modal.current;
    if (!dialog) return;
    if (chat || covered) dialog.close();
    else if (!dialog.open) dialog.showModal();
  }, [chat, covered]);
  // Ответ на предыдущий запрос не должен менять выбор в другом источнике.
  const lookup = useRef<AbortController | null>(null);
  const [looking, setLooking] = useState(false);
  useEffect(() => () => lookup.current?.abort(), []);
  function resetLookup() {
    lookup.current?.abort();
    lookup.current = null;
    setLooking(false);
    pages(undefined);
    show([]);
    setError("");
  }
  async function inspectSource() {
    if (pending || lookup.current) return;
    resetLookup();
    upd({ selected: [] });
    const c = new AbortController();
    lookup.current = c;
    setLooking(true);
    try {
      const response = await request(j.source, j, c.signal);
      const result = await response.json();
      if (c.signal.aborted) return;
      if (j.source === "web") {
        const snapshot: NonNullable<typeof preview> = result;
        pages(snapshot);
        upd({ selected: snapshot.pages.map((x) => x.url) });
      } else {
        show(result.files);
        upd({ ref: result.sha });
      }
    } catch (e) {
      if (!c.signal.aborted)
        setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (lookup.current === c) {
        lookup.current = null;
        setLooking(false);
      }
    }
  }
  const solo = j.source === "self",
    coach = j.source === "coach",
    dist = j.source === "distill";
  const generating = solo || coach || dist;
  const choices = coach ? apiTeachers : teachers;
  const teacher = choices.find((p) => p.id === j.teacher);
  const teacherName = j.teacher_model.trim() || teacher?.model || "";
  const studentList = providers.filter(
    (p) =>
      (canUse(p, state) || (coach && p.kind === "mini")) &&
      (coach ||
        ["mini", "local", "ollama", "llama", "lmstudio", "localai"].includes(
          p.kind,
        )) &&
      !(
        teacher &&
        p.model.trim() === teacherName.trim() &&
        p.url.replace(/\/+$/, "") === teacher.url.replace(/\/+$/, "")
      ),
  );
  const student = studentList.find((p) => p.id === j.student);
  const remote = student && isApi(student);
  const bootstrap = coach && student?.kind === "mini" && !state.model;
  const budget = j.count * (solo || bootstrap ? 2 : 3);
  const max = dist ? 50 : generating ? 500 : j.source === "web" ? 20 : 50000;
  const invalid =
    ((!generating || j.finetune) &&
      ((!j.lora && (!j.heads || j.dim % j.heads !== 0)) ||
        !j.rate ||
        !j.epochs ||
        j.width < 16)) ||
    (j.source === "file" && (!j.file || review !== "clean" || uploading)) ||
    (j.source === "feedback" && !state.feedback) ||
    (j.source === "web" && (!preview || !j.selected.length)) ||
    (j.source === "github" && (!paths.length || !j.selected.length)) ||
    (j.source === "hf" && !j.query.trim()) ||
    (generating &&
      (!teacher ||
        !j.query.trim() ||
        (!solo && !student) ||
        j.min_score < 0 ||
        j.min_score > 100 ||
        (bootstrap && !j.finetune))) ||
    (["self", "distill", "coach", "hf", "web"].includes(j.source) &&
      (!Number.isInteger(j.count) || j.count > max || j.count < 1));
  function tab(k: string, file?: string, savedCopy = false) {
    if (j.source === k && !file) return;
    if (k === "file" && j.source === k && file === j.file) {
      read(true);
      return;
    }
    if (!savedCopy && !canLeave()) return;
    saved.current.set(j.source, j);
    const target = state.local ? "local" : "mini";
    let next = saved.current.get(k) || { ...defaults, source: k };
    if (!saved.current.has(k)) {
      if (k === "self")
        next = {
          ...next,
          teacher:
            teachers.find((x) => x.id === props.provider.id)?.id ||
            teachers[0]?.id ||
            "",
        };
      if (k === "coach")
        next = {
          ...next,
          teacher: apiTeachers[0]?.id || "",
          student: target,
          lora: state.local,
          finetune: true,
          width: state.local ? 512 : 128,
        };
      if (k === "distill")
        next = {
          ...next,
          student: state.model ? "mini" : target,
          lora: !state.model && state.local,
        };
      if (k === "file" && state.local && !state.model)
        next = { ...next, lora: true, width: 512 };
    }
    if (file)
      next = {
        ...next,
        file,
        split: "train",
        lora: next.lora && !file.toLowerCase().endsWith(".txt"),
      };
    set({ ...next, selected: [] });
    resetLookup();
    read(!!file);
    modal.current?.scrollTo(0, 0);
    modal.current?.querySelector(".studioForm")?.scrollTo(0, 0);
  }
  function choose(file: string) {
    tab("file", file);
    refresh().catch(warn);
  }
  function openCopy(file: string) {
    tab("file", file, true);
    refresh().catch(warn);
  }
  const testQuestion = (value: string) => {
    setChat(true);
    requestAnimationFrame(() => props.editor.current?.append(value));
  };
  const labels: Record<string, string> = {
    file: t("Датасет", "Dataset"),
    feedback: t("Одобренные", "Approved") + " · " + state.feedback,
    web: t("Веб-страницы", "Web pages"),
    github: "GitHub",
    hf: "Hugging Face",
  };
  const top = [
    ["file", Database, t("Обучение", "Training")],
    ["self", Sparkles, t("Генератор", "Generator")],
    ["coach", Zap, t("Обучение по API", "API training")],
    ["distill", FlaskConical, t("Дистилляция", "Distillation")],
    ["chat", MessagesSquare, t("ИИ-чат", "AI chat")],
  ] as const;
  const parameters = {
    epochs: t("Эпохи", "Epochs"),
    batch: t("Пакет", "Batch"),
    rate: t("Скорость обучения", "Learning rate"),
    width: t("Контекст", "Context"),
    dim: t("Эмбеддинг", "Embedding"),
    layers: t("Слои", "Layers"),
    heads: t("Головы", "Heads"),
    count: t("Количество", "Count"),
    min_score: t("Порог оценки", "Min. score"),
  };
  const bounds = {
    epochs: [1, 100],
    batch: [1, 64],
    rate: [0.000001, 0.01],
    width: [16, 4096],
    dim: [16, 512],
    layers: [1, 8],
    heads: [1, 16],
    count: [1, max],
    min_score: [0, 100],
  };
  const num = (k: keyof typeof parameters) => (
    <label key={k}>
      {parameters[k]}
      <input
        type="number"
        min={bounds[k][0]}
        max={bounds[k][1]}
        step={k === "rate" ? "any" : 1}
        value={j[k]}
        onChange={(e) => {
          if (k === "count" && j.source === "web") resetLookup();
          upd({ [k]: Number(e.target.value) });
        }}
      />
    </label>
  );
  const launch = async () => {
    if (pending || invalid || live) return;
    if (
      (!generating || j.finetune) &&
      !j.lora &&
      !j.resume &&
      state.model &&
      !confirm(
        t(
          "Обучить DUSHESS-AI с нуля? Текущие веса будут заменены с резервной копией.",
          "Train DUSHESS-AI from scratch? The current weights will be backed up and replaced.",
        ),
      )
    )
      return;
    if (
      generating &&
      !confirm(
        t(
          "Начать задание? Вызовов моделей без учёта повторов до ",
          "Start job? Model calls excluding retries up to ",
        ) +
          budget +
          "\n" +
          (teacher?.name || "") +
          " · " +
          teacherName +
          (solo || !student ? "" : " → " + providerLabel(student)) +
          (j.finetune
            ? t(
                "\nЗатем запустится локальное обучение.",
                "\nLocal training will follow.",
              )
            : ""),
      )
    )
      return;
    waiting(true);
    setError("");
    try {
      let job = j;
      if (j.source === "web" && preview) {
        const raw = preview.pages
          .filter((x) => j.selected.includes(x.url))
          .map((x) => JSON.stringify({ text: x.text, source: x.url }))
          .join("\n");
        const file = await upload(
          new File([raw], "web-" + Date.now() + ".jsonl"),
          "dataset",
        );
        job = { ...j, source: "file", file: file.name };
      }
      await api("job", {
        ...job,
        base_adapter:
          job.lora && (!generating || job.finetune) ? job.base_adapter : "",
      });
      modal.current?.scrollTo(0, 0);
      modal.current?.querySelector(".monitor")?.scrollTo(0, 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      waiting(false);
    }
  };
  const headline = solo
    ? t("Датасет от учителя", "Teacher-generated dataset")
    : coach
      ? t("Обучение с наставником", "Mentored training")
      : dist
        ? t("Учитель и ученик", "Teacher and student")
        : t("Обучение модели", "Model training");
  return (
    <>
      {chat && (
        <StudioChat
          {...props}
          close={closeStudio}
          back={(file) => {
            setChat(false);
            if (file) choose(file);
          }}
        />
      )}
      <dialog
        ref={modal}
        className="glass studioWindow"
        aria-labelledby="studioTitle"
        onCancel={(e) => {
          e.preventDefault();
          closeStudio();
        }}
        onClick={(e) => {
          if (e.target === modal.current) closeStudio();
        }}
      >
        <div className="dialogBody studioBody">
          <div className="row heading">
            <span className="labIcon">
              <GraduationCap />
            </span>
            <h2 id="studioTitle">{t("Студия", "Studio")}</h2>
            <StudioRelease />
            <small className="end">
              {health?.gpu || "CPU"} · {size(health?.ram)} /{" "}
              {size(health?.total)} GB
            </small>
            <button title={t("Закрыть", "Close")} onClick={closeStudio}>
              <X />
            </button>
          </div>
          <div className="labTabs">
            {top.map(([k, Icon, title]) => (
              <button
                key={k}
                aria-pressed={(generating ? j.source : "file") === k}
                className={
                  (generating ? j.source : "file") === k ? "chosen" : ""
                }
                onClick={() => (k === "chat" ? setChat(true) : tab(k))}
              >
                <Icon />
                {title}
              </button>
            ))}
          </div>
          <div className="studioLayout">
            <form
              className="studioForm stack"
              onSubmit={(e) => e.preventDefault()}
            >
              <h3>{headline}</h3>
              {!generating && (
                <div className="tabs">
                  {Object.entries(labels).map(([k, title]) => (
                    <button
                      type="button"
                      aria-pressed={j.source === k}
                      className={j.source === k ? "chosen" : ""}
                      key={k}
                      onClick={() => tab(k)}
                    >
                      {title}
                    </button>
                  ))}
                </div>
              )}
              {generating && (
                <>
                  <small>
                    {solo
                      ? t(
                          "Одна модель составляет вопросы и ответы. Вторым запросом она проверяет черновик, исправляет ошибки и сохраняет пару в JSONL.",
                          "One model drafts a pair, then verifies and corrects it in a separate request. Results are saved as JSONL.",
                        )
                      : coach
                        ? t(
                            "Учитель ставит задачу, оценивает попытку и подбирает следующий урок с учётом ошибок. В датасет идёт исправленный ответ.",
                            "The teacher creates a task, grades the attempt and adapts the next lesson. Corrected answers become training targets.",
                          )
                        : t(
                            "Учитель сравнит ответ ученика с эталоном и вернёт исправленный пример.",
                            "The teacher compares the student's answer with a reference and supplies the corrected example.",
                          )}
                  </small>
                  <div className="grid">
                    <label>
                      {t("Учитель", "Teacher")}
                      <select
                        value={teacher?.id || ""}
                        onChange={(e) => {
                          const id = e.target.value;
                          upd({
                            teacher: id,
                            teacher_model: "",
                            ...(id === j.student
                              ? { student: "", finetune: false, lora: false }
                              : {}),
                          });
                        }}
                      >
                        <option value="">
                          {t("Выбрать модель", "Choose model")}
                        </option>
                        {choices.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name} ·{" "}
                            {p.id === teacher?.id ? teacherName : p.model}
                          </option>
                        ))}
                      </select>
                    </label>
                    {!solo && (
                      <label>
                        {t("Ученик", "Student")}
                        <select
                          value={student?.id || ""}
                          onChange={(e) => {
                            const p = providers.find(
                              (x) => x.id === e.target.value,
                            );
                            upd({
                              student: e.target.value,
                              lora: p?.kind === "local",
                              finetune: !!p && !isApi(p) && coach,
                              width: p?.kind === "local" ? 512 : 128,
                              resume: true,
                            });
                          }}
                        >
                          <option value="">
                            {t("Выбрать модель", "Choose model")}
                          </option>
                          {studentList.map((p) => (
                            <option key={p.id} value={p.id}>
                              {providerLabel(p)}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </div>
                  {coach && student && (
                    <small className="studentMode">
                      <GraduationCap />
                      {remote
                        ? t(
                            "Профиль API · примеры и инструкция для чата",
                            "API profile · examples and chat instructions",
                          )
                        : j.finetune
                          ? t("Локальное обучение · ", "Local training · ") +
                            (j.lora ? "Qwen LoRA" : "DUSHESS-AI")
                          : t("Только датасет", "Dataset only")}
                    </small>
                  )}
                  {teacher && isApi(teacher) && (
                    <details className="teacherOverride" key={teacher.id}>
                      <summary>
                        {t(
                          "Модель учителя для этого задания",
                          "Teacher model for this job",
                        )}{" "}
                        · {teacherName}
                      </summary>
                      <label>
                        {t("Идентификатор модели учителя", "Teacher model ID")}
                        <input
                          maxLength={256}
                          placeholder={teacher.model}
                          value={j.teacher_model}
                          onChange={(e) =>
                            upd({ teacher_model: e.target.value })
                          }
                        />
                      </label>
                      <small>
                        {t(
                          "Чтобы использовать один API для двух моделей, оставь ученика в настройках подключения, а здесь укажи другую модель учителя. Настройки чата сохранятся.",
                          "To use one endpoint for two models, keep the student in connection settings and enter a different teacher model here. Chat settings stay unchanged.",
                        )}
                      </small>
                    </details>
                  )}
                  <div className="row">
                    {!choices.length && (
                      <small>
                        {t(
                          "Сначала укажи модель и адрес в настройках подключения.",
                          "Set up a model and endpoint first.",
                        )}
                      </small>
                    )}
                    <button type="button" onClick={() => open("models")}>
                      <Plus />
                      {t("Подключить модель", "Connect model")}
                    </button>
                  </div>
                  <label>
                    {coach
                      ? t("Инструкция по обучению", "Training instructions")
                      : t("Тема и требования", "Topic and requirements")}
                    <textarea
                      className="lessonPrompt"
                      value={j.query}
                      maxLength={8000}
                      placeholder={t(
                        "Научи объяснять Python новичкам. Начни с переменных, затем перейди к циклам. Давай короткий пример и проверяй результат.",
                        "Teach beginner Python. Start with variables, then loops. Include a short example and verify the result.",
                      )}
                      onChange={(e) => upd({ query: e.target.value })}
                    />
                  </label>
                  <div className="grid">
                    {num("count")}
                    {num("min_score")}
                  </div>
                  <small>
                    {t("До ", "Up to ")}
                    {max}
                    {t(
                      " попыток. Порог применяется к оценке исходной попытки из 100. Самопроверка не гарантирует точность.",
                      " attempts. Threshold applies to the initial answer score out of 100. Self-review does not guarantee correctness.",
                    )}
                  </small>
                  <div className="callHint">
                    <Zap />
                    <small>
                      {t(
                        "Лимит вызовов без повторов — ",
                        "Maximum calls before retries — ",
                      )}
                      {budget}
                      {". "}
                      {bootstrap
                        ? t(
                            "Веса DUSHESS-AI ещё не созданы. Учитель подготовит и проверит пары для первого обучения. ",
                            "DUSHESS-AI has no weights yet. The teacher will prepare and review pairs for its first training run. ",
                          )
                        : !solo
                          ? t(
                              "Учитель получит ответ ученика. ",
                              "The teacher receives student replies. ",
                            )
                          : ""}
                      {((teacher && isApi(teacher)) || (!solo && remote)) &&
                        t(
                          "Инструкция и примеры обрабатываются через API. Возможны расходы.",
                          "The prompt and samples are processed via API. Charges may apply.",
                        )}
                    </small>
                  </div>
                  {!solo && student && !remote && !bootstrap && (
                    <Switch
                      label={t(
                        "Обучить ученика после генерации",
                        "Train student after generation",
                      )}
                      value={j.finetune}
                      change={(finetune) => upd({ finetune })}
                    />
                  )}
                  {coach && student && remote && (
                    <Profile
                      key={JSON.stringify([
                        student.id,
                        student.url,
                        student.model,
                      ])}
                      state={state}
                      student={student}
                      choose={choose}
                      tryStudent={() => {
                        props.select(student.id);
                        setChat(true);
                      }}
                      refresh={refresh}
                    />
                  )}
                </>
              )}
              {j.source === "file" && (
                <>
                  <label className="fileButton">
                    <Upload />
                    {uploading
                      ? t("Загрузка…", "Uploading…")
                      : t("Загрузить датасет", "Upload dataset")}
                    <input
                      disabled={saving}
                      type="file"
                      accept=".json,.jsonl,.txt"
                      onChange={async (e) => {
                        const f = e.target.files?.[0];
                        e.target.value = "";
                        if (!f || !canLeave()) return;
                        setUploading(true);
                        try {
                          const item = await upload(f, "dataset");
                          openCopy(item.name);
                        } catch (e) {
                          warn(e);
                        } finally {
                          setUploading(false);
                        }
                      }}
                    />
                  </label>
                  <label>
                    {t("Файл", "File")}
                    <select
                      value={j.file}
                      disabled={saving}
                      onChange={(e) => {
                        if (!canLeave()) return;
                        upd({
                          file: e.target.value,
                          split: "train",
                          lora:
                            j.lora &&
                            !e.target.value.toLowerCase().endsWith(".txt"),
                        });
                      }}
                    >
                      {!state.datasets.length && (
                        <option value="">
                          {t("Нет датасетов", "No datasets")}
                        </option>
                      )}
                      {state.datasets.map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </select>
                  </label>
                  {j.file.toLowerCase().endsWith(".txt") && (
                    <Switch
                      label={t(
                        "Пары вопрос–ответ через пустую строку",
                        "Q&A pairs separated by blank lines",
                      )}
                      value={j.split === "qa"}
                      change={(a) =>
                        upd({ split: a ? "qa" : "train", lora: false })
                      }
                    />
                  )}
                  {j.file && (
                    <div className="row">
                      <button
                        type="button"
                        aria-expanded={inspect}
                        onClick={() => read(!inspect)}
                      >
                        <FileText />
                        {t("Примеры", "Samples")}
                        <ChevronDown />
                      </button>
                      {dl(j.file, t("Скачать датасет", "Download dataset"))}
                      {review === "dirty" && (
                        <small className="pendingEdits">
                          {t("Есть несохранённые правки", "Unsaved edits")}
                        </small>
                      )}
                    </div>
                  )}
                  {(inspect || review !== "clean") && j.file && (
                    <div hidden={!inspect} inert={uploading}>
                      <Preview
                        key={
                          j.file + (job.file === j.file && live ? ":live" : "")
                        }
                        file={j.file}
                        onSaved={openCopy}
                        onReview={setReview}
                        canLeave={canLeave}
                        tryQuestion={testQuestion}
                        version={
                          job.file === j.file && live ? job.accepted : undefined
                        }
                      />
                    </div>
                  )}
                </>
              )}
              {j.source === "feedback" &&
                dl("feedback", t("Экспортировать JSONL", "Export JSONL"))}
              {!generating && ["web", "github", "hf"].includes(j.source) && (
                <textarea
                  aria-label={
                    j.source === "web"
                      ? t("Адрес страницы", "Page URL")
                      : t("Репозиторий", "Repository")
                  }
                  placeholder={
                    j.source === "web" ? "https://…" : "owner/repository"
                  }
                  value={j.query}
                  onChange={(e) => {
                    resetLookup();
                    upd({ query: e.target.value, selected: [] });
                  }}
                />
              )}
              {j.source === "web" && (
                <>
                  <Switch
                    label={t(
                      "Перейти по ссылкам внутри сайта",
                      "Follow same-site links",
                    )}
                    value={j.follow}
                    change={(follow) => {
                      resetLookup();
                      upd({ follow, selected: [] });
                    }}
                  />
                  <button
                    type="button"
                    disabled={looking || pending || !j.query.trim()}
                    onClick={inspectSource}
                  >
                    {looking ? "…" : t("Предпросмотр страниц", "Preview pages")}
                  </button>
                  {preview?.errors.map((e, i) => (
                    <small key={i}>{e}</small>
                  ))}
                  {preview?.pages.map((x) => (
                    <div className="tile" key={x.url}>
                      <Switch
                        label={x.title}
                        value={j.selected.includes(x.url)}
                        change={() =>
                          upd({ selected: toggle(j.selected, x.url) })
                        }
                      />
                      <small>{x.url}</small>
                      <details>
                        <summary>{t("Содержимое", "Content")}</summary>
                        {x.text.slice(0, 1200)}
                      </details>
                    </div>
                  ))}
                </>
              )}
              {["hf", "github"].includes(j.source) && (
                <label>
                  {j.source === "hf"
                    ? t(
                        "Конфигурация (HEAD — стандартная)",
                        "Configuration (HEAD for default)",
                      )
                    : t("Ветка или коммит", "Branch or commit")}
                  <input
                    value={j.ref}
                    onChange={(e) => {
                      resetLookup();
                      upd({ ref: e.target.value, selected: [] });
                    }}
                  />
                </label>
              )}
              {j.source === "github" && (
                <>
                  <button
                    type="button"
                    disabled={
                      looking || pending || !j.query.trim() || !j.ref.trim()
                    }
                    onClick={inspectSource}
                  >
                    {looking ? "…" : t("Список файлов", "List files")}
                  </button>
                  {paths.length > 0 && (
                    <select
                      multiple
                      aria-label={t("Файлы для обучения", "Training files")}
                      onChange={(e) =>
                        upd({
                          selected: Array.from(e.target.selectedOptions).map(
                            (x) => x.value,
                          ),
                        })
                      }
                    >
                      {paths.map((x) => (
                        <option key={x}>{x}</option>
                      ))}
                    </select>
                  )}
                </>
              )}
              {j.source === "hf" && (
                <input
                  aria-label={t("Выборка", "Split")}
                  value={j.split}
                  onChange={(e) => upd({ split: e.target.value })}
                />
              )}

              {["hf", "web"].includes(j.source) && num("count")}
              {(!generating || j.finetune) && (
                <div className="studioInset stack">
                  <div className="row">
                    <Settings2 />
                    <strong>{j.lora ? "Qwen2.5 · LoRA" : "DUSHESS-AI"}</strong>
                  </div>
                  {!generating &&
                    ["file", "feedback"].includes(j.source) &&
                    state.local &&
                    (j.source === "feedback" ||
                      !j.file.toLowerCase().endsWith(".txt")) && (
                      <Switch
                        label="LoRA · Qwen2.5"
                        value={j.lora}
                        change={(lora) =>
                          upd({ lora, width: lora ? 512 : 128 })
                        }
                      />
                    )}
                  {j.lora && state.adapters.length > 0 && (
                    <label>
                      {t("Начальные веса Qwen", "Initial Qwen weights")}
                      <select
                        value={j.base_adapter}
                        onChange={(e) => upd({ base_adapter: e.target.value })}
                      >
                        <option value="">
                          {t(
                            "Базовая модель · новый адаптер",
                            "Base model · new adapter",
                          )}
                        </option>
                        {state.adapters.map((name) => (
                          <option key={name} value={name}>
                            {name}
                            {name === state.adapter
                              ? t(" · активен", " · active")
                              : ""}
                          </option>
                        ))}
                      </select>
                      <small>
                        {t(
                          "Обучение создаст отдельную версию. Исходный адаптер сохранится.",
                          "Training creates a separate version and keeps the original adapter.",
                        )}
                      </small>
                    </label>
                  )}
                  {!j.lora && state.model && (
                    <Switch
                      label={t(
                        "Продолжить обучение DUSHESS-AI",
                        "Resume DUSHESS-AI training",
                      )}
                      value={j.resume}
                      change={(resume) => upd({ resume })}
                    />
                  )}
                  <div className="grid trainOptions">
                    {num("epochs")}
                    {num("rate")}
                    {!j.lora && num("batch")}
                    {(j.lora || !j.resume || !state.model) && num("width")}
                    {!j.lora && (!j.resume || !state.model) && (
                      <>
                        {num("dim")}
                        {num("heads")}
                        {num("layers")}
                      </>
                    )}
                  </div>
                  {!j.lora && !!(j.dim % j.heads) && (
                    <small className="error">
                      {t(
                        "Эмбеддинг должен делиться на число голов.",
                        "Embedding size must be divisible by head count.",
                      )}
                    </small>
                  )}
                  <Switch
                    label={t(
                      "Проверять на последних 10% примеров",
                      "Validate on the last 10%",
                    )}
                    value={j.validate_set}
                    change={(validate_set) => upd({ validate_set })}
                  />
                  <small>
                    {j.lora
                      ? t(
                          "Для валидации нужно от 10 пар. Адаптер сохраняется отдельно от базовой модели.",
                          "Validation requires 10 pairs. The adapter is saved separately from the base model.",
                        )
                      : t(
                          "Принятая версия заменит текущие веса DUSHESS-AI с резервной копией.",
                          "Accepted weights replace the current DUSHESS-AI weights with a backup.",
                        )}
                  </small>
                </div>
              )}
              {error && (
                <small role="alert" className="error">
                  {error}
                </small>
              )}
              <div className="runBar">
                {review === "dirty" && (
                  <div className="reviewNotice row" role="status">
                    <small>
                      {t(
                        "Сохраните копию с правками перед обучением.",
                        "Save a copy with your edits before training.",
                      )}
                    </small>
                    <button
                      type="button"
                      onClick={() => {
                        read(true);
                        requestAnimationFrame(() =>
                          modal.current
                            ?.querySelector(".inspection .saveCopy")
                            ?.scrollIntoView({ block: "center" }),
                        );
                      }}
                    >
                      {t("К правкам", "Review edits")}
                    </button>
                  </div>
                )}
                <button
                  type="button"
                  className="primary"
                  disabled={!connected || pending || live || invalid}
                  onClick={(e) => {
                    if (e.currentTarget.form?.reportValidity()) launch();
                  }}
                >
                  <Play />
                  {live
                    ? t("Идёт задание", "Job running")
                    : solo
                      ? t("Создать датасет", "Create dataset")
                      : dist
                        ? t("Создать примеры", "Generate samples")
                        : coach
                          ? t("Начать урок", "Start lesson")
                          : t("Начать обучение", "Start training")}
                </button>
              </div>
            </form>
            <Monitor
              job={job}
              state={state}
              choose={choose}
              connected={connected}
              refresh={refresh}
            />
          </div>
          {notice && !covered && <div className="notice">{notice}</div>}
        </div>
      </dialog>
    </>
  );
}
