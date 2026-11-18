"""ffmpeg assembly: scene clips -> concat -> captions + audio mix."""

from __future__ import annotations

from pathlib import Path

from .util import ffmpeg, log, warn


def _geom(cfg) -> tuple[int, int, int]:
    return (
        int(cfg("video.width", 1080)),
        int(cfg("video.height", 1920)),
        int(cfg("video.fps", 30)),
    )


def _encode_args(cfg) -> list[str]:
    return [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(_geom(cfg)[2]),
    ]


def scene_clip(media: Path | None, kind: str, duration: float, out: Path, cfg) -> None:
    """One silent 9:16 clip of exactly `duration` seconds."""
    w, h, fps = _geom(cfg)
    duration = max(1.0, duration)
    fit = (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1,fps={fps}"
    )

    if media and kind == "video":
        ffmpeg(
            [
                "-stream_loop",
                "-1",
                "-i",
                str(media),
                "-t",
                f"{duration:.3f}",
                "-vf",
                fit,
                "-an",
                *_encode_args(cfg),
                str(out),
            ]
        )
        return

    if media and kind == "image":
        if cfg("photo_zoom", True):
            frames = max(2, int(round(duration * fps)))
            vf = (
                f"scale={int(w * 1.5)}:{int(h * 1.5)}:force_original_aspect_ratio=increase,"
                f"crop={int(w * 1.5)}:{int(h * 1.5)},"
                f"zoompan=z='min(zoom+0.0009,1.14)':x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps},setsar=1"
            )
            try:
                ffmpeg(
                    [
                        "-i",
                        str(media),
                        "-vf",
                        vf,
                        "-t",
                        f"{duration:.3f}",
                        "-an",
                        *_encode_args(cfg),
                        str(out),
                    ]
                )
                return
            except RuntimeError as exc:
                warn(f"zoompan failed ({exc}); using static image")
        ffmpeg(
            [
                "-loop",
                "1",
                "-i",
                str(media),
                "-t",
                f"{duration:.3f}",
                "-vf",
                fit,
                "-an",
                *_encode_args(cfg),
                str(out),
            ]
        )
        return

    # No footage: animated gradient placeholder so the video is still valid.
    try:
        ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"gradients=s={w}x{h}:c0=0x0F172A:c1=0x243B53:d={duration:.2f}:r={fps}",
                "-t",
                f"{duration:.3f}",
                "-vf",
                f"setsar=1,fps={fps}",
                "-an",
                *_encode_args(cfg),
                str(out),
            ]
        )
    except RuntimeError:
        ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x0F172A:s={w}x{h}:r={fps}",
                "-t",
                f"{duration:.3f}",
                "-vf",
                f"setsar=1,fps={fps}",
                "-an",
                *_encode_args(cfg),
                str(out),
            ]
        )


def concat(parts: list[Path], out: Path, workdir: Path, list_name: str, reencode: bool = False) -> None:
    lines = ["file '" + str(p).replace("\\", "/") + "'" for p in parts]
    (workdir / list_name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    args = ["-f", "concat", "-safe", "0", "-i", list_name]
    args += ["-c", "copy"] if not reencode else ["-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p"]
    args += [str(out)]
    ffmpeg(args, cwd=workdir)


def assemble_voice(
    parts: list[Path],
    offsets: list[float],
    total: float,
    out: Path,
    workdir: Path,
) -> None:
    """Lay each scene's voice onto one silent bed at its exact start time.

    Concatenating mp3 files adds encoder padding frames per file, which makes the
    voice track slowly longer than the picture and drags captions out of sync.
    Placing every clip at an absolute offset keeps voice time identical to the
    timeline the captions were built on.
    """
    total = max(0.1, total)
    args = ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total:.3f}"]
    for part in parts:
        args += ["-i", str(part)]

    chains: list[str] = []
    labels = ["[0:a]"]
    for index, (_, start) in enumerate(zip(parts, offsets), start=1):
        delay = max(0, int(round(start * 1000)))
        chains.append(
            f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"adelay={delay}:all=1[scene{index}]"
        )
        labels.append(f"[scene{index}]")
    chains.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[a]"
    )

    ffmpeg(
        [
            *args,
            "-filter_complex",
            ";".join(chains),
            "-map",
            "[a]",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "4",
            str(out),
        ],
        cwd=workdir,
    )


def mux(
    video: Path,
    voice: Path,
    music: Path | None,
    subs: Path | None,
    out: Path,
    workdir: Path,
    cfg,
    total: float,
) -> None:
    """Burn captions, mix voice + ducked music, encode the final mp4."""
    volume = float(cfg("music_volume", 0.10))
    fade_out_start = max(0.0, total - 1.2)

    video_chain = f"[0:v]ass={subs.name}[v]" if subs else "[0:v]null[v]"
    audio_chain = "[1:a]aresample=48000[vo]"
    if music:
        audio_chain += (
            f";[2:a]aresample=48000,volume={volume},afade=t=in:st=0:d=1.5[mu]"
            f";[vo][mu]amix=inputs=2:duration=first:normalize=0,"
            f"alimiter=limit=0.95,afade=t=out:st={fade_out_start:.2f}:d=1.2[a]"
        )
    else:
        audio_chain += ";[vo]anull[a]"

    args = ["-i", video.name, "-i", voice.name]
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
    args += [
        "-filter_complex",
        f"{video_chain};{audio_chain}",
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        str(cfg("video.preset", "medium")),
        "-crf",
        str(cfg("video.crf", 19)),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-shortest",
        "-movflags",
        "+faststart",
        str(out),
    ]

    try:
        ffmpeg(args, cwd=workdir)
    except RuntimeError as exc:
        if not subs:
            raise
        warn(f"caption burn failed ({exc}); rendering without captions")
        video_chain = "[0:v]null[v]"
        args[args.index("-filter_complex") + 1] = f"{video_chain};{audio_chain}"
        ffmpeg(args, cwd=workdir)


def pick_music(cfg) -> Path | None:
    import random

    folder = cfg.dir("paths.assets", "assets") / "music"
    if not folder.exists():
        return None
    tracks = [p for p in folder.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg")]
    if not tracks:
        return None
    return random.choice(tracks)
