import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent } from "react";
import { Link } from "react-router-dom";
import toast from "react-hot-toast";
import {
  ArrowLeft,
  Download,
  FileVideo,
  Link2,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Scissors,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import * as api from "../api/client";
import PublishPanel from "../components/PublishPanel";
import type { SourceFrameInfo } from "../api/client";
import type { StudioClip, StudioJob, StudioOverview } from "../types";
import "../studio.css";

/* ------------------------------------------------------------------ helpers */

type Style = "card" | "reel" | "plain";

const asStyle = (value: string | null | undefined): Style =>
  value === "card" || value === "plain" ? value : "reel";

const fmt = (seconds: number | null | undefined): string => {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
};

const pct = (value: number, total: number): number =>
  total > 0 ? Math.min(100, Math.max(0, (value / total) * 100)) : 0;

const STAGE_TABS = ["source clip", "segments", "b-roll", "assets"] as const;

const LANES = ["hook", "captions", "b-roll", "audio"] as const;

/* -------------------------------------------------------------------- page */

export default function ClipStudioPage() {
  const [overview, setOverview] = useState<StudioOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(0);
  const [tab, setTab] = useState<(typeof STAGE_TABS)[number]>("source clip");
  const [hook, setHook] = useState("");
  const [style, setStyle] = useState<Style>("reel");
  const [split, setSplit] = useState(45);
  const [facecam, setFacecam] = useState("");
  const [facecamCandidates, setFacecamCandidates] = useState<
    { corner: string; score: number; box: string }[]
  >([]);
  const [detecting, setDetecting] = useState(false);
  const [sourceFrame, setSourceFrame] = useState<SourceFrameInfo | null>(null);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [pick, setPick] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState("");
  const [playing, setPlaying] = useState(false);
  const [videoAspect, setVideoAspect] = useState<number | null>(null);
  const [time, setTime] = useState(0);
  const [trimOpen, setTrimOpen] = useState(false);
  const [trimStart, setTrimStart] = useState("0");
  const [trimEnd, setTrimEnd] = useState("");

  const [dialog, setDialog] = useState(false);
  const [sourceKind, setSourceKind] = useState<"url" | "file">("url");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState("");
  const [count, setCount] = useState(3);
  const [gameplay, setGameplay] = useState(false);
  const [newFacecam, setNewFacecam] = useState("");
  const [template, setTemplate] = useState("creator-reel");
  const [job, setJob] = useState<StudioJob | null>(null);
  const [starting, setStarting] = useState(false);

  const videoRef = useRef<HTMLVideoElement>(null);
  const selectedFilename = useRef("");
  selectedFilename.current = overview?.clips[selected]?.filename || "";

  const load = useCallback(async () => {
    try {
      const data = await api.studioOverview();
      setOverview(data);
      setError("");
      const sameClip = data.clips.findIndex(item => item.filename === selectedFilename.current);
      setSelected(sameClip >= 0 ? sameClip : 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not reach the studio API");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const id = sessionStorage.getItem("shorts-studio-job");
    if (id) api.getStudioJob(id).then(setJob).catch(() => sessionStorage.removeItem("shorts-studio-job"));
  }, [load]);

  const clips = overview?.clips ?? [];
  const clip: StudioClip | null = clips[selected] ?? null;
  const duration = Number(clip?.duration) || 0;

  useEffect(() => {
    if (!clip) {
      setHook("");
      return;
    }
    setHook(clip.hook || "");
    setStyle(asStyle(clip.style));
    setFacecam(clip.facecam || "");
    setFacecamCandidates([]);
    setSourceFrame(null);
    setPick(null);
    setSplit(Math.round(Number(clip.split_ratio ?? overview?.settings.split_ratio ?? 0.45) * 100));
    setTrimStart("0");
    setTrimEnd(duration ? String(Math.round(duration * 10) / 10) : "");
    setTime(0);
    setPlaying(false);
    setVideoAspect(null);
    setTrimOpen(false);
  }, [clip?.filename, clip?.hook, clip?.style, clip?.split_ratio, duration, overview?.settings.split_ratio]);

  useEffect(() => {
    if (!job || (job.status !== "queued" && job.status !== "running")) return;
    const id = window.setInterval(async () => {
      try {
        const next = await api.getStudioJob(job.id);
        setJob(next);
        if (next.status === "done" || next.status === "failed") {
          window.clearInterval(id);
          void load();
          if (next.status === "done") toast.success("Job finished — clips refreshed");
          else toast.error("Job failed — open the log for the reason");
        }
      } catch {
        /* keep polling */
      }
    }, 2200);
    return () => window.clearInterval(id);
  }, [job?.id, job?.status, load]);

  const regularTools = useMemo(
    () => (overview?.tools ?? []).filter((tool) => tool.id > 0).sort((a, b) => a.id - b.id),
    [overview]
  );
  const coreTools = useMemo(
    () => (overview?.tools ?? []).filter((tool) => tool.id === 0),
    [overview]
  );

  const thumbStart = Math.min(Math.max(0, selected - 1), Math.max(0, clips.length - 4));
  const thumbs = clips.slice(thumbStart, thumbStart + 4);

  /* ---------------------------------------------------------------- actions */

  const togglePlay = () => {
    const el = videoRef.current;
    if (!el) return;
    if (el.paused) {
      void el.play();
      setPlaying(true);
    } else {
      el.pause();
      setPlaying(false);
    }
  };

  const seek = (event: MouseEvent<HTMLDivElement>) => {
    const el = videoRef.current;
    if (!el || !duration) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    el.currentTime = ratio * duration;
    setTime(ratio * duration);
  };

  const takeClip = () => {
    if (!clip) return;
    const anchor = document.createElement("a");
    anchor.href = clip.download;
    anchor.download = clip.filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    toast.success("Downloading the ready-to-post clip");
  };

  const rerender = async () => {
    if (!clip) return;
    setBusy("rerender");
    try {
      if (hook.trim() !== (clip.hook || "").trim()) {
        await api.studioSetHook(clip.filename, hook.trim());
      }
      const next = await api.studioRerender(clip.filename, {
        style,
        split_ratio: split / 100,
        facecam: facecam.trim() === (clip.facecam || "") ? undefined : facecam.trim(),
      });
      sessionStorage.setItem("shorts-studio-job", next.id);
      setJob(next);
      setDialog(true);
      toast.success("Re-cut started");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Re-cut failed");
    } finally {
      setBusy("");
    }
  };

  const trim = async () => {
    if (!clip) return;
    setBusy("trim");
    try {
      const made = await api.studioTrim(
        clip.filename,
        Number(trimStart) || 0,
        trimEnd.trim() ? Number(trimEnd) : null
      );
      toast.success(`Trimmed clip saved: ${made.filename ?? "out/"}`);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Trim failed");
    } finally {
      setBusy("");
    }
  };

  const upload = async () => {
    if (!clip) return;
    setBusy("upload");
    try {
      const result = await api.studioUpload(clip.filename, { dry_run: true });
      const detail = String((result as { detail?: unknown }).detail ?? "dry run passed");
      toast.success(detail);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Upload check failed");
    } finally {
      setBusy("");
    }
  };

  const detectFacecam = async () => {
    if (!clip) return;
    setDetecting(true);
    try {
      const guess = await api.studioDetectFacecam(clip.filename);
      setFacecamCandidates(guess.candidates || []);
      if (guess.box) {
        setFacecam(guess.box);
        toast.success(
          `${guess.accepted ? "Facecam found" : "Best guess"}: ${guess.box} (source ${guess.width}x${guess.height}) — try the corner chips`
        );
      } else if (guess.candidates?.length) {
        toast.success(`Source ${guess.width}x${guess.height} — pick a corner below`);
      } else {
        toast.error("No facecam rectangle found — enter x:y:w:h yourself");
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Detection failed");
    } finally {
      setDetecting(false);
    }
  };

  const openSourceFrame = async () => {
    if (!clip) return;
    setSourceLoading(true);
    try {
      const info = await api.studioSourceFrame(clip.filename);
      setSourceFrame(info);
      setPick(null);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not load the source frame");
    } finally {
      setSourceLoading(false);
    }
  };

  const pickPoint = (event: MouseEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)),
    };
  };

  const pickDown = (event: MouseEvent<HTMLDivElement>) => {
    event.preventDefault();
    const point = pickPoint(event);
    setDragging(true);
    setPick({ x0: point.x, y0: point.y, x1: point.x, y1: point.y });
  };

  const pickMove = (event: MouseEvent<HTMLDivElement>) => {
    if (!dragging || !pick) return;
    const point = pickPoint(event);
    setPick({ ...pick, x1: point.x, y1: point.y });
  };

  const pickUp = () => {
    if (!dragging || !pick || !sourceFrame) {
      setDragging(false);
      return;
    }
    const left = Math.min(pick.x0, pick.x1);
    const top = Math.min(pick.y0, pick.y1);
    const width = Math.abs(pick.x1 - pick.x0);
    const height = Math.abs(pick.y1 - pick.y0);
    if (width > 0.01 && height > 0.01) {
      const x = Math.round(left * sourceFrame.source_width);
      const y = Math.round(top * sourceFrame.source_height);
      const w = Math.round(width * sourceFrame.source_width);
      const h = Math.round(height * sourceFrame.source_height);
      setFacecam(`${x}:${y}:${w}:${h}`);
      toast.success(`Facecam box set: ${x}:${y}:${w}:${h}`);
    }
    setDragging(false);
  };

  const existingBox = useMemo(() => {
    if (!sourceFrame) return null;
    const parts = facecam.split(":").map(Number);
    if (parts.length !== 4 || parts.some((value) => !Number.isFinite(value))) return null;
    const [x, y, w, h] = parts;
    if (w <= 0 || h <= 0) return null;
    return {
      left: x / sourceFrame.source_width,
      top: y / sourceFrame.source_height,
      width: w / sourceFrame.source_width,
      height: h / sourceFrame.source_height,
    };
  }, [facecam, sourceFrame]);

  const pickRect = pick
    ? {
        left: Math.min(pick.x0, pick.x1),
        top: Math.min(pick.y0, pick.y1),
        width: Math.abs(pick.x1 - pick.x0),
        height: Math.abs(pick.y1 - pick.y0),
      }
    : existingBox;

  const startJob = async () => {
    if (sourceKind === "url" && !url.trim()) {
      toast.error("Paste a video link first");
      return;
    }
    if (sourceKind === "file" && !file.trim()) {
      toast.error("Give a path to a file on this PC");
      return;
    }
    setStarting(true);
    try {
      const next = await api.startStudioJob({
        source: sourceKind,
        url: url.trim(),
        file: file.trim(),
        template,
        count,
        gameplay,
        facecam: newFacecam.trim(),
      });
      sessionStorage.setItem("shorts-studio-job", next.id);
      setJob(next);
      toast.success("Clip job queued — the pipeline is working");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start the job");
    } finally {
      setStarting(false);
    }
  };

  /* ----------------------------------------------------------------- render */

  const jobRunning = job != null && (job.status === "queued" || job.status === "running");

  return (
    <div className="studio">
      {/* -------------------------------------------------------------- header */}
      <header className="studio-head">
        <div>
          <div className="studio-mono flex items-center gap-2" style={{ fontSize: 10, letterSpacing: "0.18em", color: "var(--dim)" }}>
            <Link to="/" className="inline-flex items-center gap-1.5 hover:text-white" style={{ color: "inherit" }}>
              <ArrowLeft size={11} /> RRK
            </Link>
            <span style={{ color: "var(--dimmer)" }}>/</span>
            <span style={{ color: "var(--pink-soft)" }}>CLIP STUDIO</span>
            <span style={{ color: "var(--dimmer)" }}>/</span>
            <span>VI</span>
          </div>

          <div className="studio-headline" style={{ marginTop: 8 }}>
            <h1 className="studio-display studio-title">
              Clip <span className="pink">Studio</span>
            </h1>
            <span className="studio-display" style={{ fontSize: 26, color: "var(--pink)", marginLeft: 10 }}>
              / VI
            </span>
          </div>

          <div className="studio-sub studio-mono" style={{ fontSize: 10, letterSpacing: "0.16em", textTransform: "uppercase", color: "var(--dim)" }}>
            <span style={{ color: "var(--pink-soft)" }}>OBS + 22 OTHER REPOS</span>
            <span style={{ color: "var(--dimmer)" }}>|</span>
            <span>{overview?.count ?? 0} CLIPS READY</span>
            <span style={{ color: "var(--dimmer)" }}>|</span>
            <span>{overview?.channels.length ?? 0} CHANNELS</span>
            <span style={{ color: "var(--dimmer)" }}>|</span>
            <span style={{ color: "var(--cyan)" }}>{overview?.tools_ready ?? 0} TOOLS ONLINE</span>
          </div>
        </div>

        <div className="studio-meta">
          <div className="studio-mono" style={{ fontSize: 9, lineHeight: 1.7, color: "var(--dimmer)", textAlign: "right" }}>
            <div>{overview?.out_dir ?? "out/"}</div>
            <div>LOCAL RENDERING</div>
          </div>

          {jobRunning && (
            <button type="button" className="studio-chip pink" onClick={() => setDialog(true)}>
              <Loader2 size={10} className="animate-spin" /> {job?.status}
            </button>
          )}

          <div className="studio-badge" aria-label="Grand Theft Clip">
            <span className="b1">Grand</span>
            <span className="b2">Theft Clip</span>
            <span className="b3">clip it. ship it.</span>
          </div>

          <button type="button" className="studio-btn" onClick={() => void load()} title="Refresh clips">
            <RefreshCw size={12} />
          </button>
          <button type="button" className="studio-btn pink" onClick={() => setDialog(true)}>
            <Plus size={13} /> new clip
          </button>
        </div>
      </header>

      {/* ---------------------------------------------------------------- main */}
      <div className="studio-main">
        <section className="studio-left">
          <div className="flex items-center justify-between gap-3" style={{ marginBottom: 10 }}>
            <div className="studio-mono" style={{ fontSize: 9, letterSpacing: "0.16em", color: "var(--dim)", textTransform: "uppercase" }}>
              <span style={{ color: "var(--pink)" }}>{selected + 1 < 10 ? `0${selected + 1}` : selected + 1}</span>
              {" / "}
              {clip?.channel || "source"}
              {" · "}
              {clip?.layout || "auto"}
            </div>
            <div className="studio-tabs" role="tablist" aria-label="Source views">
              {STAGE_TABS.map((item) => (
                <button
                  key={item}
                  type="button"
                  role="tab"
                  aria-selected={tab === item}
                  className="studio-tab"
                  data-active={tab === item}
                  onClick={() => setTab(item)}
                >
                  {item}
                </button>
              ))}
            </div>
          </div>

          <div className="studio-stage">
            {clip ? (
              <div
                className="studio-stage-inner"
                style={{ aspectRatio: String(videoAspect || 9 / 16) }}
              >
                <video
                  key={clip.filename}
                  ref={videoRef}
                  src={clip.url}
                  poster={clip.thumb}
                  playsInline
                  preload="metadata"
                  onClick={togglePlay}
                  onLoadedMetadata={(event) => {
                    const element = event.currentTarget;
                    if (element.videoWidth && element.videoHeight) {
                      setVideoAspect(element.videoWidth / element.videoHeight);
                    }
                  }}
                  onTimeUpdate={(event) => setTime(event.currentTarget.currentTime)}
                  onEnded={() => setPlaying(false)}
                />

                {clip.facecam ? (
                  <div
                    className="crop-box pink"
                    style={{ right: "4%", top: "3%", width: "28%", height: "24%" }}
                  >
                    <span className="crop-tag">facecam bubble</span>
                  </div>
                ) : (
                  <div className="crop-box" style={{ left: "33%", top: "36%", width: "26%", height: "32%" }}>
                    <span className="crop-tag">#1 facecam</span>
                    <i className="studio-handle" style={{ left: -3, top: -3 }} />
                    <i className="studio-handle" style={{ right: -3, top: -3 }} />
                    <i className="studio-handle" style={{ left: -3, bottom: -3 }} />
                    <i className="studio-handle" style={{ right: -3, bottom: -3 }} />
                  </div>
                )}

                {(hook.trim() !== (clip.hook || "").trim() || !clip.hook) && (
                  <div className="studio-hook">{hook || clip.title}</div>
                )}
              </div>
            ) : (
              <div className="studio-stage-empty">
                <FileVideo size={30} style={{ color: "var(--pink)" }} />
                <p className="studio-mono" style={{ fontSize: 11, letterSpacing: "0.12em", textTransform: "uppercase", maxWidth: 300 }}>
                  No clips in out/ yet. Start a job and the pipeline will cut the first one.
                </p>
                <button type="button" className="studio-btn pink" onClick={() => setDialog(true)}>
                  <Plus size={13} /> make clips
                </button>
              </div>
            )}
          </div>

          <div className="studio-timebar">
            <button type="button" className="studio-play" onClick={togglePlay} disabled={!clip} aria-label={playing ? "Pause" : "Play"}>
              {playing ? <Pause size={13} /> : <Play size={13} style={{ marginLeft: 1 }} />}
            </button>
            <span className="studio-mono" style={{ fontSize: 10, color: "var(--dim)", minWidth: 44 }}>
              {fmt(time)}
            </span>
            <div className="studio-scrub" onClick={seek} role="presentation">
              <div className="studio-scrub-fill" style={{ width: `${pct(time, duration)}%` }} />
            </div>
            <span className="studio-mono" style={{ fontSize: 10, color: "var(--pink-soft)", minWidth: 44, textAlign: "right" }}>
              {clip ? fmt(duration) : "--:--"}
            </span>
          </div>

          <div className="flex items-center justify-between gap-3" style={{ marginTop: 10, flexWrap: "wrap" }}>
            <div className="flex items-center gap-2">
              <span className="studio-chip pink">{clip?.style ?? "reel"}</span>
              <span className="studio-chip">{clip ? `${Math.round((clip.split_ratio ?? 0.45) * 100)}% split` : "auto crop"}</span>
              {clip?.captions && <span className="studio-chip cyan">word captions</span>}
              {clip?.facecam && <span className="studio-chip cyan">facecam {clip.facecam}</span>}
              {clip?.lut && <span className="studio-chip">{clip.lut}</span>}
            </div>
            <div className="studio-mono" style={{ fontSize: 9, color: "var(--dimmer)", letterSpacing: "0.12em" }}>
              {clip ? clip.filename : "no selection"}
            </div>
          </div>

          {error && (
            <div className="studio-mono" style={{ marginTop: 10, padding: "8px 10px", border: "1px solid rgba(255,91,110,.4)", background: "rgba(255,91,110,.08)", color: "#ff8b98", fontSize: 10 }}>
              {error} — is the backend running on :8000?
            </div>
          )}

          {loading && (
            <div className="studio-mono" style={{ marginTop: 10, fontSize: 10, color: "var(--dim)" }}>
              <Loader2 size={11} className="animate-spin inline" /> reading out/ …
            </div>
          )}
        </section>

        {/* ------------------------------------------------------------- right */}
        <aside className="studio-right">
          <div className="right-full">
            <div className="studio-section-title" style={{ marginTop: 0 }}>
              Analyze each clip with the ai
              <span className="studio-chip pink" style={{ marginLeft: 6 }}>{clips.length}</span>
            </div>

            <div className="studio-thumbs">
              {thumbs.length > 0 ? (
                thumbs.map((item, index) => {
                  const absolute = thumbStart + index;
                  return (
                    <button
                      key={item.filename}
                      type="button"
                      className="studio-thumb"
                      data-active={absolute === selected}
                      onClick={() => setSelected(absolute)}
                      title={item.title}
                    >
                      <img src={item.thumb} alt="" loading="lazy" />
                      <span className="studio-thumb-no">#{absolute + 1}</span>
                    </button>
                  );
                })
              ) : (
                <div className="studio-mono" style={{ gridColumn: "1 / -1", fontSize: 10, color: "var(--dimmer)", padding: "14px 0" }}>
                  moments appear here after the first run
                </div>
              )}
            </div>
          </div>

          <div className="right-full studio-panel" style={{ marginTop: 14 }}>
            <div className="studio-panel-head">
              <span className="studio-label" style={{ color: "var(--pink-soft)" }}>inspect / select</span>
              <span className="studio-mono" style={{ fontSize: 9, color: "var(--dimmer)" }}>
                {clip ? `SHORT_${String(selected + 1).padStart(2, "0")}` : "--"}
              </span>
            </div>

            <div style={{ padding: 12 }}>
              <label className="studio-label" htmlFor="hook-input">hook / headline</label>
              <input
                id="hook-input"
                className="studio-input"
                value={hook}
                onChange={(event) => setHook(event.target.value)}
                placeholder="the line that stops the scroll"
                style={{
                  marginTop: 6,
                  fontFamily: 'Impact, "Arial Black", sans-serif',
                  fontStyle: "italic",
                  textTransform: "uppercase",
                  fontSize: 18,
                  color: "var(--pink)",
                  letterSpacing: "0.01em",
                  padding: "8px 10px",
                }}
              />

              <div className="studio-section-title">position / crop</div>
              <div className="grid grid-cols-2 gap-3">
                <label className="studio-label">
                  style
                  <select
                    className="studio-select"
                    value={style}
                    onChange={(event) => setStyle(asStyle(event.target.value))}
                    style={{ marginTop: 6 }}
                  >
                    <option value="reel">reel</option>
                    <option value="card">card</option>
                    <option value="plain">plain</option>
                  </select>
                </label>
                <label className="studio-label">
                  split · {split}%
                  <input
                    type="range"
                    min={25}
                    max={75}
                    value={split}
                    onChange={(event) => setSplit(Number(event.target.value))}
                    className="studio-slider"
                    style={{ marginTop: 14 }}
                  />
                </label>
              </div>

              <label className="studio-label" style={{ display: "block", marginTop: 12 }}>
                facecam box (source pixels)
                <div className="flex gap-2" style={{ marginTop: 6 }}>
                  <input
                    className="studio-input"
                    value={facecam}
                    onChange={(event) => setFacecam(event.target.value)}
                    placeholder="x:y:w:h  e.g. 0:460:390:240"
                    inputMode="numeric"
                  />
                  <button
                    type="button"
                    className="studio-btn cyan"
                    onClick={() => void detectFacecam()}
                    disabled={!clip || detecting}
                    title="Run the pipeline auto-detector on this clip's source"
                  >
                    {detecting ? <Loader2 size={12} className="animate-spin" /> : <Wand2 size={12} />}
                    detect
                  </button>
                </div>
                {facecamCandidates.length > 0 && (
                  <div className="flex items-center gap-1.5 flex-wrap" style={{ marginTop: 7 }}>
                    <span className="studio-mono" style={{ fontSize: 8, color: "var(--dimmer)", letterSpacing: "0.1em" }}>PICK:</span>
                    {facecamCandidates.map((candidate) => (
                      <button
                        key={candidate.corner}
                        type="button"
                        className="studio-chip"
                        onClick={() => setFacecam(candidate.box)}
                        title={candidate.box}
                        style={{
                          cursor: "pointer",
                          color: candidate.box === facecam ? "var(--pink-soft)" : "var(--cyan)",
                          borderColor: candidate.box === facecam ? "var(--pink)" : "rgba(69,230,255,.35)",
                        }}
                      >
                        {candidate.corner} {candidate.score.toFixed(1)}x
                      </button>
                    ))}
                  </div>
                )}
                <div className="flex items-center gap-2" style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="studio-btn ghost"
                    onClick={() => void openSourceFrame()}
                    disabled={!clip || sourceLoading}
                  >
                    {sourceLoading ? <Loader2 size={12} className="animate-spin" /> : <FileVideo size={12} />}
                    pick on frame
                  </button>
                  {sourceFrame && (
                    <button type="button" className="studio-btn ghost" onClick={() => { setPick(null); setFacecam(""); }}>
                      <X size={12} /> clear
                    </button>
                  )}
                </div>

                {sourceFrame && (
                  <div
                    className="facecam-picker"
                    onMouseDown={pickDown}
                    onMouseMove={pickMove}
                    onMouseUp={pickUp}
                    onMouseLeave={() => setDragging(false)}
                    title="Drag a rectangle around the webcam"
                  >
                    <img src={sourceFrame.frame_url} alt="Source frame — drag the facecam box" draggable={false} />
                    {pickRect && (
                      <span
                        className="pick-box"
                        style={{
                          left: `${pickRect.left * 100}%`,
                          top: `${pickRect.top * 100}%`,
                          width: `${pickRect.width * 100}%`,
                          height: `${pickRect.height * 100}%`,
                        }}
                      />
                    )}
                  </div>
                )}

                <span className="studio-mono" style={{ display: "block", marginTop: 5, fontSize: 8.5, letterSpacing: "0.06em", color: "var(--dimmer)", textTransform: "none" }}>
                  reel overlays this box as a bubble; card splits it above the game.
                </span>
              </label>

              <div className="studio-section-title">signal</div>
              <div className="flex items-center justify-between" style={{ marginBottom: 5 }}>
                <span className="studio-mono" style={{ fontSize: 9, color: "var(--dim)" }}>AI SCORE</span>
                <span className="studio-mono" style={{ fontSize: 9, color: "var(--pink-soft)" }}>
                  {clip?.score != null ? `${Math.round(Number(clip.score) * 100)} / 100` : "n/a"}
                </span>
              </div>
              <div className="studio-scorebar">
                <span style={{ width: `${Math.round((Number(clip?.score) || 0) * 100)}%` }} />
              </div>

              <div className="flex items-center gap-2" style={{ marginTop: 10 }}>
                <div className="studio-meter" aria-hidden="true">
                  {Array.from({ length: 22 }).map((_, index) => (
                    <i
                      key={index}
                      style={{
                        height: `${18 + ((index * 29) % 70)}%`,
                        animationDelay: `${(index % 7) * 0.12}s`,
                        background: index > 17 ? "linear-gradient(180deg, var(--pink), #8a1442)" : undefined,
                      }}
                    />
                  ))}
                </div>
                <span className="studio-mono" style={{ fontSize: 8.5, color: "var(--dimmer)" }}>AUD</span>
              </div>
            </div>
          </div>

          <div className="right-full studio-panel" style={{ marginTop: 14 }}>
            <div className="studio-panel-head">
              <span className="studio-label" style={{ color: "var(--cyan)" }}>
                {clip ? `short_${String(selected + 1).padStart(2, "0")}` : "short"}
              </span>
              <span className="studio-chip">{clip ? fmt(duration) : "0:00"}</span>
            </div>

            <div style={{ padding: 12 }}>
              <p className="studio-mono" style={{ fontSize: 11, lineHeight: 1.5, color: "var(--ink)", marginBottom: 4, overflow: "hidden", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical" }}>
                {clip?.title ?? "No clip selected"}
              </p>
              <p className="studio-mono" style={{ fontSize: 9, lineHeight: 1.5, color: "var(--dimmer)", marginBottom: 10 }}>
                {clip?.reason || clip?.credit || "the pipeline fills this from the source transcript"}
              </p>

              <button type="button" className="studio-btn pink" style={{ width: "100%", padding: "12px 14px", fontSize: 11 }} onClick={takeClip} disabled={!clip}>
                <Download size={14} /> take the clip
              </button>

              <div className="grid grid-cols-2 gap-2" style={{ marginTop: 8 }}>
                <button type="button" className="studio-btn cyan" onClick={() => void rerender()} disabled={!clip || busy === "rerender"}>
                  {busy === "rerender" ? <Loader2 size={12} className="animate-spin" /> : <Wand2 size={12} />} re-cut
                </button>
                <button type="button" className="studio-btn" onClick={() => setTrimOpen((open) => !open)} disabled={!clip}>
                  <Scissors size={12} /> trim
                </button>
                <button type="button" className="studio-btn ghost" onClick={() => void upload()} disabled={!clip || busy === "upload"} style={{ gridColumn: "1 / -1" }}>
                  {busy === "upload" ? <Loader2 size={12} className="animate-spin" /> : <Upload size={12} />} upload check
                </button>
              </div>

              <PublishPanel key={clip?.filename || "connections"} clip={clip} />
              {trimOpen && clip && (
                <div style={{ marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--line)" }}>
                  <div className="studio-section-title" style={{ marginTop: 0 }}>trim to a new file</div>
                  <div className="grid grid-cols-2 gap-2">
                    <label className="studio-label">
                      start (s)
                      <input className="studio-input" value={trimStart} onChange={(event) => setTrimStart(event.target.value)} style={{ marginTop: 5 }} inputMode="decimal" />
                    </label>
                    <label className="studio-label">
                      end (s)
                      <input className="studio-input" value={trimEnd} onChange={(event) => setTrimEnd(event.target.value)} style={{ marginTop: 5 }} inputMode="decimal" />
                    </label>
                  </div>
                  <button type="button" className="studio-btn pink" style={{ width: "100%", marginTop: 8 }} onClick={() => void trim()} disabled={busy === "trim"}>
                    {busy === "trim" ? <Loader2 size={12} className="animate-spin" /> : <Scissors size={12} />} write trimmed clip
                  </button>
                </div>
              )}
            </div>
          </div>
        </aside>
      </div>

      {/* ------------------------------------------------------------ timeline */}
      <section className="studio-timeline">
        <div className="flex items-center justify-between gap-3" style={{ marginBottom: 6 }}>
          <div className="studio-mono" style={{ fontSize: 9, letterSpacing: "0.16em", textTransform: "uppercase", color: "var(--dim)" }}>
            source <span style={{ color: "var(--dimmer)" }}>/ sequence / captions</span>
          </div>
          <div className="studio-mono" style={{ fontSize: 9, letterSpacing: "0.12em", color: "var(--dimmer)", textTransform: "uppercase" }}>
            scene 01 <span style={{ color: "var(--pink-soft)" }}>/ short #{selected + 1}</span>
          </div>
        </div>

        <div className="studio-ruler">
          {Array.from({ length: 6 }).map((_, index) => (
            <span key={index}>{fmt((duration * index) / 5)}</span>
          ))}
        </div>

        <div style={{ position: "relative" }}>
          {LANES.map((lane) => (
            <div className="studio-lane" key={lane}>
              <span className="studio-lane-label">{lane}</span>
              <div className="studio-track">
                {lane === "hook" && clip && (
                  <span className="studio-block" style={{ left: 0, width: `${pct(Math.min(2, duration), duration)}%`, background: "var(--pink)" }}>
                    hook
                  </span>
                )}

                {lane === "captions" && clip &&
                  Array.from({ length: Math.max(1, Math.ceil(duration / 3)) }).slice(0, 14).map((_, index, list) => {
                    const start = (duration / list.length) * index;
                    const end = (duration / list.length) * (index + 1);
                    return (
                      <span
                        key={index}
                        className="studio-block"
                        style={{
                          left: `${pct(start, duration)}%`,
                          width: `calc(${pct(end - start, duration)}% - 2px)`,
                          background: index % 2 ? "var(--pink-soft)" : "var(--violet)",
                          color: "#160a1e",
                        }}
                      >
                        {index % 2 ? "caption" : "words"}
                      </span>
                    );
                  })}

                {lane === "b-roll" && clip && (
                  <span
                    className="studio-block"
                    style={{
                      left: `${pct(duration * 0.26, duration)}%`,
                      width: `${pct(duration * 0.3, duration)}%`,
                      background: "var(--cyan)",
                      color: "#04141a",
                    }}
                  >
                    facecam · tracking
                  </span>
                )}

                {lane === "audio" && (
                  <div className="studio-wave" aria-hidden="true">
                    {Array.from({ length: 90 }).map((_, index) => (
                      <i key={index} style={{ height: `${18 + ((index * 37) % 72)}%` }} />
                    ))}
                  </div>
                )}

                {time > 0 && duration > 0 && (
                  <span className="studio-playhead" style={{ left: `${pct(time, duration)}%` }} />
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* --------------------------------------------------------------- tools */}
      <section className="studio-tools">
        <div className="flex items-center justify-between gap-3" style={{ marginBottom: 4 }}>
          <div className="studio-mono" style={{ fontSize: 10, letterSpacing: "0.16em", textTransform: "uppercase", color: "var(--dim)" }}>
            The clipping tools <span style={{ color: "var(--pink)" }}>/ 22 repos</span>
          </div>
          <div className="studio-mono flex items-center gap-3" style={{ fontSize: 8.5, letterSpacing: "0.1em", color: "var(--dimmer)", textTransform: "uppercase" }}>
            <span className="inline-flex items-center gap-1"><i className="studio-dot ready" /> ready</span>
            <span className="inline-flex items-center gap-1"><i className="studio-dot external" /> external</span>
            <span className="inline-flex items-center gap-1"><i className="studio-dot missing" /> missing</span>
          </div>
        </div>

        <div className="studio-tools-grid">
          {regularTools.map((tool) => (
            <div className="studio-tool" key={tool.slug}>
              <span className="studio-tool-no">{String(tool.id).padStart(2, "0")}</span>
              <span style={{ minWidth: 0, flex: 1 }}>
                <a
                  href={tool.repo}
                  target="_blank"
                  rel="noreferrer"
                  className="studio-tool-name"
                  title={`${tool.name} — ${tool.what}`}
                  style={{ color: "inherit", textDecoration: "none" }}
                >
                  {tool.name}
                </a>
                <span className="studio-tool-repo">{tool.repo_label}</span>
              </span>
              <i className={`studio-dot ${tool.state}`} title={`${tool.name}: ${tool.state}`} />
            </div>
          ))}
        </div>

        <div className="flex items-center gap-3 flex-wrap" style={{ marginTop: 10 }}>
          {coreTools.map((tool) => (
            <span className="studio-chip" key={tool.slug} style={{ color: tool.installed ? "var(--lime)" : "#ff8b98" }}>
              <i className={`studio-dot ${tool.state}`} /> {tool.name}
            </span>
          ))}
          <span className="studio-mono" style={{ fontSize: 8.5, color: "var(--dimmer)", letterSpacing: "0.1em" }}>
            stream in → highlight → face punch-in → captions → post
          </span>
        </div>
      </section>

      {/* -------------------------------------------------------------- dialog */}
      {dialog && (
        <div className="studio-overlay" onClick={() => setDialog(false)} role="presentation">
          <div className="studio-dialog" onClick={(event) => event.stopPropagation()} role="dialog" aria-label="New clip job">
            <div className="studio-panel-head">
              <span className="studio-display" style={{ fontSize: 22, color: "var(--pink)" }}>
                {job ? "job monitor" : "new clip job"}
              </span>
              <button type="button" className="studio-btn dark" onClick={() => setDialog(false)} aria-label="Close">
                <X size={13} />
              </button>
            </div>

            <div style={{ padding: 14 }}>
              {!job && (
                <>
                  <div className="studio-tabs" style={{ marginBottom: 12 }}>
                    <button type="button" className="studio-tab" data-active={sourceKind === "url"} onClick={() => setSourceKind("url")}>
                      <Link2 size={10} className="inline" /> link
                    </button>
                    <button type="button" className="studio-tab" data-active={sourceKind === "file"} onClick={() => setSourceKind("file")}>
                      <FileVideo size={10} className="inline" /> file
                    </button>
                  </div>

                  {sourceKind === "url" ? (
                    <label className="studio-label">
                      video link
                      <input className="studio-input" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://youtube.com/watch?v=…" style={{ marginTop: 6 }} />
                    </label>
                  ) : (
                    <label className="studio-label">
                      path on this pc
                      <input className="studio-input" value={file} onChange={(event) => setFile(event.target.value)} placeholder="C:\vods\stream.mp4" style={{ marginTop: 6 }} />
                    </label>
                  )}

                  <div className="grid grid-cols-3 gap-3" style={{ marginTop: 12 }}>
                    <label className="studio-label">
                      template
                      <select className="studio-select" value={template} onChange={(event) => setTemplate(event.target.value)} style={{ marginTop: 6 }}>
                        {(overview?.templates || []).map(name => <option key={name} value={name}>{name}</option>)}
                      </select>
                    </label>
                    <label className="studio-label">
                      clips
                      <input className="studio-input" type="number" min={3} max={10} value={count} onChange={(event) => setCount(Number(event.target.value))} style={{ marginTop: 6 }} />
                    </label>
                    <label className="studio-label" style={{ display: "flex", flexDirection: "column", justifyContent: "flex-end", gap: 8, paddingBottom: 9 }}>
                      <span className="inline-flex items-center gap-2" style={{ textTransform: "none", letterSpacing: 0 }}>
                        <input type="checkbox" checked={gameplay} onChange={(event) => setGameplay(event.target.checked)} style={{ accentColor: "#ff2e88" }} />
                        gameplay
                      </span>
                    </label>
                  </div>

                  <label className="studio-label" style={{ display: "block", marginTop: 12 }}>
                    facecam box (optional, source pixels)
                    <input
                      className="studio-input"
                      value={newFacecam}
                      onChange={(event) => setNewFacecam(event.target.value)}
                      placeholder="x:y:w:h  e.g. 0:460:390:240"
                      style={{ marginTop: 6 }}
                    />
                  </label>

                  <p className="studio-mono" style={{ fontSize: 9, lineHeight: 1.55, color: "var(--dimmer)", marginTop: 12 }}>
                    Paste a YouTube video or live link and choose 3–10 clips. For a live stream, recording starts now and runs for one minute per requested clip.
                  </p>

                  <button type="button" className="studio-btn pink" style={{ width: "100%", marginTop: 12, padding: "12px 14px" }} onClick={() => void startJob()} disabled={starting || !Number.isInteger(count) || count < 3 || count > 10}>
                    {starting ? <Loader2 size={13} className="animate-spin" /> : <Wand2 size={13} />} make clips
                  </button>
                </>
              )}

              {job && (
                <>
                  <div className="flex items-center justify-between gap-3" style={{ marginBottom: 8 }}>
                    <span className="studio-chip pink">
                      {jobRunning && <Loader2 size={10} className="animate-spin" />}
                      {job.status}
                    </span>
                    <span className="studio-mono" style={{ fontSize: 9, color: "var(--dimmer)" }}>{job.label}</span>
                  </div>

                  {job.files && job.files.length > 0 && <div className="publish-fields">
                    <h3>Review your {job.files.length} clips</h3>
                    {job.files.map((name, index) => {
                      const found = clips.findIndex(item => item.filename === name);
                      return <button className="studio-btn" key={name} disabled={found < 0} onClick={() => {
                        setSelected(found); setDialog(false);
                      }}>{index + 1}. {clips[found]?.title || name}</button>;
                    })}
                  </div>}
                  <div className="studio-log">{job.log.length ? job.log.join("\n") : "waiting for the pipeline…"}</div>

                  <div className="grid grid-cols-2 gap-2" style={{ marginTop: 10 }}>
                    <button type="button" className="studio-btn" onClick={() => void load()}>
                      <RefreshCw size={12} /> refresh clips
                    </button>
                    <button type="button" className="studio-btn ghost" disabled={jobRunning} onClick={() => { sessionStorage.removeItem("shorts-studio-job"); setJob(null); setNewFacecam(""); }}>
                      <Plus size={12} /> another job
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
