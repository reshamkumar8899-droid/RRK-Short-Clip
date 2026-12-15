#!/usr/bin/env python3
"""One-click control menu for Shorts Studio.

Everything the menu does is a call to the existing `run.py` commands; the menu
never re-implements fetching, clipping or publishing. It only draws the screen,
asks for input and shells out to the project's venv.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LOGO_LINES = ("RRK", "SHORTS")
PIXEL = 2  # each bitmap pixel is drawn as two characters, so it looks square
LETTER_GAP = 1  # empty pixel columns between letters
ROW_GAP = 1  # blank rows between the two logo lines

PANEL_WIDTH = 60
SUB_TITLE = "A U T O   S H O R T S   S T U D I O"
GRADIENT = ((255, 60, 172), (150, 0, 210), (43, 134, 255))  # pink -> purple -> blue
SHADOW_RGB = (48, 0, 74)  # dark purple drop shadow
RESET = "\x1b[0m"

# 5x5 pixel letters. Rich mode swaps "#" for a full block; ASCII mode keeps "#".
_GLYPHS = {
    "R": ("####.", "#...#", "####.", "#..#.", "#...#"),
    "K": ("#...#", "#..#.", "###..", "#..#.", "#...#"),
    "S": (".####", "#....", ".###.", "....#", "####."),
    "H": ("#...#", "#...#", "#####", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", ".###."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#.."),
}

MENU_ITEMS = (
    ("1", "Make clips from a LINK", "paste a YouTube link"),
    ("2", "Make clips from a FILE", "a path on this PC"),
    ("3", "List clips in out/", "ready to upload"),
    ("4", "Upload a clip", "choose a template"),
    ("5", "Check that everything works", "doctor + selftest"),
    ("6", "Open the clips folder", "out/"),
    ("7", "Preview / trim a clip", "watch, cut start/end"),
    ("8", "Live Hunt a stream", "watch live, catch spikes"),
    ("9", "Earn with clips", "monetize on Vyro & more"),
    ("0", "Exit", "leave the menu"),
)

_RICH = False
_ANIMATED = False


# ----------------------------------------------------------------------------- console


def _reconfigure_utf8() -> bool:
    ok = True
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - an old/redirected stream has no reconfigure
            ok = False
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    return bool(ok and encoding == "utf8")


def _write_safe(text: str) -> None:
    """Write to the console even if its code page cannot encode the text."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding, "replace"))
    sys.stdout.flush()


def _enable_windows_ansi() -> bool:
    if os.name != "nt":
        return bool(getattr(sys.stdout, "isatty", lambda: False)())
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - a redirected console cannot do ANSI
        return False


def rich_allowed(utf8_ok: bool, ansi_ok: bool) -> bool:
    return bool(utf8_ok and ansi_ok and os.getenv("NO_COLOR") is None)


def rich_supported() -> bool:
    """True only when UTF-8 and ANSI both work and NO_COLOR is unset."""
    utf8_ok = _reconfigure_utf8()
    ansi_ok = _enable_windows_ansi()
    return rich_allowed(utf8_ok, ansi_ok)


def clear_screen(rich: bool) -> None:
    if rich:
        print("\x1b[2J\x1b[H", end="")
    else:
        os.system("cls" if os.name == "nt" else "clear")


# -------------------------------------------------------------------------------- logo


def _rgb(r: int, g: int, b: int) -> str:
    return f"\x1b[38;2;{r};{g};{b}m"


def _bg(r: int, g: int, b: int) -> str:
    return f"\x1b[48;2;{r};{g};{b}m"


def gradient_color(t: float) -> tuple[int, int, int]:
    """Hot pink -> purple -> electric blue, clamped to the three stops."""
    t = min(1.0, max(0.0, float(t)))
    if t <= 0.5:
        low, high = GRADIENT[0], GRADIENT[1]
        local = t / 0.5
    else:
        low, high = GRADIENT[1], GRADIENT[2]
        local = (t - 0.5) / 0.5
    return tuple(round(low[i] + (high[i] - low[i]) * local) for i in range(3))


def _logo_grid() -> list[list[bool]]:
    rows: list[list[bool]] = []
    for line_index, word in enumerate(LOGO_LINES):
        if line_index:
            rows.extend([[] for _ in range(ROW_GAP)])
        for row_index in range(5):
            line: list[bool] = []
            for ch in word:
                if line:
                    line.extend([False] * LETTER_GAP)
                line.extend(pixel == "#" for pixel in _GLYPHS[ch][row_index])
            rows.append(line)
    width = max((len(row) for row in rows), default=0)
    return [row + [False] * (width - len(row)) for row in rows]


def _logo_lines(rich: bool, highlight: int | None = None) -> list[str]:
    """Logo rows. Rich mode adds a diagonal gradient and a one-pixel shadow."""
    grid = _logo_grid()
    if not rich:
        return [
            ""
            if not any(row)
            else "".join("#" * PIXEL if filled else " " * PIXEL for filled in row)
            for row in grid
        ]

    height = len(grid)
    width = len(grid[0]) if grid else 0
    # Span the gradient over the pixels that actually exist, so the last
    # filled pixel lands exactly on electric blue.
    filled = [
        (row_index, column)
        for row_index, row in enumerate(grid)
        for column, value in enumerate(row)
        if value
    ]
    max_d = max((row + column for row, column in filled), default=1) or 1
    lines: list[str] = []
    for row_index in range(height + 1):  # extra row for the drop shadow
        painted: list[str] = []
        for column in range(width + 1):  # extra column for the drop shadow
            actual = (
                row_index < height
                and column < width
                and grid[row_index][column]
            )
            shadow = (
                row_index > 0
                and column > 0
                and grid[row_index - 1][column - 1]
            )
            if actual:
                if highlight is not None and abs((row_index + column) - highlight) <= 1:
                    color = (255, 255, 255)
                else:
                    color = gradient_color((row_index + column) / max_d)
                painted.append(f"{_rgb(*color)}{'█' * PIXEL}{RESET}")
            elif shadow:
                painted.append(f"{_rgb(*SHADOW_RGB)}{'█' * PIXEL}{RESET}")
            else:
                painted.append(" " * PIXEL)
        lines.append("".join(painted))
    return lines


def render_logo(rich: bool) -> str:
    """The block logo; rich mode is gradient-colored with a dark-purple shadow."""
    return "\n".join(_logo_lines(rich))


def set_title() -> None:
    """Set the console window title to the studio name."""
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleTitleW("RRK Shorts Studio")
            return
        except Exception:  # noqa: BLE001 - a redirect has no console title
            pass
    try:
        if getattr(sys.stdout, "isatty", lambda: False)():
            print("\x1b]0;RRK Shorts Studio\x07", end="")
    except Exception:  # noqa: BLE001
        pass


def prompt_text(rich: bool) -> str:
    if rich:
        return f"{_rgb(255, 60, 172)}➜{RESET} Type a number and press Enter: "
    return "> Type a number and press Enter: "


def should_animate(rich: bool) -> bool:
    return bool(
        rich
        and not _ANIMATED
        and os.getenv("NO_COLOR") is None
        and os.getenv("SHORTS_NO_ANIM") is None
        and getattr(sys.stdout, "isatty", lambda: False)()
    )


def animate_logo(rich: bool) -> None:
    """Reveal the logo row by row, then sweep a bright highlight twice."""
    lines = _logo_lines(rich)
    total = len(lines)
    for line in lines:
        print(line)
        time.sleep(0.04)

    grid = _logo_grid()
    height = len(grid)
    width = len(grid[0]) if grid else 0
    max_d = max(1, (height - 1) + (width - 1))
    frames = 12
    pause = 1.2 / (2 * (frames + 1))
    for _ in range(2):
        for frame in range(frames + 1):
            highlight = round(max_d * frame / frames)
            print(f"\x1b[{total}A", end="")
            for line in _logo_lines(rich, highlight):
                print(line)
            time.sleep(pause)

    # Settle back to the normal gradient and leave the cursor below the logo.
    print(f"\x1b[{total}A", end="")
    for line in lines:
        print(line)


def render_subtitle(rich: bool) -> str:
    if not rich:
        return SUB_TITLE
    span = max(1, len(SUB_TITLE) - 1)
    return "".join(
        " " if ch == " " else f"{_rgb(*gradient_color(i / span))}{ch}{RESET}"
        for i, ch in enumerate(SUB_TITLE)
    )


def render_rule(rich: bool, width: int = PANEL_WIDTH) -> str:
    if not rich:
        return "-" * width
    span = max(1, width - 1)
    return "".join(
        f"{_rgb(*gradient_color(i / span))}─{RESET}" for i in range(width)
    )


def render_panel(rich: bool) -> str:
    inner = PANEL_WIDTH - 2
    if rich:
        top = "╭─ MENU " + "─" * (PANEL_WIDTH - len("╭─ MENU ") - 1) + "╮"
        bottom = "╰" + "─" * (PANEL_WIDTH - 2) + "╯"
        left, right = "│", "│"
    else:
        top = "+- MENU " + "-" * (PANEL_WIDTH - len("+- MENU ") - 1) + "+"
        bottom = "+" + "-" * (PANEL_WIDTH - 2) + "+"
        left, right = "|", "|"

    lines = [top]
    for index, (key, label, hint) in enumerate(MENU_ITEMS):
        prefix = f" [{key}] "
        max_hint = inner - len(prefix) - len(label) - 3
        hint = hint[: max(0, max_hint)]
        plain = f"{prefix}{label} - {hint}"
        padding = " " * max(0, inner - len(plain))
        if rich:
            color = gradient_color(index / max(1, len(MENU_ITEMS) - 1))
            badge = f"{_bg(*color)}\x1b[97m {key} {RESET}"
            row = (
                f"{left} {badge} \x1b[1;97m{label}{RESET}"
                f"\x1b[38;2;150;150;165m - {hint}{RESET}{padding}{right}"
            )
        else:
            row = f"{left}{plain}{padding}{right}"
        lines.append(row)
    lines.append(bottom)
    return "\n".join(lines)


def render_body(rich: bool, status: str | None = None) -> str:
    return "\n".join(
        [
            "",
            render_subtitle(rich),
            render_rule(rich),
            status if status is not None else render_status(rich),
            "",
            render_panel(rich),
        ]
    )


# ----------------------------------------------------------------------------- state


def _cfg():
    from pipeline.config import load_config

    return load_config()


def channel_names() -> list[str]:
    from pipeline import sources

    return sorted(source.name for source in sources.load(_cfg()).values())


def out_clips() -> list[Path]:
    folder = _cfg().dir("paths.out", "out")
    return sorted(
        (p for p in folder.glob("*.mp4") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def upload_templates() -> list[dict]:
    from pipeline import templates

    return templates.load(_cfg())


def status_data() -> dict:
    try:
        cfg = _cfg()
        from pipeline import sources

        folder = cfg.dir("paths.out", "out")
        return {
            "channels": len(sources.load(cfg)),
            "clips": sum(1 for p in folder.glob("*.mp4") if p.is_file()),
        }
    except Exception:  # noqa: BLE001 - a broken config must not break the menu
        return {}


def render_status(rich: bool, data: dict | None = None) -> str:
    data = status_data() if data is None else data
    if not data:
        return "status unavailable" if rich else "channels: ? | clips: ?"
    channels = data.get("channels", 0)
    clips = data.get("clips", 0)
    if not rich:
        return f"channels: {channels} | clips ready: {clips}"
    chips = [
        f"{_bg(35, 165, 85)}\x1b[97m channels {channels} {RESET}",
        f"{_bg(225, 185, 40)}\x1b[30m clips ready {clips} {RESET}",
    ]
    return " ".join(chips)


def status_line() -> str:
    return render_status(False)


# ---------------------------------------------------------------------------- output


def _plain(text: str, limit: int = 24) -> str:
    """Strip log prefixes and ANSI from command output, then cap the lines."""
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw).strip()
        line = re.sub(r"^\[\s*[\d.]+s\]\s*!?\s*", "", line)
        if line:
            lines.append(line)
    return "\n".join(lines[:limit]) or "the command failed with no message"


def show(text: str) -> None:
    text = str(text or "").rstrip()
    if text:
        _write_safe(text + "\n")


def message_text(kind: str, rich: bool, text: str) -> str:
    if rich:
        if kind == "OK":
            return f"\x1b[38;2;70;210;120m✔{RESET} {text}"
        if kind == "X":
            return f"\x1b[38;2;235;70;80m✖{RESET} {text}"
        return f"\x1b[38;2;235;200;60m!{RESET} {text}"
    tag = {"OK": "[OK]", "X": "[X]", "!": "[!]"}.get(kind, "[!]")
    return f"{tag} {text}"


def ok(text: str) -> None:
    _write_safe(message_text("OK", _RICH, text) + "\n")


def err(text: str) -> None:
    _write_safe(message_text("X", _RICH, text) + "\n")


def warn_msg(text: str) -> None:
    _write_safe(message_text("!", _RICH, text) + "\n")


def show_failure(proc) -> None:
    err(_plain((proc.stderr or "") + "\n" + (proc.stdout or "")))


def last_json(text: str):
    """The JSON object/array printed at the end of a run.py command."""
    lines = str(text or "").splitlines()
    for opener in ("{", "["):
        for index in range(len(lines) - 1, -1, -1):
            if lines[index].strip() == opener:
                try:
                    return json.loads("\n".join(lines[index:]))
                except ValueError:
                    continue
    return None


# --------------------------------------------------------------------------- run.py


def venv_python() -> str:
    for candidate in (
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def run_command(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [venv_python(), str(ROOT / "run.py"), *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env(),
    )


def _child_env() -> dict[str, str]:
    """Force UTF-8 in the child, even when its stdout is a cp1252 pipe."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def run_live(args: list[str]) -> subprocess.CompletedProcess:
    """Run a long command and print its output as it arrives.

    Fetching, transcription and rendering can take minutes; capturing the whole
    output made the menu look frozen.
    """
    command = [venv_python(), str(ROOT / "run.py"), *args]
    proc = subprocess.Popen(
        command,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=_child_env(),
    )
    chunks: list[str] = []
    if proc.stdout is not None:
        for line in proc.stdout:
            _write_safe(line)
            chunks.append(line)
    code = proc.wait()
    return subprocess.CompletedProcess(command, code, "".join(chunks), "")


def _ask(prompt: str) -> str:
    return input(prompt).strip()


def _gameplay() -> bool:
    """'Is this a gameplay video?' - default yes."""
    answer = input("Is this a gameplay video? (Y/N, default Y): ").strip().lower()
    return answer not in ("n", "no")


def _clip_style() -> str:
    """Visual template for this clip run. Reel is the reference full-screen look."""
    print("  [1] Reel - full-screen game, big captions, top hook")
    print("  [2] Card - facecam card on top, game below")
    answer = input("Template (default 1): ").strip()
    return "card" if answer == "2" else "reel"


def look_template_names() -> list[str]:
    from pipeline import templates

    return templates.list_names()


def _look_template() -> str:
    """A saved look template name, or '' for the config default."""
    names = look_template_names()
    if names:
        print("Saved look templates: " + ", ".join(names))
    answer = input("Which template? (Enter = default): ").strip()
    return answer


# --------------------------------------------------------------------------- actions


def action_link() -> None:
    link = _ask("Link: ")
    if not link:
        err("No link given.")
        return
    start = _ask("Start time (optional, HH:MM:SS): ")
    end = _ask("End time (optional, HH:MM:SS): ")
    if bool(start) != bool(end):
        warn_msg("Give both start and end, or neither.")
        return
    gameplay = _gameplay()
    style = _clip_style()
    template = _look_template()

    args = ["fetch", "--url", link]
    if start:
        args += ["--start", start, "--end", end]
    fetched = run_live(args)
    if fetched.returncode != 0:
        show_failure(fetched)
        return

    info = last_json(fetched.stdout)
    saved = str(info.get("file") or "") if isinstance(info, dict) else ""
    if not saved:
        err("fetch finished but did not report the saved file.")
        return
    ok(f"Saved download: {saved}")

    # Clip the exact path fetch reported, using the channel it read from the video.
    channel = str(info.get("channel") or "") if isinstance(info, dict) else ""
    clip_args = ["clip", "--file", saved]
    if channel:
        clip_args += ["--channel", channel]
    if not gameplay:
        clip_args.append("--no-game-check")
    clip_args += ["--style", style]
    if template:
        clip_args += ["--template", template]
    print("Clipping... transcription and rendering can take a few minutes.")
    clipped = run_live(clip_args)
    if clipped.returncode != 0:
        show_failure(clipped)
        return
    results = last_json(clipped.stdout)
    names = [
        Path(str(item.get("file") or "")).name
        for item in results or []
        if isinstance(item, dict) and item.get("file")
    ]
    if names:
        ok("Saved clips:")
        for name in names:
            print("  " + name)
    else:
        warn_msg("Clip finished; the clips are saved in out/.")


def action_file() -> None:
    raw = input("File path (paste or drag it here): ")
    path = raw.strip().strip('"').strip("'").strip()
    if not path:
        err("No file given.")
        return
    if not Path(path).exists():
        err(f"No such file: {path}")
        return

    channels = channel_names()
    print("Known channels (optional): " + (", ".join(channels) if channels else "(none)"))
    channel = _ask("Channel (optional, Enter to skip): ")
    gameplay = _gameplay()
    style = _clip_style()
    template = _look_template()

    clip_args = ["clip", "--file", path]
    if channel:
        clip_args += ["--channel", channel]
    if not gameplay:
        clip_args.append("--no-game-check")
    clip_args += ["--style", style]
    if template:
        clip_args += ["--template", template]
    print("Clipping... transcription and rendering can take a few minutes.")
    clipped = run_live(clip_args)
    if clipped.returncode != 0:
        show_failure(clipped)
        return
    results = last_json(clipped.stdout)
    names = [
        Path(str(item.get("file") or "")).name
        for item in results or []
        if isinstance(item, dict) and item.get("file")
    ]
    if names:
        ok("Saved clips:")
        for name in names:
            print("  " + name)
    else:
        warn_msg("Clip finished; the clips are saved in out/.")


def action_clips() -> None:
    clips = out_clips()
    if not clips:
        warn_msg("No clips in out/ yet.")
        return
    ok(f"Clips in out/: {len(clips)}")
    for index, clip in enumerate(clips, start=1):
        title = ""
        sidecar = clip.with_suffix(".json")
        if sidecar.exists():
            try:
                title = str(json.loads(sidecar.read_text(encoding="utf-8-sig")).get("title") or "")
            except (OSError, ValueError):
                title = ""
        print(f"  [{index}] {clip.name}" + (f" - {title}" if title else ""))


def action_upload() -> None:
    try:
        templates = upload_templates()
        clips = out_clips()
    except Exception as exc:  # noqa: BLE001 - a broken config must not break the menu
        err(_plain(f"Could not read templates or clips: {exc}"))
        return
    if not clips:
        warn_msg("No clips in out/ to upload.")
        return

    ok("Upload templates:")
    for index, template in enumerate(templates, start=1):
        detail = " | ".join(
            str(template.get(key)) for key in ("platform", "privacy") if template.get(key)
        )
        print(f"  [{index}] {template.get('name')}" + (f" - {detail}" if detail else ""))
    choice = _ask(f"Template number [1-{len(templates)}]: ")
    try:
        template = templates[int(choice) - 1]
    except (ValueError, IndexError):
        err("Pick a template number from the list.")
        return

    print()
    ok("Clips in out/:")
    for index, clip in enumerate(clips, start=1):
        print(f"  [{index}] {clip.name}")
    which = _ask(f"Clip number [1-{len(clips)}]: ")
    try:
        clip = clips[int(which) - 1]
    except (ValueError, IndexError):
        err("Pick a clip number from the list.")
        return

    print(f"\nUploading {clip.name} with '{template.get('name')}' ...")
    proc = run_live(
        ["upload", "--file", str(clip), "--template", str(template.get("name") or "")]
    )
    show(proc.stdout)
    show(proc.stderr)
    if proc.returncode != 0:
        show_failure(proc)
        return
    ok("Upload finished.")


def action_checks() -> None:
    print("=== doctor ===")
    doctor = run_command(["doctor"])
    show(doctor.stdout)
    show(doctor.stderr)
    if doctor.returncode == 0:
        ok("doctor: OK")
    else:
        err("doctor: FAIL")

    print("\n=== selftest ===")
    selftest = run_command(["selftest"])
    show(selftest.stdout)
    show(selftest.stderr)
    if selftest.returncode == 0:
        ok("selftest: PASS")
    else:
        err("selftest: FAIL")


def open_folder(folder: Path) -> None:
    ok(f"Clips folder: {folder}")
    if os.name == "nt":
        os.startfile(str(folder))
    elif sys.platform == "darwin":
        subprocess.run(["open", str(folder)], check=False)
    else:
        subprocess.run(["xdg-open", str(folder)], check=False)


def preview_file(path: Path) -> None:
    """Open a clip in the system's default player."""
    ok(f"Opening {Path(path).name} ...")
    if os.name == "nt":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def action_preview_trim() -> None:
    clips = out_clips()
    if not clips:
        warn_msg("No clips in out/ yet.")
        return

    ok("Clips in out/:")
    for index, clip in enumerate(clips, start=1):
        meta = {}
        sidecar = clip.with_suffix(".json")
        if sidecar.exists():
            try:
                meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                meta = {}
        duration = meta.get("duration")
        detail = f" [{duration:.1f}s]" if isinstance(duration, (int, float)) else ""
        title = str(meta.get("title") or "")
        print(f"  [{index}] {clip.name}{detail}" + (f" - {title}" if title else ""))

    choice = _ask(f"Clip number [1-{len(clips)}]: ")
    try:
        clip = clips[int(choice) - 1]
    except (ValueError, IndexError):
        err("Pick a clip number from the list.")
        return

    print(f"\n{clip}")
    action = _ask("p = preview | t = trim | Enter = back: ").strip().lower()
    if action == "p":
        preview_file(clip)
        return
    if action != "t":
        return

    start = _ask("Start (HH:MM:SS, default 0): ")
    end = _ask("End (HH:MM:SS, default end): ")
    args = ["trim", "--file", str(clip), "--start", start or "0"]
    if end:
        args += ["--end", end]
    proc = run_live(args)
    if proc.returncode != 0:
        show_failure(proc)
        return
    info = last_json(proc.stdout)
    saved = str(info.get("file") or "") if isinstance(info, dict) else ""
    if not saved:
        ok("Trim finished; the new file is in out/.")
        return
    ok(f"Trimmed clip: {saved}")
    if _ask("Preview the trimmed clip? (Y/N, default N): ").strip().lower() in ("y", "yes"):
        preview_file(Path(saved))


def action_open_folder() -> None:
    open_folder(_cfg().dir("paths.out", "out"))


def action_monetize() -> None:
    from pipeline.monetize import CATEGORIES, all_platforms, by_category, open_platform

    platforms = all_platforms()
    print()
    if _RICH:
        _write_safe(
            f"{_rgb(255, 200, 50)}$${RESET} "
            f"\x1b[1;97mEarn Money With Your Clips{RESET}\n"
        )
    else:
        print("$$ Earn Money With Your Clips")
    print(f"  {len(platforms)} platforms that pay for short-form content:\n")

    grouped: dict[str, list] = {}
    for cat in CATEGORIES:
        grouped[cat] = by_category(cat)

    index = 0
    lookup: list = []
    for cat, items in grouped.items():
        if _RICH:
            _write_safe(f"  {_rgb(*gradient_color(index / max(1, len(platforms))))}--- {cat} ---{RESET}\n")
        else:
            print(f"  --- {cat} ---")
        for p in items:
            index += 1
            lookup.append(p)
            if _RICH:
                _write_safe(
                    f"    {_rgb(43, 134, 255)}[{index}]{RESET} "
                    f"\x1b[1;97m{p.name}{RESET}\n"
                    f"        {p.summary}\n"
                    f"        \x1b[38;2;150;150;165m{p.how_to_earn}{RESET}\n"
                )
            else:
                print(f"    [{index}] {p.name}")
                print(f"        {p.summary}")
                print(f"        {p.how_to_earn}")
        print()

    choice = _ask(f"Open a platform in your browser? [1-{len(lookup)}, Enter = back]: ")
    if not choice:
        return
    try:
        number = int(choice)
        if not 1 <= number <= len(lookup):
            raise ValueError
        picked = lookup[number - 1]
    except (ValueError, IndexError):
        err("Pick a number from the list.")
        return
    ok(f"Opening {picked.name} ({picked.url}) ...")
    open_platform(picked)


def action_livehunt() -> None:
    url = _ask("Live stream link: ")
    if not url:
        err("No link given.")
        return
    auto = input("Auto-clip when done? (Y/N, default Y): ").strip().lower()
    limit = _ask("Stop after how many moments? (Enter = no limit): ")
    args = ["livehunt", "--url", url]
    if auto not in ("n", "no"):
        args.append("--auto-clip")
    if limit.isdigit() and int(limit) > 0:
        args += ["--stop-after", limit, "--top", limit]
    browser = str(_cfg()("fetch.cookies_from_browser", "") or "").strip()
    if browser:
        args += ["--cookies-from-browser", browser]
    print("Watching the chat; press Ctrl+C to stop and keep what was found.")
    proc = run_live(args)
    if proc.returncode != 0:
        show_failure(proc)


# ------------------------------------------------------------------------------ menu


def render_menu(rich: bool, status: str | None = None) -> str:
    return render_logo(rich) + "\n" + render_body(rich, status)


_HANDLERS = {
    "1": action_link,
    "2": action_file,
    "3": action_clips,
    "4": action_upload,
    "5": action_checks,
    "6": action_open_folder,
    "7": action_preview_trim,
    "8": action_livehunt,
    "9": action_monetize,
}


def main() -> int:
    global _ANIMATED, _RICH

    set_title()
    rich = rich_supported()
    _RICH = rich
    while True:
        clear_screen(rich)
        if should_animate(rich):
            animate_logo(rich)
            print(render_body(rich))
            _ANIMATED = True
        else:
            print(render_menu(rich))
        try:
            choice = input(prompt_text(rich)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if choice == "0":
            ok("Bye.")
            return 0
        handler = _HANDLERS.get(choice)
        if handler is None:
            err("Pick one of the numbers above.")
        else:
            try:
                handler()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            except Exception as exc:  # noqa: BLE001 - never show a traceback
                err(_plain(f"Something went wrong: {exc}", limit=3))

        try:
            input("\nPress Enter to return to the menu.")
        except (EOFError, KeyboardInterrupt):
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
