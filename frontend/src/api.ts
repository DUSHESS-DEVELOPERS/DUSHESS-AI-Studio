import { createContext, useContext } from "react";
export type Lang = (ru: string, en: string) => string;
export const Locale = createContext<Lang>((r) => r);
export const useLang = () => useContext(Locale);
export interface Provider {
  id: string;
  kind: string;
  name: string;
  model: string;
  url: string;
  system: string;
  temp: number;
  top_p: number;
  top_k: number;
  limit: number;
  penalty: number;
  reasoning: string;
}
export interface Agent {
  id: string;
  provider: string;
  persona: string;
  enabled: boolean;
  tools: string[];
}
export interface Server {
  id: string;
  kind: string;
  address: string;
  enabled: boolean;
  args: string[];
  allowed: string[];
}

// Сервер сверяет адресата с сохранёнными настройками, которые могли
// измениться в другой вкладке после открытия этой формы.
export function endpoint(p: Provider | Server) {
  return "address" in p
    ? { address: p.address, kind: p.kind, args: p.args }
    : { address: p.url, kind: p.kind };
}

export function localServer(p: Provider) {
  return (
    ["ollama", "lmstudio", "llama", "localai"].includes(p.kind) &&
    /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/[^\s\\?#]*)?$/i.test(
      p.url,
    )
  );
}

export interface Settings {
  providers: Provider[];
  agents: Agent[];
  servers: Server[];
  memory: boolean;
  rag: boolean;
  smart: boolean;
  auto: boolean;
  learn: boolean;
  approve_train: boolean;
  rules: boolean;
  parallel: boolean;
  enabled: string[];
  plugins: string[];
}
export interface Chat {
  id: number;
  title: string;
  leaf: number | null;
  hit?: number;
}
export interface EventData {
  call_id?: string;
  type: string;
  text: string;
  name?: string;
  model?: string;
  role?: string;
  excluded?: string[];
  id?: number;
  chat?: number;
  status?: string;
}
export interface Row {
  request_id?: string;
  id: number;
  chat: number;
  parent: number | null;
  question: string;
  answer: string;
  model: string;
  events: EventData[];
  status: string;
  vote: number;
  correction: string;
  files: string[];
}
export interface FileInfo {
  id: string;
  name: string;
  mime: string;
}
export interface State {
  settings: Settings;
  chats: Chat[];
  skills: Record<string, { instructions: string; error?: string }>;
  plugins: Record<string, { description: string; schema: unknown }>;
  kb: FileInfo[];
  rules: Record<string, string>;
  datasets: string[];
  profiles?: Record<string, { file: string; instruction: string }>;
  local: boolean;
  adapters: string[];
  adapter: string;
  wasm: boolean;
  facts: Record<string, string>;
  model: boolean;
  keys: string[];
  feedback: number;
}
export interface Health {
  ram: number;
  total: number;
  vram?: number;
  vtotal?: number;
  gpu?: string;
  servers: Record<string, boolean>;
}
export const size = (n: number = 0) => (n / 1073741824).toFixed(1);
export function warn(e: unknown) {
  window.dispatchEvent(
    new CustomEvent("notify", {
      detail: e instanceof Error ? e.message : String(e),
    }),
  );
}
export async function request(
  url: string,
  data?: unknown,
  signal?: AbortSignal,
) {
  const form = data instanceof FormData;
  const resp = await fetch("/api/" + url, {
    method: data === undefined ? "GET" : "POST",
    mode: "same-origin",
    redirect: "error",
    credentials: "omit",
    referrerPolicy: "no-referrer",
    cache: "no-store",
    headers: {
      "X-Dushess": "1",
      "X-Lang": document.documentElement.lang,
      ...(form ? {} : { "Content-Type": "application/json" }),
    },
    body: form ? data : JSON.stringify(data),
    signal,
  });
  if (!resp.ok) {
    const d = await resp.json().catch(() => ({}));
    throw Error(d.error || d.detail || "HTTP " + resp.status);
  }
  return resp;
}
export async function api<T = boolean>(
  url: string,
  data?: unknown,
): Promise<T> {
  return (await request(url, data)).json();
}
export async function upload(f: File, mode: string) {
  const form = new FormData();
  form.append("file", f);
  return api<FileInfo>("file?mode=" + mode, form);
}
export async function stream(
  body: unknown,
  signal: AbortSignal,
  onEvent: (event: EventData) => void,
) {
  const r = await request("chat", body, signal);
  const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "",
    doneEvent = false;
  while (true) {
    const next = await reader.read();
    if (next.done) break;
    pending += next.value;
    const lines = pending.split("\n\n");
    pending = lines.pop()!;
    for (const line of lines)
      if (line.startsWith("data: ")) {
        const event: EventData = JSON.parse(line.slice(6));
        onEvent(event);
        if (event.type === "finish") doneEvent = true;
      }
  }
  if (!doneEvent)
    throw Error(
      document.documentElement.lang === "ru"
        ? "Поток прерван"
        : "Stream interrupted",
    );
}
export function download(name: string, data: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(
    new Blob([data], { type: "text/plain;charset=utf-8" }),
  );
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export const asMD = (rows: Row[]) =>
  rows
    .map((r) => "## User\n\n" + r.question + "\n\n## DUSHESS\n\n" + r.answer)
    .join("\n\n");
export function importRows(s: string) {
  if (s.trimStart().startsWith("[")) {
    try {
      return JSON.parse(s);
    } catch {
      throw Error(
        document.documentElement.lang === "ru"
          ? "Проверьте формат JSON в файле чата."
          : "Check the JSON format in the chat file.",
      );
    }
  }
  return s
    .split(/^## User\r?\n/gm)
    .slice(1)
    .map((pair) => {
      const parts = pair.split(/^## DUSHESS\r?\n/m);
      if (parts.length < 2) throw Error("Markdown");
      return {
        question: parts[0].trim(),
        answer: parts.slice(1).join("## DUSHESS\n").trim(),
      };
    });
}
