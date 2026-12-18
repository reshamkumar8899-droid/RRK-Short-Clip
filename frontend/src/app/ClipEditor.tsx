import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { createPortal } from "react-dom";
import toast from "react-hot-toast";
import {
  ArrowLeft, Check, CircleAlert, Image as ImageIcon, Loader2, Music, Play, Plus, RotateCcw, ScanFace, Smile,
  Sparkles, Trash2, Type, Upload, Wand2, X,
} from "lucide-react";
import {
  call, clock, mediaUrl, server,
  type Edit, type EditorOpen, type EditorOptions, type Job, type LayoutId, type StickerPlace,
} from "./api";
import { useJob } from "./MomentsView";

type Tab = "looks" | "trim" | "layout" | "captions" | "hook" | "frame" | "stickers" | "sounds";
const TABS: { id: Tab; label: string }[] = [
  { id: "looks", label: "Looks" }, { id: "trim", label: "Trim" }, { id: "layout", label: "Layout" },
  { id: "captions", label: "Captions" }, { id: "hook", label: "Hook" }, { id: "frame", label: "Frame" },
  { id: "stickers", label: "Stickers" }, { id: "sounds", label: "Sounds" },
];

/** Ready-made looks: one tap sets the captions, frame, hook and a sound together. */
const LOOKS: { id: string; label: string; set: Partial<Edit>; sound?: string }[] = [
  { id: "hype", label: "Hype", set: { caption_style: "yellow", frame: "neon", frame_color: "#2f8bff", hook: true }, sound: "boom" },
  { id: "clean", label: "Clean", set: { caption_style: "clean", frame: "none", hook: true } },
  { id: "fire", label: "Fire", set: { caption_style: "fire", frame: "glow", frame_color: "#ff6a00", hook: true }, sound: "riser" },
  { id: "retro", label: "Retro tape", set: { caption_style: "subtitle", frame: "vhs", hook: false } },
  { id: "cinema", label: "Cinema", set: { caption_style: "subtitle", frame: "bars", frame_color: "#000000", hook: true } },
  { id: "wanted", label: "Wanted", set: { caption_style: "big", frame: "wanted", hook: false }, sound: "horn" },
  { id: "comic", label: "Comic", set: { caption_style: "lime", frame: "comic", frame_color: "#ff3ea5", hook: true }, sound: "pop" },
  { id: "gold", label: "Gold", set: { caption_style: "fire", frame: "gold", hook: true }, sound: "ding" },
  { id: "party", label: "Party", set: { caption_style: "pink", frame: "neon", frame_color: "#ff3ea5", hook: true }, sound: "drop" },
  { id: "camera", label: "Camera", set: { caption_style: "clean", frame: "corners", hook: true } },
  { id: "photo", label: "Photo", set: { caption_style: "big", frame: "polaroid", hook: false } },
  { id: "film", label: "Film", set: { caption_style: "subtitle", frame: "film", hook: false } },
];
const COLOURS = ["#2f8bff", "#ff2bd6", "#ff6a00", "#a3ff12", "#ffe600", "#ffffff", "#000000"];
const COLOURED = new Set(["neon", "glow", "bars", "comic"]);
const PLACE_BOTTOM: Record<string, number> = { low: 330, middle: 820, high: 1250 };

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const round = (value: number) => Math.round(value * 100) / 100;

function useDebounced<T>(value: T, ms: number): T {
  const [late, setLate] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setLate(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return late;
}

/** Follows the pointer after a press until it is let go, in seconds or in 0..1 of a box. */
function drag(event: ReactPointerEvent, box: HTMLElement, move: (x: number, y: number) => void, end?: () => void) {
  event.preventDefault();
  event.stopPropagation();
  const rect = box.getBoundingClientRect();
  const at = (e: PointerEvent | ReactPointerEvent) =>
    move(clamp((e.clientX - rect.left) / rect.width, 0, 1), clamp((e.clientY - rect.top) / rect.height, 0, 1));
  const onMove = (e: PointerEvent) => at(e);
  const onUp = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    end?.();
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  at(event);
}

export default function ClipEditor({ filename, close, exported }: {
  filename: string;
  close: () => void;
  exported: (file: string) => void;
}) {
  const [opened, setOpened] = useState<EditorOpen | null>(null);
  const [options, setOptions] = useState<EditorOptions | null>(null);
  const [edit, setEdit] = useState<Edit | null>(null);
  const [problem, setProblem] = useState("");
  const [tab, setTab] = useState<Tab>("looks");
  const [now, setNow] = useState(0);
  const [picked, setPicked] = useState(-1);
  const [saving, setSaving] = useState<"" | "saving" | "saved" | "error">("");
  const [saveError, setSaveError] = useState("");
  const [finding, setFinding] = useState(false);
  const [jobId, setJobId] = useState("");
  const [win, setWin] = useState({ from: 0, to: 1 });
  const [frameStamp, setFrameStamp] = useState(0);
  const path = `/clips/${encodeURIComponent(filename)}`;
  const first = useRef(true);
  const stage = useRef<HTMLDivElement>(null);
  const trimBar = useRef<HTMLDivElement>(null);
  const clipBar = useRef<HTMLDivElement>(null);
  const latest = useRef<Edit | null>(null);
  latest.current = edit;

  useEffect(() => {
    let stop = false;
    Promise.all([call<EditorOpen>("GET", `${path}/editor`), call<EditorOptions>("GET", "/editor/options")])
      .then(([open, opts]) => {
        if (stop) return;
        setOpened(open);
        setOptions(opts);
        setEdit(open.edit);
        setWin(open.window);
      })
      .catch((reason) => !stop && setProblem((reason as Error).message));
    return () => {
      stop = true;
    };
  }, [path]);

  // Escape and the phone's Back button close the editor, not the clip under it.
  useEffect(() => {
    const before = window.closeTop;
    window.closeTop = () => {
      close();
      return true;
    };
    const key = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopImmediatePropagation();
      close();
    };
    window.addEventListener("keydown", key, true);
    return () => {
      window.closeTop = before;
      window.removeEventListener("keydown", key, true);
    };
  }, [close]);

  // Saved automatically, a moment after the last change.
  const settled = useDebounced(edit, 700);
  useEffect(() => {
    if (!settled) return;
    if (first.current) {
      first.current = false;
      return;
    }
    setSaving("saving");
    call<{ edit: Edit }>("POST", `${path}/edit`, { edit: settled })
      .then(() => {
        setSaving("saved");
        setSaveError("");
      })
      .catch((reason) => {
        setSaving("error");
        setSaveError((reason as Error).message);
      });
  }, [settled, path]);

  const job = useJob(jobId, (end: Job) => {
    setJobId("");
    if (end.status === "done") {
      toast.success("Exported. The new version is in your clips.");
      const file = (end.files[0] || "").split(/[\\/]/).pop() || "";
      if (file) exported(file);
    } else {
      toast.error(end.problem || "The clip could not be exported.");
    }
  });

  const length = edit ? round(edit.end - edit.start) : 0;
  const shown = useDebounced(edit ? { at: edit.start + now, layout: edit.layout, facecam: edit.facecam, ratio: edit.split_ratio } : null, 250);
  const still = useMemo(() => {
    if (!opened || !shown) return "";
    const query = new URLSearchParams({
      at: (Math.round(shown.at * 2) / 2).toFixed(1), layout: shown.layout, facecam: shown.facecam,
      ratio: shown.ratio.toFixed(2),
    });
    return mediaUrl(`${opened.preview}&${query}`);
  }, [opened, shown]);
  const strip = useMemo(
    () => (opened ? mediaUrl(`${opened.strip}&start=${win.from.toFixed(1)}&end=${win.to.toFixed(1)}`) : ""),
    [opened, win],
  );

  if (problem) {
    return createPortal(
      <div className="app-sheet editor" role="dialog" aria-modal="true" aria-label="Edit clip">
        <div className="app-sheet-bar"><button onClick={close}><ArrowLeft size={20} /> Back</button></div>
        <div className="app-sheet-body"><p className="app-error">{problem}</p></div>
      </div>, document.body);
  }
  if (!opened || !options || !edit) {
    return createPortal(
      <div className="app-sheet editor" role="dialog" aria-modal="true" aria-label="Edit clip">
        <div className="app-sheet-bar"><button onClick={close}><ArrowLeft size={20} /> Back</button></div>
        <p className="hint center"><Loader2 className="spin" size={18} /> Opening the editor…</p>
      </div>, document.body);
  }

  const set = (patch: Partial<Edit>) => setEdit((old) => (old ? { ...old, ...patch } : old));
  const style = options.caption_styles.find((item) => item.id === edit.caption_style) || options.caption_styles[0];
  const layoutInfo = options.layouts.find((item) => item.id === edit.layout);
  const needsBox = Boolean(layoutInfo?.facecam) && !/^\d+:\d+:\d+:\d+$/.test(edit.facecam);
  const sticker = picked >= 0 ? edit.stickers[picked] : undefined;
  const busy = Boolean(jobId);

  function setSticker(index: number, patch: Partial<StickerPlace>) {
    setEdit((old) => old && { ...old, stickers: old.stickers.map((item, i) => (i === index ? { ...item, ...patch } : item)) });
  }

  function addSticker(emoji: string) {
    if (edit!.stickers.length >= 12) return toast.error("A clip can have up to 12 stickers.");
    const from = round(clamp(now, 0, Math.max(0, length - 0.5)));
    const item = { emoji, x: 0.5, y: 0.42, size: 0.24, from, to: round(Math.min(length, from + 2.5)) };
    set({ stickers: [...edit!.stickers, item] });
    setPicked(edit!.stickers.length);
  }

  function addSound(sound: string) {
    if (edit!.sounds.length >= 10) return toast.error("A clip can have up to 10 sounds.");
    set({ sounds: [...edit!.sounds, { sound, at: round(clamp(now, 0, length - 0.2)), volume: 0.6 }] });
  }

  function applyLook(look: (typeof LOOKS)[number]) {
    const sounds = look.sound ? [{ sound: look.sound, at: 0, volume: 0.6 }, ...edit!.sounds.filter((s) => s.at > 0.3)] : edit!.sounds;
    set({ ...look.set, sounds: sounds.slice(0, 10) });
    toast.success(`${look.label} look on.`);
  }

  async function findFacecam() {
    setFinding(true);
    try {
      const found = await call<{ facecam: string; sure: boolean }>("POST", `${path}/find-facecam`);
      set({ facecam: found.facecam });
      toast.success(found.sure ? "Found your facecam." : "Found a likely facecam. Check the preview.");
    } catch (reason) {
      toast.error((reason as Error).message);
    } finally {
      setFinding(false);
    }
  }

  async function uploadFrame(file: File) {
    try {
      const res = await fetch(`${server()}/api/app/editor/frame-image`, {
        method: "POST", body: file,
        headers: { Authorization: `Bearer ${localStorage.getItem("token") || ""}`, "Content-Type": "application/octet-stream" },
      });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || "The picture could not be used.");
      setOptions((old) => old && { ...old, custom_frame: true });
      setFrameStamp(Date.now());
      set({ frame: "custom" });
      toast.success("Your frame is on.");
    } catch (reason) {
      toast.error((reason as Error).message);
    }
  }

  async function startExport() {
    try {
      const started = await call<Job>("POST", `${path}/export`, { edit });
      setJobId(started.id);
    } catch (reason) {
      toast.error((reason as Error).message);
    }
  }

  async function reset() {
    try {
      const back = await call<{ edit: Edit }>("DELETE", `${path}/edit`);
      first.current = true;
      setEdit(back.edit);
      setNow(0);
      setPicked(-1);
      setSaving("");
      toast.success("Back to how the clip was.");
    } catch (reason) {
      toast.error((reason as Error).message);
    }
  }

  // ---- what the caption looks like at the playhead
  const said = edit.start + now - opened.words_from;
  const spoken = opened.words.filter((word) => word.start <= said + 1.2 && word.end >= said - 0.2);
  const group = spoken.length ? spoken.slice(0, style.words).map((word) => word.word) : ["This", "is", "how", "captions", "look"].slice(0, style.words);
  const frameSrc = edit.frame === "none" ? "" : mediaUrl(`/api/app/editor-frame/${edit.frame}?color=${encodeURIComponent(edit.frame_color)}&v=${frameStamp}`);

  const span = win.to - win.from;
  const pct = (seconds: number) => `${((seconds - win.from) / span) * 100}%`;
  const onTrim = (part: "start" | "end" | "move") => (event: ReactPointerEvent) => {
    const base = { start: edit.start, end: edit.end };
    let grab = -1;
    drag(event, trimBar.current!, (x) => {
      const at = win.from + x * span;
      if (grab < 0) grab = at;
      if (part === "start") set({ start: round(clamp(at, Math.max(win.from, base.end - 180), base.end - 3)) });
      else if (part === "end") set({ end: round(clamp(at, base.start + 3, Math.min(win.to, base.start + 180))) });
      else {
        const shift = clamp(at - grab, win.from - base.start, win.to - base.end);
        set({ start: round(base.start + shift), end: round(base.end + shift) });
      }
    }, () => {
      setNow(0);
      const done = latest.current;
      if (done) setWin((w) => ({
        from: Math.max(0, Math.min(w.from, done.start - 20)),
        to: Math.min(opened.source.duration, Math.max(w.to, done.end + 20)),
      }));
    });
  };
  const onClipBar = (event: ReactPointerEvent) => drag(event, clipBar.current!, (x) => setNow(round(x * length)));
  const moveSticker = (index: number) => (event: ReactPointerEvent) => {
    setPicked(index);
    const item = edit.stickers[index];
    const size = item.to - item.from;
    let grab = -1;
    drag(event, clipBar.current!, (x) => {
      const at = x * length;
      if (grab < 0) grab = at - item.from;
      const from = round(clamp(at - grab, 0, length - size));
      setSticker(index, { from, to: round(from + size) });
    });
  };
  const moveSound = (index: number) => (event: ReactPointerEvent) =>
    drag(event, clipBar.current!, (x) =>
      setEdit((old) => old && { ...old, sounds: old.sounds.map((s, i) => (i === index ? { ...s, at: round(clamp(x * length, 0, length - 0.2)) } : s)) }));

  return createPortal(
    <div className="app-sheet editor" role="dialog" aria-modal="true" aria-label={`Edit ${opened.title}`}>
      <div className="app-sheet-bar">
        <button onClick={close}><ArrowLeft size={20} /> Back</button>
        <span className="saved" aria-live="polite">
          {saving === "saving" && <><Loader2 className="spin" size={14} /> Saving…</>}
          {saving === "saved" && <><Check size={14} /> Saved automatically</>}
          {saving === "error" && <><CircleAlert size={14} /> Not saved</>}
        </span>
        <button className="app-btn primary export" disabled={busy || needsBox} onClick={() => void startExport()}>
          {busy ? <><Loader2 className="spin" size={17} /> {job ? `${job.percent}%` : "Starting"}</> : <><Sparkles size={17} /> Export</>}
        </button>
      </div>

      <div className="editor-body">
        <div className="editor-stage-wrap">
          <div className="editor-stage" ref={stage} onPointerDown={() => setPicked(-1)}>
            {still && <img className="base" src={still} alt="" draggable={false} />}
            {frameSrc && <img className="frame" src={frameSrc} alt="" draggable={false} />}
            {edit.hook && now <= edit.hook_seconds && (
              <div className="hook-box">{edit.hook_text || "Your hook text"}</div>
            )}
            {edit.captions && (
              <div className="cap" style={{
                bottom: `${(PLACE_BOTTOM[edit.caption_place] / 1920) * 100}%`,
                fontSize: `${(style.size / 1080) * 100}cqw`,
                WebkitTextStroke: `${(style.outline / 1080) * 100 * 0.6}cqw #000`,
                textShadow: style.shadow ? "0 3px 6px rgb(0 0 0 / 0.6)" : "none",
              }}>
                {group.map((word, i) => (
                  <span key={`${word}-${i}`} style={{ color: i === 0 ? style.spoken : style.pending }}>{word} </span>
                ))}
              </div>
            )}
            {edit.stickers.map((item, i) => {
              const live = now >= item.from && now <= item.to;
              return (
                <img key={i} src={mediaUrl(`/api/app/editor-sticker/${item.emoji}`)} alt="" draggable={false}
                  className={`stk${i === picked ? " on" : ""}${live ? "" : " off"}`}
                  style={{ left: `${item.x * 100}%`, top: `${(item.y * 100)}%`, width: `${item.size * 100}%` }}
                  onPointerDown={(event) => {
                    setPicked(i);
                    setTab("stickers");
                    drag(event, stage.current!, (x, y) => setSticker(i, { x: round(x), y: round(y) }));
                  }} />
              );
            })}
            {busy && job && (
              <div className="exporting">
                <Loader2 className="spin" size={22} />
                <b>{job.stage}</b>
                <span className="bar"><span style={{ width: `${job.percent}%` }} /></span>
              </div>
            )}
          </div>
          <p className="hint center">{clock(now)} of {clock(length)}. Drag stickers on the picture to move them.</p>
          {saving === "error" && <p className="app-error small">{saveError}</p>}
        </div>

        <div className="editor-tools">
          <div className="editor-tabs" role="tablist" aria-label="Edit tools">
            {TABS.map((item) => (
              <button key={item.id} role="tab" aria-selected={tab === item.id} className={tab === item.id ? "on" : ""}
                onClick={() => setTab(item.id)}>{item.label}</button>
            ))}
          </div>

          <div className="editor-panel" role="tabpanel">
            {tab === "looks" && (
              <>
                <p className="hint">One tap sets the captions, frame, hook and an opening sound. Change anything after.</p>
                <div className="look-grid">
                  {LOOKS.map((look) => {
                    const cap = options.caption_styles.find((item) => item.id === look.set.caption_style) || style;
                    const frame = look.set.frame && look.set.frame !== "none"
                      ? mediaUrl(`/api/app/editor-frame/${look.set.frame}?color=${encodeURIComponent(look.set.frame_color || "#2f8bff")}`) : "";
                    return (
                      <button key={look.id} className="look" onClick={() => applyLook(look)}>
                        <span className="mini">
                          {still && <img src={still} alt="" />}
                          {frame && <img src={frame} alt="" />}
                          <i style={{ color: cap.spoken }}>Aa</i>
                        </span>
                        {look.label}
                      </button>
                    );
                  })}
                </div>
              </>
            )}

            {tab === "trim" && (
              <>
                <p className="hint">Drag the ends of the blue box on the timeline below, or drag the box to move it.</p>
                <div className="row-2">
                  <label>Starts at
                    <input type="number" step="0.5" min={0} value={edit.start}
                      onChange={(e) => set({ start: round(clamp(Number(e.target.value), 0, edit.end - 3)) })} />
                  </label>
                  <label>Ends at
                    <input type="number" step="0.5" value={edit.end}
                      onChange={(e) => set({ end: round(clamp(Number(e.target.value), edit.start + 3, Math.min(opened.source.duration, edit.start + 180))) })} />
                  </label>
                </div>
                <p className="hint">Length {clock(length)} ({length.toFixed(1)} s). Starts at {clock(edit.start)} in the video.</p>
                <div className="chips">
                  {[15, 20, 30, 45, 60].map((seconds) => (
                    <button key={seconds} className={Math.round(length) === seconds ? "on" : ""}
                      onClick={() => set({ end: round(Math.min(opened.source.duration, edit.start + seconds)) })}>{seconds} s</button>
                  ))}
                </div>
              </>
            )}

            {tab === "layout" && (
              <>
                <div className="layout-grid">
                  {options.layouts.map((item) => (
                    <button key={item.id} className={`layout ${edit.layout === item.id ? "on" : ""}`}
                      onClick={() => set({ layout: item.id as LayoutId })}>
                      <span className={`shape ${item.id}`}><i /><i /></span>
                      {item.label}
                    </button>
                  ))}
                </div>
                {layoutInfo?.facecam && (
                  <div className="facecam">
                    {needsBox
                      ? <p className="hint">This layout needs your facecam. Find it first.</p>
                      : <p className="hint">Facecam found. Check the preview.</p>}
                    <button className="app-btn" disabled={finding} onClick={() => void findFacecam()}>
                      {finding ? <Loader2 className="spin" size={17} /> : <ScanFace size={17} />}
                      {needsBox ? "Find my facecam" : "Find it again"}
                    </button>
                  </div>
                )}
                {(edit.layout === "split" || edit.layout === "card") && (
                  <label><span className="lbl">Facecam size <span className="num">{Math.round(edit.split_ratio * 100)}% of the screen</span></span>
                    <input type="range" min={0.25} max={0.6} step={0.01} value={edit.split_ratio}
                      onChange={(e) => set({ split_ratio: Number(e.target.value) })} />
                  </label>
                )}
              </>
            )}

            {tab === "captions" && (
              <>
                <label className="switch">
                  <input type="checkbox" checked={edit.captions} onChange={(e) => set({ captions: e.target.checked })} />
                  <span>Show captions</span>
                </label>
                <div className={`style-grid${edit.captions ? "" : " dim"}`}>
                  {options.caption_styles.map((item) => (
                    <button key={item.id} className={`cap-style ${edit.caption_style === item.id ? "on" : ""}`}
                      onClick={() => set({ caption_style: item.id, captions: true })}>
                      <span className="sample" style={{ WebkitTextStroke: `${Math.max(1, item.outline / 4)}px #000` }}>
                        <i style={{ color: item.spoken }}>WOW </i><i style={{ color: item.pending }}>okay</i>
                      </span>
                      {item.label}
                    </button>
                  ))}
                </div>
                <div className="chips" aria-label="Where captions go">
                  {options.caption_places.map((item) => (
                    <button key={item.id} className={edit.caption_place === item.id ? "on" : ""}
                      onClick={() => set({ caption_place: item.id })}>{item.label}</button>
                  ))}
                </div>
              </>
            )}

            {tab === "hook" && (
              <>
                <label className="switch">
                  <input type="checkbox" checked={edit.hook} onChange={(e) => set({ hook: e.target.checked })} />
                  <span>Show a hook at the start</span>
                </label>
                <label><span className="lbl">Hook text <span className="num">{edit.hook_text.length}/60</span></span>
                  <input maxLength={60} value={edit.hook_text} placeholder="WAIT FOR IT"
                    onChange={(e) => set({ hook_text: e.target.value, hook: true })} />
                </label>
                <div className="chips">
                  {["WAIT FOR IT", "HE DIDN'T EXPECT THIS", "NO WAY", "WATCH TILL THE END", "THIS IS INSANE"].map((text) => (
                    <button key={text} onClick={() => set({ hook_text: text, hook: true })}>{text}</button>
                  ))}
                </div>
                <label><span className="lbl">Shows for <span className="num">{edit.hook_seconds.toFixed(1)} s</span></span>
                  <input type="range" min={1} max={10} step={0.5} value={edit.hook_seconds}
                    onChange={(e) => set({ hook_seconds: Number(e.target.value) })} />
                </label>
              </>
            )}

            {tab === "frame" && (
              <>
                <div className="frame-grid">
                  {options.frames.filter((item) => item.id !== "custom" || options.custom_frame).map((item) => (
                    <button key={item.id} className={`frame-pick ${edit.frame === item.id ? "on" : ""}`}
                      onClick={() => set({ frame: item.id })}>
                      <span className="mini">
                        {still && <img src={still} alt="" />}
                        {item.id !== "none" && (
                          <img src={mediaUrl(`${item.image}?color=${encodeURIComponent(edit.frame_color)}&v=${frameStamp}`)} alt="" />
                        )}
                      </span>
                      {item.label}
                    </button>
                  ))}
                </div>
                {COLOURED.has(edit.frame) && (
                  <div className="swatches" aria-label="Frame colour">
                    {COLOURS.map((colour) => (
                      <button key={colour} aria-label={colour} className={edit.frame_color === colour ? "on" : ""}
                        style={{ background: colour }} onClick={() => set({ frame_color: colour })} />
                    ))}
                  </div>
                )}
                <label className="app-btn ghost file-btn">
                  <Upload size={17} /> Use your own frame picture
                  <input type="file" accept="image/png,image/jpeg,image/webp" className="sr-only"
                    onChange={(e) => e.target.files?.[0] && void uploadFrame(e.target.files[0])} />
                </label>
                <p className="hint">A tall PNG with a see-through middle works best.</p>
              </>
            )}

            {tab === "stickers" && (
              <>
                {sticker ? (
                  <div className="picked">
                    <img src={mediaUrl(`/api/app/editor-sticker/${sticker.emoji}`)} alt="" />
                    <label>Size
                      <input type="range" min={0.08} max={0.6} step={0.01} value={sticker.size}
                        onChange={(e) => setSticker(picked, { size: Number(e.target.value) })} />
                    </label>
                    <label><span className="lbl">Shows for <span className="num">{(sticker.to - sticker.from).toFixed(1)} s</span></span>
                      <input type="range" min={0.3} max={Math.max(0.3, length - sticker.from)} step={0.1} value={sticker.to - sticker.from}
                        onChange={(e) => setSticker(picked, { to: round(sticker.from + Number(e.target.value)) })} />
                    </label>
                    <button className="app-btn ghost" onClick={() => {
                      set({ stickers: edit.stickers.filter((_, i) => i !== picked) });
                      setPicked(-1);
                    }}><Trash2 size={16} /> Remove</button>
                    <button className="icon" aria-label="Done" onClick={() => setPicked(-1)}><X size={18} /></button>
                  </div>
                ) : <p className="hint">Tap a sticker to add it where the playhead is. Drag it on the picture.</p>}
                <div className="sticker-grid">
                  {options.stickers.map((item) => (
                    <button key={item.id} aria-label={`Add sticker ${item.id}`} onClick={() => addSticker(item.id)}>
                      <img src={mediaUrl(item.image)} alt="" loading="lazy" />
                    </button>
                  ))}
                </div>
              </>
            )}

            {tab === "sounds" && (
              <>
                <p className="hint">Sounds are made by the app, so they are free to use. Each one is added at the playhead.</p>
                <div className="sound-list">
                  {options.sounds.map((item) => (
                    <div key={item.id} className="sound">
                      <button className="icon" aria-label={`Play ${item.label}`}
                        onClick={() => void new Audio(mediaUrl(item.audio)).play().catch(() => toast.error("Could not play the sound."))}>
                        <Play size={16} />
                      </button>
                      <span>{item.label}</span>
                      <button className="app-btn ghost" onClick={() => addSound(item.id)}><Plus size={16} /> Add</button>
                    </div>
                  ))}
                </div>
                {edit.sounds.length > 0 && (
                  <div className="placed">
                    <b>On this clip</b>
                    {edit.sounds.map((item, i) => (
                      <div key={i} className="sound">
                        <Music size={16} />
                        <span>{options.sounds.find((s) => s.id === item.sound)?.label} at {item.at.toFixed(1)} s</span>
                        <input type="range" aria-label="Volume" min={0.1} max={1} step={0.05} value={item.volume}
                          onChange={(e) => set({ sounds: edit.sounds.map((s, j) => (j === i ? { ...s, volume: Number(e.target.value) } : s)) })} />
                        <button className="icon" aria-label="Remove sound"
                          onClick={() => set({ sounds: edit.sounds.filter((_, j) => j !== i) })}><Trash2 size={16} /></button>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}
          </div>
          <button className="reset" onClick={() => void reset()}><RotateCcw size={15} /> Start over</button>
        </div>
      </div>

      <div className="timeline">
        <div className="tl-row">
          <span className="tl-name"><Wand2 size={14} /> Trim</span>
          <div className="tl-track trim" ref={trimBar}
            onPointerDown={(event) => drag(event, trimBar.current!, (x) => {
              const at = win.from + x * span;
              if (at >= edit.start && at <= edit.end) setNow(round(at - edit.start));
            })}>
            {strip && <img className="thumbs" src={strip} alt="" draggable={false} />}
            <div className="shade" style={{ left: 0, width: pct(edit.start) }} />
            <div className="shade" style={{ left: pct(edit.end), right: 0 }} />
            <div className="sel" style={{ left: pct(edit.start), width: `${(length / span) * 100}%` }} onPointerDown={onTrim("move")}>
              <span className="grip l" role="slider" aria-label="Clip start" aria-valuenow={edit.start} tabIndex={0}
                onPointerDown={onTrim("start")}
                onKeyDown={(e) => {
                  if (e.key === "ArrowLeft") set({ start: round(Math.max(0, edit.start - 0.5)) });
                  if (e.key === "ArrowRight") set({ start: round(Math.min(edit.end - 3, edit.start + 0.5)) });
                }} />
              <span className="grip r" role="slider" aria-label="Clip end" aria-valuenow={edit.end} tabIndex={0}
                onPointerDown={onTrim("end")}
                onKeyDown={(e) => {
                  if (e.key === "ArrowLeft") set({ end: round(Math.max(edit.start + 3, edit.end - 0.5)) });
                  if (e.key === "ArrowRight") set({ end: round(Math.min(opened.source.duration, edit.end + 0.5)) });
                }} />
            </div>
          </div>
          <span className="tl-time num">{clock(win.from)}–{clock(win.to)}</span>
        </div>

        <div className="tl-clip" onPointerDown={onClipBar}>
          <div className="tl-row">
            <span className="tl-name"><Type size={14} /> Hook</span>
            <div className="tl-track lane" ref={clipBar}>
              {edit.hook && <span className="bit hook" style={{ width: `${Math.min(100, (edit.hook_seconds / length) * 100)}%` }}>Hook</span>}
            </div>
          </div>
          <div className="tl-row">
            <span className="tl-name"><Smile size={14} /> Stickers</span>
            <div className="tl-track lane">
              {edit.stickers.map((item, i) => (
                <span key={i} className={`bit stk${i === picked ? " on" : ""}`} onPointerDown={moveSticker(i)}
                  style={{ left: `${(item.from / length) * 100}%`, width: `${((item.to - item.from) / length) * 100}%` }}>
                  <img src={mediaUrl(`/api/app/editor-sticker/${item.emoji}`)} alt="" draggable={false} />
                </span>
              ))}
            </div>
          </div>
          <div className="tl-row">
            <span className="tl-name"><Music size={14} /> Sounds</span>
            <div className="tl-track lane">
              {edit.sounds.map((item, i) => (
                <span key={i} className="dot" title={item.sound} onPointerDown={moveSound(i)}
                  style={{ left: `${(item.at / length) * 100}%` }} />
              ))}
            </div>
          </div>
          <div className="tl-row">
            <span className="tl-name"><ImageIcon size={14} /> {clock(now)}</span>
            <div className="tl-track ruler">
              {Array.from({ length: 5 }, (_, i) => <span key={i} style={{ left: `${i * 25}%` }}>{clock((length * i) / 4)}</span>)}
            </div>
          </div>
          <div className="playhead" style={{ left: `calc(var(--tl-name) + (100% - var(--tl-name)) * ${length ? now / length : 0})` }} />
        </div>
      </div>
    </div>,
    document.body,
  );
}
