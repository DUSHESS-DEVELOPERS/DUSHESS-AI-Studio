import { memo, useMemo, useState } from "react";
import {
  ChevronDown,
  Sparkles,
  Bot,
  BookOpen,
  Terminal,
  Wrench,
  Zap,
  Workflow,
} from "lucide-react";
import { type EventData, useLang } from "./api";
import { Rich } from "./Rich";

type Props = {
  events: EventData[];
  question: string;
  model: string;
  live: boolean;
};

type Step = {
  name: string;
  kind: string;
  start?: EventData;
  end?: EventData;
  log: string;
};

const symbols = {
  skill: Sparkles,
  agent: Bot,
  tool: Wrench,
  log: Terminal,
  source: BookOpen,
};

function symbol(kind: string) {
  return symbols[kind as keyof typeof symbols] ?? Zap;
}

// Порядок задаётся временем запуска. Пришедший позже результат обновляет
// уже существующий шаг. Старые чаты связываем по имени до конца вызова.
function stages(events: EventData[]) {
  const steps: Step[] = [];
  const pending = new Map<string, Step[]>();
  for (const e of events) {
    if (e.type === "context" || e.type === "error") continue;
    const name = e.name || "";
    const key = e.call_id ? "id:" + e.call_id : "name:" + name;
    const queue = pending.get(key);
    if (e.type === "start") {
      const step: Step = {
        start: e,
        name,
        kind: e.role !== undefined || e.model ? "agent" : "tool",
        log: "",
      };
      steps.push(step);
      pending.set(key, [...(queue ?? []), step]);
    } else if (e.type === "log" && queue?.length === 1) {
      queue[0].log += e.text;
    } else if ((e.type === "agent" || e.type === "tool") && queue?.length) {
      const step = queue.shift()!;
      step.end = e;
      step.kind = e.type;
    } else {
      steps.push({
        name,
        kind: e.type,
        end: e,
        log: e.type === "log" ? e.text : "",
      });
    }
  }
  return steps;
}

function engine({ kind, start, end, name }: Step, model: string) {
  return (
    end?.model ||
    start?.model ||
    (kind === "agent" && start?.text) ||
    (kind === "tool" || kind === "log"
      ? name.includes(":")
        ? "MCP"
        : "Python"
      : model)
  );
}

function StepBody({
  step,
  question,
  active,
}: {
  step: Step;
  question: string;
  active: boolean;
}) {
  const t = useLang();
  const { start, end, kind, log } = step;
  const role = end?.role || start?.role;
  const input =
    kind === "tool" ? start?.text : kind === "log" ? undefined : question;
  const result = kind === "log" ? undefined : end?.text;
  return (
    <div className="stageBody">
      {role && (
        <>
          <small>{t("Роль", "Role")}</small>
          <div className="raw">{role}</div>
        </>
      )}
      {input && (
        <>
          <small>{t("На входе", "Input")}</small>
          <div className="raw">{input}</div>
        </>
      )}
      {log && (
        <>
          <small>{t("Консоль", "Console")}</small>
          <Rich text={log} live={active} />
        </>
      )}
      {result && result !== log && (
        <>
          <small>
            {kind === "skill"
              ? t("Инструкции", "Instructions")
              : t("Результат", "Output")}
          </small>
          <Rich text={result} />
        </>
      )}
      {start && !end && !active && (
        <small>{t("Вызов не завершён", "Call incomplete")}</small>
      )}
    </div>
  );
}

export const AgentDeck = memo(function AgentDeck({
  events,
  question,
  model,
  live,
}: Props) {
  const t = useLang();
  const steps = useMemo(() => stages(events), [events]);
  const [open, expand] = useState(false);
  const [selected, select] = useState<number | null>(null);
  if (!steps.length) return null;
  const labels: Record<string, string> = {
    source: t("Источник", "Source"),
    agent: t("Агент", "Agent"),
    log: t("Консоль", "Console"),
    skill: t("Навык", "Skill"),
    tool: t("Инструмент", "Tool"),
  };
  const last = steps.length - 1;
  const current = steps.findLastIndex((s) => s.start && !s.end);
  const running = live && (current >= 0 || steps[last].kind === "log");
  const focus = running && current >= 0 ? current : last;
  const lead = steps[focus];
  const summary = steps.length > 1 && !running;
  const Icon = summary ? Workflow : symbol(lead.kind);
  const title = summary
    ? t("Ход работы", "Activity")
    : lead.name || labels[lead.kind] || lead.kind;
  return (
    <section
      className={"deck" + (running ? " executing" : "")}
      aria-label={t("Ход выполнения", "Execution trace")}
    >
      <button
        className="traceToggle"
        title={summary ? undefined : labels[lead.kind]}
        aria-expanded={open}
        onClick={() => {
          if (!open) select(focus);
          expand(!open);
        }}
      >
        <Icon />
        <span>{title}</span>
        {steps.length === 1 && <small>{engine(lead, model)}</small>}
        {running && <i aria-label={t("Выполняется", "Running")} />}
        {summary && <b>{steps.length}</b>}
        <ChevronDown />
      </button>
      {open && steps.length === 1 && (
        <StepBody step={lead} question={question} active={running} />
      )}
      {open && steps.length > 1 && (
        <div className="timeline">
          {steps.map((step, i) => {
            const { kind, start, end, name } = step;
            const Glyph = symbol(kind);
            const isOpen = selected === i;
            const active =
              live && ((!!start && !end) || (i === last && kind === "log"));
            const provider = engine(step, model);
            return (
              <div className="traceStep" key={i}>
                <button
                  className="stageTitle"
                  aria-expanded={isOpen}
                  onClick={() => select(isOpen ? null : i)}
                  onKeyDown={(e) => {
                    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
                    const list = e.currentTarget
                      .closest(".timeline")!
                      .querySelectorAll<HTMLButtonElement>(".stageTitle");
                    e.preventDefault();
                    list[
                      (i + (e.key === "ArrowDown" ? 1 : -1) + list.length) %
                        list.length
                    ].focus();
                  }}
                >
                  <span className={"stageIcon" + (active ? " active" : "")}>
                    <Glyph />
                  </span>
                  <strong>{name || labels[kind] || kind}</strong>
                  {name && (
                    <span className="stageKind">{labels[kind] ?? kind}</span>
                  )}
                  <small className="end" title={provider}>
                    {provider}
                  </small>
                  <ChevronDown />
                </button>
                {isOpen && (
                  <StepBody step={step} question={question} active={active} />
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
});
