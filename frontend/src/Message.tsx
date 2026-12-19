import { AgentDeck } from "./AgentDeck";
import {
  memo,
  useRef,
  useSyncExternalStore,
  useContext,
  createContext,
  type ButtonHTMLAttributes,
} from "react";
import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  Pencil,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  GraduationCap,
  Paperclip,
} from "lucide-react";
import { type Row, useLang } from "./api";
import { Rich, CopyBtn } from "./Rich";
import { Mark } from "./Brand";
import type { LiveRow } from "./live";

export const Generating = createContext(false);

// При смене режима блокируем только действия, меняющие дерево диалога.
// Копирование и раскрытие подробностей остаются доступны.
function ActionButton(props: ButtonHTMLAttributes<HTMLButtonElement>) {
  const busy = useContext(Generating);
  return <button {...props} disabled={busy || props.disabled} />;
}

interface Props {
  row: Row;
  live?: LiveRow;
  model: string;
  idx: number;
  total: number;
  prev?: number;
  next?: number;
  canRemove: boolean;
  branch: (id: number) => void;
  onEdit: (row: Row) => void;
  send: (row: Row) => void;
  action: (op: string, id: number, extra?: object) => void;
  correct: (row: Row) => void;
}
const idle = () => () => {};
// Поток не затрагивает вопрос, заголовок модели и кнопки ветвления.
const Answer = memo(function Answer({
  row,
  live,
  model,
  fresh,
}: Pick<Props, "row" | "live" | "model"> & { fresh: boolean }) {
  const t = useLang();
  const n = useSyncExternalStore(
    live?.subscribe ?? idle,
    live?.read ?? (() => row),
  );
  return (
    <>
      {n.events.length > 0 && (
        <AgentDeck
          events={n.events}
          model={model}
          question={n.question}
          live={
            n.status === "running" &&
            (!n.answer ||
              (/^\s*<think>/i.test(n.answer) && !/<\/think>/i.test(n.answer)))
          }
        />
      )}
      {n.events.map((ev, i) =>
        ev.type === "error" ? (
          <p className="error" key={i}>
            {ev.text}
          </p>
        ) : null,
      )}
      <Rich text={n.answer} live={n.status === "running"} animate={fresh} />
      {n.model === "local" && n.status === "done" && (
        <small>
          {t(
            "Компактная модель может ошибаться. Проверяйте важные факты.",
            "Small models can make mistakes. Check important facts.",
          )}
        </small>
      )}
      {n.status === "running" && !n.answer.trim() && (
        <span className="typing">
          <i />
          <i />
          <i />
        </span>
      )}
    </>
  );
});
export const Message = memo(function Message({
  row,
  live,
  model,
  idx,
  total,
  prev,
  next,
  canRemove,
  branch,
  onEdit,
  send,
  action,
  correct,
}: Props) {
  const t = useLang();
  const fresh = useRef(Boolean(live)).current;
  const n = row;
  return (
    <article data-live={live ? "true" : undefined}>
      <div className={fresh ? "bubble appear" : "bubble"}>
        {n.files.map((id) => (
          <span className="tag" key={id}>
            <Paperclip />
            {id.slice(0, 6)}
          </span>
        ))}
        <Rich text={n.question} />
      </div>
      <div className="row userActions">
        {total > 1 && (
          <>
            <ActionButton
              disabled={idx === 0}
              onClick={() => branch(prev!)}
              aria-label={t("Назад", "Back")}
            >
              <ChevronLeft />
            </ActionButton>
            {idx + 1} / {total}
            <ActionButton
              disabled={idx === total - 1}
              onClick={() => branch(next!)}
              aria-label={t("Вперёд", "Next")}
            >
              <ChevronRight />
            </ActionButton>
          </>
        )}
        <ActionButton
          title={t("Редактировать", "Edit")}
          onClick={() => onEdit(n)}
        >
          <Pencil />
        </ActionButton>
        <CopyBtn text={n.question} />
      </div>
      <div className="reply">
        <div className="by">
          <Mark id={"reply" + n.id} />
          {n.model === "mini" ? "DUSHESS-DEV" : "DUSHESS-AI"}{" "}
          <small title={model}>
            {model.replace(/^DUSHESS(?:\s*·)?\s+/i, "") || model}
          </small>
        </div>
        <Answer row={row} live={live} model={model} fresh={fresh} />
        {n.status === "interrupted" && (
          <small>{t("Генерация остановлена", "Generation stopped")}</small>
        )}
        {n.status !== "running" && (
          <div className="row actions">
            <CopyBtn text={n.answer} />
            <ActionButton
              title={t("Другой вариант", "Regenerate")}
              onClick={() => send(n)}
            >
              <RefreshCw />
            </ActionButton>
            {n.status === "done" && (
              <>
                <ActionButton
                  className={n.vote === 1 ? "active" : ""}
                  title={t("Одобрить для обучения", "Approve for training")}
                  onClick={() =>
                    action("vote", n.id, {
                      vote: n.vote === 1 ? 0 : 1,
                    })
                  }
                >
                  <ThumbsUp />
                </ActionButton>
                <ActionButton
                  className={n.vote === -1 ? "active" : ""}
                  title={t("Не нравится", "Dislike")}
                  onClick={() =>
                    action("vote", n.id, {
                      vote: n.vote === -1 ? 0 : -1,
                    })
                  }
                >
                  <ThumbsDown />
                </ActionButton>
                <ActionButton
                  title={t("Исправить ответ", "Correct answer")}
                  onClick={() =>
                    correct({
                      ...n,
                      correction: n.correction || n.answer,
                    })
                  }
                >
                  <GraduationCap />
                </ActionButton>
              </>
            )}
            {canRemove && n.vote !== 1 && (
              <ActionButton
                title={t("Удалить пару", "Remove turn")}
                onClick={() =>
                  confirm(t("Удалить пару?", "Remove turn?")) &&
                  action("undo", n.id)
                }
              >
                <Trash2 />
              </ActionButton>
            )}
          </div>
        )}
      </div>
    </article>
  );
});
