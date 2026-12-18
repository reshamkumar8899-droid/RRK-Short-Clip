/** Talks to the clip server: this site itself, or the address saved in the phone app. */

declare global {
  interface Window {
    Capacitor?: { isNativePlatform?: () => boolean };
    /** Android's Back button: closes what is open on top and says whether there was any. */
    closeTop?: () => boolean;
    /** Android: the text another app shared, once. */
    RrkShare?: { take: () => string };
  }
}

export const isNative = () => Boolean(window.Capacitor?.isNativePlatform?.());

const SERVER = "rrk-server";
const TOKEN = "token";

export const server = () => (isNative() ? localStorage.getItem(SERVER) || "" : "");
export const mediaUrl = (path: string) => `${server()}${path}`;
export const hasLogin = () => Boolean(localStorage.getItem(TOKEN)) && (!isNative() || Boolean(server()));

export function cleanServer(text: string): string {
  const raw = text.trim().replace(/\/+$/, "");
  const url = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
  if (url.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(url.hostname)) {
    throw new Error("The server address must start with https://");
  }
  return url.origin;
}

export function signOut() {
  localStorage.removeItem(TOKEN);
  window.dispatchEvent(new Event("signed-out"));
}

async function problem(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `The server answered with an error (${res.status}).`;
}

async function reach(url: string, opts: RequestInit): Promise<Response> {
  try {
    return await fetch(url, opts);
  } catch {
    throw new Error("Can't reach the server. Check your internet connection.");
  }
}

export async function signIn(address: string, password: string) {
  const base = isNative() ? cleanServer(address) : "";
  const res = await reach(`${base}/api/auth/login`, {
    method: "POST",
    body: new URLSearchParams({ username: "admin", password }),
  });
  if (!res.ok) throw new Error(res.status === 401 ? "That password is not correct." : await problem(res));
  if (isNative()) localStorage.setItem(SERVER, base);
  localStorage.setItem(TOKEN, (await res.json()).access_token);
}

/** On this PC the password is the built-in one and opens nothing from outside, so it is not asked. */
export const onThisPc = () => !isNative() && ["localhost", "127.0.0.1"].includes(window.location.hostname);

export async function call<T>(method: "GET" | "POST" | "DELETE", path: string, body?: unknown): Promise<T> {
  const res = await reach(`${server()}/api/app${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${localStorage.getItem(TOKEN) || ""}`,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) {
    signOut();
    throw new Error("Please sign in again.");
  }
  if (!res.ok) throw new Error(await problem(res));
  return res.json();
}

/** XMLHttpRequest, because fetch cannot report how much of a big video is sent. */
export function sendVideo(file: File, onProgress: (share: number) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${server()}/api/app/upload?name=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("Authorization", `Bearer ${localStorage.getItem(TOKEN) || ""}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (event) => event.lengthComputable && onProgress(event.loaded / event.total);
    xhr.onerror = () => reject(new Error("The upload was interrupted. Try again."));
    xhr.onload = () => {
      if (xhr.status < 300) return resolve();
      let message = "The upload did not work.";
      try {
        message = JSON.parse(xhr.responseText).detail || message;
      } catch {
        /* keep the plain message */
      }
      reject(new Error(message));
    };
    xhr.send(file);
  });
}

export type QueueStatus = "waiting" | "working" | "done" | "failed" | "expired";

export interface Home {
  running: boolean;
  progress: { title?: string; stage?: string; percent?: number };
  queue: { id: string; title: string; url: string; status: QueueStatus; problem: string | null; at: number }[];
  counts: { waiting: number; uploaded: number; clips: number };
  daily_limit: number;
  uploads_today: number;
  last_run: { at: string; made: number; uploaded: number; waiting: number; problems: string[] } | null;
  youtube: { id: string; name: string } | null;
  vidiq: boolean;
  ai?: boolean;
  schedule: { on: boolean; hours: number; managed: boolean };
  pc?: boolean;
  google_file?: boolean;
}

export type ClipState = "ready" | "private" | "unlisted" | "public" | "check" | "failed";

export interface AppClip {
  filename: string;
  video: string;
  thumb: string;
  title: string;
  description: string;
  tags: string[];
  duration: number | null;
  modified: number;
  source: string;
  score: number | null;
  state: ClipState;
  youtube_url: string;
  problem: string | null;
}

/** Runs a request, shows how it went, and reloads the home data. */
export type Act = (work: () => Promise<unknown>, done?: string) => Promise<boolean>;

export type JobStatus = "queued" | "running" | "done" | "failed";

export interface Job {
  id: string;
  kind: "scan" | "make" | "edit";
  status: JobStatus;
  percent: number;
  stage: string;
  scan: string;
  files: string[];
  problem: string;
  label: string;
}

export type Lane = "replays" | "chat" | "comments" | "loudness" | "reactions";

export interface Moment {
  n: number;
  start: number;
  end: number;
  peak: number;
  heat: number;
  stars: number;
  reasons: string[];
  quote: string;
  frame: string;
}

export interface Scan {
  id: string;
  title: string;
  channel: string;
  url: string;
  duration: number;
  views: number | null;
  bucket: number;
  heat: number[];
  lanes: Partial<Record<Lane, number[]>>;
  signals: Record<Lane, { ok: boolean; detail: string }>;
  moments: Moment[];
  made: Record<string, string[] | string>;
  poster: string;
  jobs: Job[];
  created: string;
}

export interface ScanSummary {
  id: string;
  title: string;
  channel: string;
  duration: number;
  url: string;
  created: string;
  moments: number;
  made: number;
}

/** 75 -> "1:15", 7630 -> "2:07:10". */
export function clock(seconds: number | null | undefined): string {
  if (seconds == null) return "";
  const whole = Math.max(0, Math.round(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const rest = String(whole % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

export type LayoutId = "full" | "split" | "card" | "bubble" | "fit";

export interface StickerPlace {
  emoji: string;
  x: number;
  y: number;
  size: number;
  from: number;
  to: number;
}

export interface SoundPlace {
  sound: string;
  at: number;
  volume: number;
}

export interface Edit {
  start: number;
  end: number;
  layout: LayoutId;
  facecam: string;
  split_ratio: number;
  captions: boolean;
  caption_style: string;
  caption_place: string;
  hook: boolean;
  hook_text: string;
  hook_seconds: number;
  frame: string;
  frame_color: string;
  stickers: StickerPlace[];
  sounds: SoundPlace[];
}

export interface CaptionStyle {
  id: string;
  label: string;
  spoken: string;
  pending: string;
  size: number;
  outline: number;
  shadow: number;
  words: number;
}

export interface EditorOptions {
  layouts: { id: LayoutId; label: string; facecam: boolean }[];
  frames: { id: string; label: string; image: string }[];
  custom_frame: boolean;
  caption_styles: CaptionStyle[];
  caption_places: { id: string; label: string }[];
  sounds: { id: string; label: string; audio: string }[];
  stickers: { id: string; image: string }[];
}

export interface EditorOpen {
  filename: string;
  title: string;
  edit: Edit;
  saved: boolean;
  source: { duration: number; width: number; height: number };
  window: { from: number; to: number };
  preview: string;
  strip: string;
  words: { word: string; start: number; end: number }[];
  words_from: number;
}

/** Each clip gets its own bold colour, always the same one for the same file. */
export const FLAVORS = [
  { bg: "#e5262b", ink: "#fff" },
  { bg: "#f4c20d", ink: "#1a1200" },
  { bg: "#1e9e45", ink: "#fff" },
  { bg: "#1f8ae6", ink: "#fff" },
  { bg: "#ff7a1a", ink: "#1f0e00" },
  { bg: "#7a35d6", ink: "#fff" },
  { bg: "#3a2418", ink: "#fff" },
  { bg: "#0aa5a0", ink: "#fff" },
];

export function flavor(name: string) {
  let hash = 7;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return FLAVORS[hash % FLAVORS.length];
}

/** A cover for a clip, as the cover maker sends it. */
export interface CoverSpec {
  picture: "clip" | "clean";
  at: number;
  zoom: number;
  text: string;
  highlight: number;
  style: string;
  place: "top" | "middle" | "bottom";
  size: number;
  emoji: string;
  pop: boolean;
}

export interface CoverOpen {
  cover: CoverSpec;
  duration: number;
  has_source: boolean;
  suggestions: string[];
  styles: { id: string; label: string }[];
  stickers: string[];
  key: string;
  image: string;
  strip: string;
  saved: boolean;
  file_url: string;
}

/** What Shorts Studio keeps on this PC. */
export interface Storage {
  free: number;
  temp: number;
  busy: boolean;
  originals: { id: string; title: string; bytes: number; modified: number; clips: number; recent: boolean }[];
  clips: { filename: string; title: string; thumb: string; bytes: number; modified: number; uploaded: boolean }[];
}

/** One line of the before-you-post check. */
export interface CheckItem {
  id: string;
  level: "stop" | "warn" | "tip" | "ok";
  title: string;
  detail: string;
  action: "" | "permission" | "credit" | "edit" | "cover";
}

export interface CheckResult {
  items: CheckItem[];
  summary: { stops: number; warns: number; text: string };
  channel: string;
}
