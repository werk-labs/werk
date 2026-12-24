import importlib.util
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from fractions import Fraction
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
PLUGIN = os.path.join(ROOT, "plugins", "werk")
sys.path.insert(0, os.path.join(PLUGIN, "lib"))

from werk import guard, kitfile, runs  # noqa: E402 (the path above finds them)

_made = []


def run_ws(args, cwd, stdin="", env=None):
    """Run ws; env, when given, is merged over os.environ."""
    return subprocess.run(
        [sys.executable, "-I", "-B", os.path.join(PLUGIN, "bin", "ws")] + list(args),
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=None if env is None else dict(os.environ, **env),
    )


_AGENT_VARS = ("WERK_HARNESS", "PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT", "CODEX_PLUGIN_ROOT",
               "GROK_PLUGIN_ROOT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX",
               "CODEX_THREAD_ID", "CODEX_CI", "ANTIGRAVITY_AGENT",
               "GROK_BUILD", "CURSOR_AGENT", "AI_AGENT")


def _run_ws_simulated_tty(args, cwd, env=None):
    """Run ws in a subprocess with sys.stdin.isatty() returning True and no agent env vars."""
    clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
    if env:
        clean.update(env)
    lib_dir = os.path.join(PLUGIN, "lib")
    ws_bin = os.path.join(PLUGIN, "bin", "ws")
    wrapper = (
        "import io, sys\n"
        "sys.path.insert(0, %r)\n"
        "class _TTY(io.StringIO):\n"
        "    def isatty(self):\n"
        "        return True\n"
        "sys.stdin = _TTY('')\n"
        "from werk.cli import main\n"
        "sys.exit(main([%r] + sys.argv[1:]))\n"
        % (lib_dir, ws_bin)
    )
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", wrapper] + list(args),
        cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean,
    )


def run_ws_as_owner(args, cwd, env=None):
    """Run ws with a real tty on stdin and no agent env vars, as the owner at a terminal."""
    clean = {k: v for k, v in os.environ.items() if k not in _AGENT_VARS}
    if env:
        clean.update(env)
    cmd = [sys.executable, "-I", "-B", os.path.join(PLUGIN, "bin", "ws")] + list(args)
    if os.name == "nt":
        return _run_ws_simulated_tty(args, cwd, env=env)
    import pty
    master, slave = pty.openpty()
    try:
        return subprocess.run(
            cmd, cwd=cwd, stdin=slave, capture_output=True,
            text=True, encoding="utf-8", errors="replace", env=clean,
        )
    finally:
        os.close(slave)
        os.close(master)


def safe_rmtree(path):
    """Remove path recursively, clearing read-only attributes on Windows and avoiding Python 3.12+ warnings."""
    if not os.path.lexists(path):
        return

    def _clear(func, target, _exc):
        try:
            os.chmod(target, 0o700)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear)
    else:
        shutil.rmtree(path, onerror=_clear)


def make_dir_link(target, link_path):
    """Link a directory: symlink on POSIX; symlink or NTFS junction (no admin needed) on Windows."""
    if os.name != "nt":
        os.symlink(target, link_path)
        return
    try:
        os.symlink(target, link_path, target_is_directory=True)
    except OSError:
        subprocess.run(["cmd", "/c", "mklink", "/J", link_path, target], check=True, capture_output=True)


def make_tmp():
    path = tempfile.mkdtemp(prefix="werk test ")
    _made.append(path)
    return path


LAYOUTS = ("root", "nested")

_SECTIONS = ("## Inputs", "## Process", "## Outputs", "## Check")


def _git(args, cwd):
    subprocess.run(["git"] + list(args), cwd=cwd, check=True, capture_output=True)


def make_workspace(layout, stages=("01_spec", "02_plan"), run_folders=True, protected=()):
    """Build a workspace by hand. Returns (workspace, session_root, a sub-folder)."""
    base = os.path.realpath(make_tmp())
    if layout == "root":
        root = os.path.join(base, "ws one")
        ws = root
        sub = os.path.join(root, "some notes")
    elif layout == "nested":
        root = os.path.join(base, "repo two")
        os.makedirs(root)
        _git(["init", "-q"], root)
        _git(["config", "user.name", "Werk Test"], root)
        _git(["config", "user.email", "test@example.com"], root)
        ws = os.path.join(root, "werk")
        sub = os.path.join(root, "src", "deep")
    else:
        raise ValueError("unknown layout: %s" % layout)
    os.makedirs(os.path.join(ws, "_meta"))
    config = {
        "werk_schema": 1,
        "kit": "blank",
        "created_with": "0.1.0",
        "run_folders": run_folders,
        "protected": list(protected),
    }
    with open(os.path.join(ws, "_meta", "workspace.json"), "w") as handle:
        json.dump(config, handle, indent=2)
        handle.write("\n")
    for name in stages:
        folder = os.path.join(ws, "stages", name)
        os.makedirs(folder)
        with open(os.path.join(folder, "CONTEXT.md"), "w") as handle:
            handle.write("# Stage %s\n\n" % name + "\n\n".join(_SECTIONS) + "\n")
    os.makedirs(sub, exist_ok=True)
    return ws, root, sub


class TmpCase(unittest.TestCase):
    def tearDown(self):
        while _made:
            safe_rmtree(_made[-1])
            _made.pop()


SOFTWARE_KIT = {
    "name": "software",
    "run_word": "change",
    "questions": ["Which repository?"],
    "stages": [{"title": t, "job": "Do the %s work." % t.lower()}
               for t in ("Spec", "Plan", "Build", "Verify", "Ship")],
    "protected": [],
    "rendered": [],
    "review_artifact": "the pull request",
    "review_stage": "05_ship",
    "hard_rules": ["Never push to the default branch."],
    "tools": [{"name": "git", "probe": "command -v git", "required": True,
               "reason": "the kit works in a git repository",
               "install": {"macos": "brew install git"}}],
    "guard": [{"program": "git", "subcommand": "push", "value_options": ["-o"],
               "words": ["--force"], "prefixes": ["+"], "letters": "f",
               "what": "A force push", "why": "it rewrites shared history",
               "next": "git push"}],
}
SOFTWARE_STAGES = ("01_spec", "02_plan", "03_build", "04_verify", "05_ship")


def make_kits(tool_scripts=None, **overrides):
    """A temporary kits folder holding a copy of the blank kit and a fixture software kit
    (kit.json with overrides applied, a value of None removes the key, five contracts,
    shared/checks.md, and tools/<name> for each name: text of tool_scripts). Returns the kits folder."""
    kits = os.path.join(os.path.realpath(make_tmp()), "kits dir")
    shutil.copytree(os.path.join(PLUGIN, "kits", "blank"), os.path.join(kits, "blank"))
    software = os.path.join(kits, "software")
    os.makedirs(os.path.join(software, "contracts"))
    os.makedirs(os.path.join(software, "shared"))
    data = dict(SOFTWARE_KIT, **overrides)
    with open(os.path.join(software, "kit.json"), "w", encoding="utf-8") as handle:
        json.dump({key: value for key, value in data.items() if value is not None}, handle, indent=2)
    for stage in SOFTWARE_STAGES:
        with open(os.path.join(software, "contracts", stage + ".md"), "w", encoding="utf-8") as handle:
            handle.write("# {{title}}: %s\n" % stage)
    with open(os.path.join(software, "shared", "checks.md"), "w", encoding="utf-8") as handle:
        handle.write("# Checks\n\n{{checks}}\n")
    for name, text in (tool_scripts or {}).items():
        os.makedirs(os.path.join(software, "tools"), exist_ok=True)
        with open(os.path.join(software, "tools", name), "w", encoding="utf-8") as handle:
            handle.write(text)
    return kits


def load_tool(path):
    """Import a kit script as a module, writing no __pycache__ beside it."""
    name = "kit_tool_" + os.path.splitext(os.path.basename(path))[0].replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


def png_bytes(width, height):
    """A grey PNG of width by height pixels."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = (b"\x00" + b"\x80" * width) * height
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


_FAKE_BROWSER = '''import json
import os
import shutil
import sys
from urllib.parse import urlsplit
from urllib.request import url2pathname

sys.dont_write_bytecode = True
sys.path.insert(0, %r)
from helpers import png_bytes

args = sys.argv[1:]
if os.environ.get("FAKE_BROWSER_LOG"):
    with open(os.environ["FAKE_BROWSER_LOG"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(args) + "\\n")
if os.environ.get("FAKE_BROWSER_KEEP"):
    for arg in args:
        if arg.startswith("file://"):
            os.makedirs(os.environ["FAKE_BROWSER_KEEP"], exist_ok=True)
            shutil.copyfile(url2pathname(urlsplit(arg).path), os.path.join(os.environ["FAKE_BROWSER_KEEP"], "page.html"))
if os.environ.get("FAKE_BROWSER_EXIT"):
    sys.exit(int(os.environ["FAKE_BROWSER_EXIT"]))
size = [arg.split("=", 1)[1] for arg in args if arg.startswith("--window-size=")][0]
out = [arg.split("=", 1)[1] for arg in args if arg.startswith("--screenshot=")][0]
width, height = (int(n) for n in os.environ.get("FAKE_BROWSER_SIZE", size).split(","))
if not os.environ.get("FAKE_BROWSER_NOFILE"):
    with open(out, "wb") as handle:
        handle.write(png_bytes(width, height))
'''


def fake_browser(folder, name="chromium"):
    """An executable named name in folder that acts as a headless browser: it reads --window-size=W,H
    and --screenshot=FILE and writes png_bytes(W, H) there. FAKE_BROWSER_SIZE=W,H writes that size,
    FAKE_BROWSER_NOFILE=1 writes nothing, FAKE_BROWSER_EXIT=N exits N, FAKE_BROWSER_LOG gets each
    argument list as a JSON line, FAKE_BROWSER_KEEP=FOLDER copies the file behind a file:// URL it is
    given to FOLDER/page.html. Returns its path."""
    os.makedirs(folder, exist_ok=True)
    script = os.path.join(folder, name + ".py")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(_FAKE_BROWSER % os.path.dirname(os.path.realpath(__file__)))
    if os.name == "nt":
        path = os.path.join(folder, name + ".cmd")
        with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write('@echo off\n"%s" -I "%s" %%*\n' % (sys.executable, script))
        return path
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\nexec %s -I %s \"$@\"\n" % (shlex.quote(sys.executable), shlex.quote(script)))
    os.chmod(path, 0o755)
    return path



FAKE_TAG = b"WERK-FAKE "
_MAGIC = {
    "mp4": (b"\x00\x00\x00\x18ftypisom", "MP4"),
    "wav": (b"RIFF\x24\x00\x00\x00WAVEfmt ", "WAV"),
    "jpg": (b"\xff\xd8\xff\xe0\x00\x10JFIF", "JPEG"),
    "png": (b"\x89PNG\r\n\x1a\n", "PNG"),
    "tif": (b"II*\x00", "TIFF"),
    "heic": (b"\x00\x00\x00\x18ftypheic", "HEIC"),
    "cr3": (b"\x00\x00\x00\x18ftypcrx ", "CR3"),
    "nef": (b"MM\x00*", "NEF"),
}
_VIDEO = {"width": 1920, "height": 1080, "fps": "25/1", "avg_fps": None, "frames": 25, "audio": None,
          "broken": False}
_PICTURE = {"width": 600, "height": 400, "tags": {}, "preview": None, "min_bytes": 0}
_STILLS = ("jpg", "png", "tif")

_START = ["-nostdin", "-hide_banner", "-v", "error"]
# Every ffmpeg and ffprobe argument list the kit scripts may run, in order; {name} is one argument.
# ebur128 and loudnorm pass 1 print their result at info level, so they take -nostats, not -v error.
MEDIA_FORMS = {
    "probe": ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", "{src}"],
    "cut": ["ffmpeg"] + _START + ["-n", "-ss", "{start}", "-i", "{src}", "-map", "0:v:0", "-vf", "{filters}", "-frames:v",
                                  "{frames}", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "{out}"],
    "concat": ["ffmpeg"] + _START + ["-n", "-f", "concat", "-safe", "0", "-i", "{list}", "-c", "copy", "{out}"],
    "sound": ["ffmpeg"] + _START + ["-n", "-i", "{video}", "-i", "{sound}", "-map", "0:v:0", "-map", "1:a:0",
                                    "-af", "{filters}", "-frames:v", "{frames}", "-c:v", "copy",
                                    "-ar", "48000", "-c:a", "aac", "{out}"],
    "frame": ["ffmpeg"] + _START + ["-n", "-ss", "{at}", "-i", "{src}", "-frames:v", "1", "-vf", "{filters}",
                                    "{out}"],
    "still": ["ffmpeg"] + _START + ["-n", "-noautorotate", "-i", "{src}", "-vf", "{filters}", "-q:v",
                                    "{quality}", "{out}"],
    "strip": ["ffmpeg"] + _START + ["-n", "-i", "{a}", "-i", "{b}", "-i", "{c}", "-filter_complex",
                                    "hstack=inputs=3", "-frames:v", "1", "{out}"],
    "decode": ["ffmpeg"] + _START + ["-xerror", "-i", "{src}", "-f", "null", "-"],
    "ebur128": ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", "{src}", "-af", "ebur128=peak=true",
                "-f", "null", "-"],
    "loudnorm": ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", "{sound}", "-map", "0:a:0", "-af",
                 "{filters}", "-f", "null", "-"],
}
_NUM = r"-?[0-9]+(?:\.[0-9]+)?"
_RATE = r"[0-9]+(?:/[0-9]+)?"
_TARGET = r"loudnorm=I=(%s):TP=(%s):LRA=(%s)" % (_NUM, _NUM, _NUM)
# What the {filters} argument of each form may hold.
MEDIA_FILTERS = {
    "cut": r"setpts=(%s(?:/%s)?)\*PTS(?:,minterpolate=fps=(%s))?,fps=(%s)"
           r"(?:,scale=([0-9]+):([0-9]+):force_original_aspect_ratio=decrease,pad=([0-9]+):([0-9]+)"
           r":\(ow-iw\)/2:\(oh-ih\)/2,setsar=1)?" % (_NUM, _NUM, _RATE, _RATE),
    "sound": r"apad,atrim=0:(%s),%s:measured_I=(%s):measured_TP=(%s):measured_LRA=(%s):measured_thresh=(%s)"
             r":offset=(%s):linear=true" % (_NUM, _TARGET, _NUM, _NUM, _NUM, _NUM, _NUM),
    "loudnorm": r"apad,atrim=0:(%s),%s:print_format=json" % (_NUM, _TARGET),
    "frame": r"scale=([0-9]+):-2",
    "still": r"((?:(?:transpose=[0-3]|hflip|vflip),)*)(?:crop=([0-9]+):([0-9]+):([0-9]+):([0-9]+):exact=1,)?"
             r"scale=w=([0-9]+):h=([0-9]+):force_original_aspect_ratio=decrease",
}


def media_argv(form, **values):
    """The argument list of MEDIA_FORMS[form] with each {name} replaced by values[name]."""
    return [values[arg[1:-1]] if arg.startswith("{") else arg for arg in MEDIA_FORMS[form]]


def fake_media(kind, **info):
    """The bytes of a fake media file: the real first bytes of kind, a line break, FAKE_TAG and sorted
    JSON of info. Video (mp4) keys: width, height, fps ("50/1"), avg_fps, frames, audio (None or
    {"loudness": L, "peak": P}), broken, container_start (seconds: the stream has no duration and the
    format starts there, as MKV), nb_frames (what ffprobe reports, when it is not frames), video_tracks and audio_tracks (the number of
    streams of each kind ffprobe lists, 1 by default; the sound form keeps one); wav: seconds, audio. Pictures: width, height, tags (EXIF names),
    preview (None or {"width": W, "height": H}), min_bytes (an output picture is padded to it)."""
    return _MAGIC[kind][0] + b"\n" + FAKE_TAG + json.dumps(info, sort_keys=True).encode()


def _read_media(path):
    """(kind or None, info or None, FileType) of a file; raises OSError when it cannot be read."""
    with open(path, "rb") as handle:
        data = handle.read()
    kind = next((name for name, (magic, _) in _MAGIC.items() if data.startswith(magic)), None)
    file_type = _MAGIC[kind][1] if kind else "TXT"
    head, tag, rest = data.partition(b"\n" + FAKE_TAG)
    if not kind or not tag or head != _MAGIC[kind][0]:
        return None, None, file_type
    info = json.JSONDecoder().raw_decode(rest.decode())[0]
    defaults = _VIDEO if kind in ("mp4", "wav") else _PICTURE
    info = dict(defaults, **info)
    if kind in ("mp4", "wav") and info["avg_fps"] is None:
        info["avg_fps"] = info["fps"]
    return kind, info, file_type


def _write_media(path, kind, info, pad_to=0, mode="wb"):
    data = fake_media(kind, **info)
    with open(path, mode) as handle:
        handle.write(data + b" " * max(0, pad_to - len(data)))


# The values a typed placeholder may hold; any other placeholder takes any text.
_VALUES = {"start": r"[0-9]+(?:\.[0-9]+)?", "at": r"[0-9]+(?:\.[0-9]+)?", "frames": r"[1-9][0-9]*",
           "quality": r"[0-9]+"}


def _match_form(program, args):
    for name, form in MEDIA_FORMS.items():
        if form[0] != program or len(form) != len(args) + 1:
            continue
        values = {}
        for want, got in zip(form[1:], args):
            if want.startswith("{"):
                values[want[1:-1]] = got
            elif want != got:
                break
        else:
            if all(re.fullmatch(_VALUES.get(key, ".*"), value) for key, value in values.items()):
                return name, values
            return None, None
    return None, None


def _seconds(text):
    return "%.6f" % float(text)


def _fake_ffprobe(args):
    name, values = _match_form("ffprobe", args)
    if name is None:
        sys.stderr.write("fake ffprobe: unknown arguments\n")
        return 2
    path = values["src"]
    try:
        kind, info, _ = _read_media(path)
    except OSError:
        kind = None
    if kind is None:
        sys.stderr.write("%s: Invalid data found when processing input\n" % path)
        sys.stdout.write("{\n\n}\n")
        return 1
    streams, duration = [], None
    if kind == "mp4":
        duration = _seconds(Fraction(info["frames"]) / Fraction(info["fps"]))
        streams.append({"index": 0, "codec_name": "h264", "codec_type": "video", "width": info["width"],
                        "height": info["height"], "r_frame_rate": info["fps"], "avg_frame_rate": info["avg_fps"],
                        "start_time": "0.000000", "duration": duration, "nb_frames": str(info.get("nb_frames", info["frames"]))})
        for _ in range(info.get("video_tracks", 1) - 1):  # more video streams after the first, as their own
            streams.append(dict(streams[0], index=len(streams)))
        if info.get("container_start") is not None:
            # As MKV and MTS: no duration on the stream; the format's duration counts from its start time.
            del streams[0]["duration"]
            start = Fraction(str(info["container_start"]))
            duration = _seconds(start + Fraction(info["frames"]) / Fraction(info["fps"]))
            streams[0]["start_time"] = _seconds(start)
    elif kind == "wav":
        duration = _seconds(info.get("seconds", 0))
    else:
        streams.append({"index": 0, "codec_name": {"jpg": "mjpeg"}.get(kind, kind), "codec_type": "video",
                        "width": info["width"], "height": info["height"], "r_frame_rate": "25/1",
                        "avg_frame_rate": "0/0"})
    for _ in range(info.get("audio_tracks", 1) if info.get("audio") else 0):
        streams.append({"index": len(streams), "codec_name": "pcm_s16le" if kind == "wav" else "aac",
                        "codec_type": "audio", "sample_rate": "48000", "channels": 2, "r_frame_rate": "0/0",
                        "avg_frame_rate": "0/0", "start_time": "0.000000", "duration": duration})
    form = {"filename": path, "nb_streams": len(streams), "format_name": kind,
            "start_time": _seconds(info.get("container_start") or 0)}
    if duration is not None:
        form["duration"] = duration
    print(json.dumps({"streams": streams, "format": form}, indent=4))
    return 0


def _open_input(path):
    """(kind, info) of an ffmpeg input, or prints ffmpeg's refusal and returns (exit code, None)."""
    try:
        kind, info, _ = _read_media(path)
        why, code = "Invalid data found when processing input", 183
    except OSError:
        kind, why, code = None, "No such file or directory", 254
    if kind is None or kind in ("heic", "cr3", "nef"):
        sys.stderr.write("[in#0 @ 0x0] Error opening input: %s\nError opening input file %s.\n"
                         "Error opening input files: %s\n" % (why, path, why))
        return code, None
    return kind, info


def _loudnorm_json(info, target_i, target_tp):
    audio = info["audio"]
    fields = [("input_i", audio["loudness"]), ("input_tp", audio["peak"]), ("input_lra", 0.0),
              ("input_thresh", audio["loudness"] - 10), ("output_i", float(target_i)),
              ("output_tp", float(target_tp)), ("output_lra", 0.0), ("output_thresh", float(target_i) - 10)]
    lines = ['\t"%s" : "%.2f",' % pair for pair in fields]
    lines += ['\t"normalization_type" : "linear",', '\t"target_offset" : "0.00"']
    return "[Parsed_loudnorm_0 @ 0x0] \n{\n" + "\n".join(lines) + "\n}\n"


def _ebur128_summary(audio):
    return ("[Parsed_ebur128_0 @ 0x0] Summary:\n\n  Integrated loudness:\n    I:         %5.1f LUFS\n"
            "    Threshold: %5.1f LUFS\n\n  Loudness range:\n    LRA:         0.0 LU\n"
            "    Threshold:   0.0 LUFS\n    LRA low:     0.0 LUFS\n    LRA high:    0.0 LUFS\n\n"
            "  True peak:\n    Peak:      %5.1f dBFS\n" % (audio["loudness"], audio["loudness"] - 10, audio["peak"]))


def _turned_size(width, height, turns):
    for turn in turns:
        if turn.startswith("transpose"):
            width, height = height, width
    return width, height


def _fit(width, height, box_w, box_h):
    """scale=w:h:force_original_aspect_ratio=decrease, rounded as ffmpeg rounds."""
    if Fraction(box_w, width) <= Fraction(box_h, height):
        return box_w, int(Fraction(height * box_w, width) + Fraction(1, 2))
    return int(Fraction(width * box_h, height) + Fraction(1, 2)), box_h


def _fake_strip(values):
    """hstack of three pictures, as measured on ffmpeg 9.1: a text input exits 69 and writes nothing; inputs
    of different heights exit 234."""
    pictures = []
    for key in ("a", "b", "c"):
        try:
            kind, info, _ = _read_media(values[key])
        except OSError:
            kind, info = _open_input(values[key])
            return kind
        if kind not in _STILLS or info.get("broken"):
            sys.stderr.write("[mjpeg @ 0x0] No JPEG data found in image\n[fc#0 @ 0x0] Cannot determine format of "
                             "input %d:0 after EOF\n[out#0/image2 @ 0x0] Nothing was written into output file, "
                             "because at least one of its streams received no packets.\n" % len(pictures))
            return 69
        pictures.append(info)
    for n, info in enumerate(pictures[1:], 1):
        if info["height"] != pictures[0]["height"]:
            sys.stderr.write("[Parsed_hstack_0 @ 0x0] Input %d height %d does not match input 0 height %d.\n"
                             % (n, info["height"], pictures[0]["height"]))
            return 234
    try:
        _write_media(values["out"], "jpg", {"width": sum(info["width"] for info in pictures),
                                            "height": pictures[0]["height"]}, mode="xb")
    except FileExistsError:
        out = values["out"]
        sys.stderr.write("File '%s' already exists. Exiting.\nError opening output file %s.\n"
                         "Error opening output files: File exists\n" % (out, out))
        return 239
    return 0


def _fake_ffmpeg(args):
    name, values = _match_form("ffmpeg", args)
    if name == "strip":
        return _fake_strip(values)
    match = None
    if name in MEDIA_FILTERS:
        match = re.fullmatch(MEDIA_FILTERS[name], values["filters"])
    if name is None or (name in MEDIA_FILTERS and match is None):
        sys.stderr.write("fake ffmpeg: unknown arguments\n")
        return 2
    sources = [values[key] for key in ("src", "video", "sound") if key in values]
    if name == "concat":
        folder = os.path.dirname(values["list"])
        with open(values["list"], encoding="utf-8") as handle:
            sources = [os.path.join(folder, line[5:].strip()[1:-1].replace("'\\''", "'"))
                       for line in handle if line.startswith("file ")]
    inputs = []
    for path in sources:
        kind, info = _open_input(path)
        if info is None:
            return kind
        inputs.append((kind, info))
    kind, info = inputs[0]
    if name == "decode":
        if info.get("broken"):
            sys.stderr.write("[h264 @ 0x0] Invalid NAL unit size.\n[h264 @ 0x0] Error splitting the input into "
                             "NAL units.\n[vist#0:0/h264 @ 0x0] Decoding error: Invalid data found when "
                             "processing input\n")
            return 183
        return 0
    if name == "ebur128":
        if info.get("audio"):
            sys.stderr.write(_ebur128_summary(info["audio"]))
        return 0
    if name == "loudnorm":
        if not info.get("audio"):
            sys.stderr.write("fake ffmpeg: no audio stream in %s\n" % values["sound"])
            return 1
        sys.stderr.write(_loudnorm_json(info, match.group(2), match.group(3)))
        return 0
    out = values["out"]
    if name == "cut":
        fps = match.group(3) if "/" in match.group(3) else match.group(3) + "/1"
        width, height = (int(match.group(6)), int(match.group(7))) if match.group(6) else (
            info["width"], info["height"])
        # As the real ffmpeg: the cut stops where the source ends, whatever -frames:v asks.
        left = max(Fraction(0), Fraction(info["frames"]) / Fraction(info["fps"]) - Fraction(values["start"]))
        made = int(left * Fraction(match.group(1)) * Fraction(fps))
        result = ("mp4", {"width": width, "height": height, "fps": fps, "frames": min(int(values["frames"]), made)}, 0)
    elif name == "concat":
        result = ("mp4", dict(info, avg_fps=None, frames=sum(each["frames"] for _, each in inputs)), 0)
    elif name == "sound":
        if not inputs[1][1].get("audio"):
            sys.stderr.write("fake ffmpeg: no audio stream in %s\n" % values["sound"])
            return 1
        frames = min(int(values["frames"]), info["frames"])
        audio = {"loudness": float(match.group(2)), "peak": float(match.group(3))}
        result = ("mp4", dict(info, frames=frames, audio=audio), 0)
    elif name == "frame":
        if Fraction(values["at"]) > Fraction(info["frames"] - 1) / Fraction(info["fps"]):
            # As measured on ffmpeg 9.1: a seek past the time of the last frame writes nothing.
            sys.stderr.write("[out#0/image2 @ 0x0] Nothing was written into output file, because at least one "
                             "of its streams received no packets.\n")
            return 234
        width = int(match.group(1))
        height = int(Fraction(info["height"] * width, info["width"] * 2) + Fraction(1, 2)) * 2
        # A frame of a broken clip is a broken picture: the strip form cannot read it.
        result = ("jpg", dict({"width": width, "height": height}, **({"broken": True} if info.get("broken") else {})), 0)
    else:
        out_kind = {".jpg": "jpg", ".jpeg": "jpg", ".png": "png", ".tif": "tif", ".tiff": "tif"}.get(
            os.path.splitext(out)[1].lower())
        if kind not in _STILLS or out_kind is None:
            sys.stderr.write("fake ffmpeg: unknown arguments\n")
            return 2
        width, height = _turned_size(info["width"], info["height"], match.group(1).split(",")[:-1])
        if match.group(2):
            crop_w, crop_h, x, y = (int(match.group(n)) for n in range(2, 6))
            if not crop_w or not crop_h or x + crop_w > width or y + crop_h > height:
                sys.stderr.write("[Parsed_crop_0 @ 0x0] Invalid too big or non positive size for width '%d' "
                                 "or height '%d'\n" % (crop_w, crop_h))
                return 234
            width, height = crop_w, crop_h
        width, height = _fit(width, height, int(match.group(6)), int(match.group(7)))
        result = (out_kind, {"width": width, "height": height}, info["min_bytes"])
    if os.environ.get("FAKE_FFMPEG_SLEEP"):
        time.sleep(float(os.environ["FAKE_FFMPEG_SLEEP"]))
    try:
        _write_media(out, *result, mode="xb")
    except FileExistsError:
        sys.stderr.write("File '%s' already exists. Exiting.\nError opening output file %s.\n"
                         "Error opening output files: File exists\n" % (out, out))
        return 239
    return 0


def _exif_rewrite(path, change):
    kind, info, _ = _read_media(path)
    if kind is None:
        sys.stderr.write("Error: Not a valid file - %s\n" % path)
        return 1
    info["tags"] = change(dict(info.get("tags") or {}))
    # As the real tool: an edit never shrinks a file below its size before the edit (the padding a
    # still keeps for min_bytes stays); it may grow by what it adds, such as a copied ICC profile.
    _write_media(path, kind, info, pad_to=os.path.getsize(path))
    return 0


def _fake_exiftool(args):
    if args[:2] == ["-json", "-n"] and len(args) > 3:
        tags = [arg[1:] for arg in args[2:] if arg.startswith("-")]
        files = args[2 + len(tags):]
        if not files or any(arg.startswith("-") for arg in files) or not all(tags):
            return _exif_unknown()
        if os.environ.get("FAKE_EXIFTOOL_BARE"):
            print(json.dumps([{"SourceFile": path} for path in files], indent=2))
            return 1
        if os.environ.get("FAKE_EXIFTOOL_FAIL"):
            sys.stderr.write("fake exiftool: the batch failed\n")
            return 1
        found, code = [], 0
        for path in files:
            if os.environ.get("FAKE_EXIFTOOL_ERROR") and os.environ["FAKE_EXIFTOOL_ERROR"] in path:
                # As the real tool on a file it cannot read: an entry with an Error field, exit 1.
                found.append({"SourceFile": path, "Error": "File format error"})
                code = 1
                continue
            try:
                kind, info, file_type = _read_media(path)
            except OSError:
                sys.stderr.write("Error: File not found - %s\n" % path)
                code = 1
                continue
            entry = {"SourceFile": path}
            known = dict((info or {}).get("tags") or {})
            if kind and kind not in ("mp4", "wav"):
                known.update(ImageWidth=info["width"], ImageHeight=info["height"])
            known["FileType"] = file_type
            entry.update((tag, known[tag]) for tag in tags if tag in known)
            if "gps:all" in tags:
                # As the real tool: -gps:all gives every tag of the GPS group, named without the group.
                entry.update((tag, value) for tag, value in known.items() if tag.startswith("GPS"))
            found.append(entry)
        if found:
            print(json.dumps(found, indent=2))
        return int(os.environ.get("FAKE_EXIFTOOL_EXIT") or code)
    if args[:1] == ["-b"] and len(args) == 3 and args[1] in ("-PreviewImage", "-JpgFromRaw", "-ThumbnailImage"):
        kind, info, _ = _read_media(args[2])
        preview = (info or {}).get("preview")
        if preview:
            sys.stdout.buffer.write(fake_media("jpg", width=preview["width"], height=preview["height"]))
        return 0
    rest = args[2:] if args[:2] == ["-q", "-overwrite_original"] else None
    if rest is not None and len(rest) == 2 and rest[0] == "-gps:all=":
        return _exif_rewrite(rest[-1], lambda tags: {k: v for k, v in tags.items() if not k.startswith("GPS")})
    if rest and rest[0] == "-tagsFromFile" and len(rest) >= 4:
        copied = rest[2:-1]
        if copied not in (["-Artist", "-Copyright"], ["-Artist", "-Copyright", "-gps:all"], ["-ICC_Profile"]):
            return _exif_unknown()
        source = (_read_media(rest[1])[1] or {}).get("tags") or {}

        def copy(tags):
            for key, value in source.items():
                if "-" + key in copied or (key.startswith("GPS") and "-gps:all" in copied):
                    tags[key] = value
            return tags

        return _exif_rewrite(rest[-1], copy)
    return _exif_unknown()


def _exif_unknown():
    sys.stderr.write("fake exiftool: unknown arguments\n")
    return 2


def fake_media_main(program, args):
    """The body of the fake ffmpeg, ffprobe and exiftool; returns the exit code."""
    if os.environ.get("FAKE_MEDIA_LOG"):
        with open(os.environ["FAKE_MEDIA_LOG"], "a", encoding="utf-8") as handle:
            handle.write(json.dumps([program] + list(args)) + "\n")
    return {"ffmpeg": _fake_ffmpeg, "ffprobe": _fake_ffprobe, "exiftool": _fake_exiftool}[program](list(args))


_FAKE_MEDIA = '''import sys

sys.dont_write_bytecode = True
sys.path.insert(0, %r)
from helpers import fake_media_main

sys.exit(fake_media_main(sys.argv[1], sys.argv[2:]))
'''


def fake_media_tools(folder):
    """ffmpeg, ffprobe and exiftool in folder, sh wrappers over one Python file, that act as the real
    programs were measured on the files fake_media makes and refuse any argument list outside MEDIA_FORMS
    (exit 2). FAKE_MEDIA_LOG gets each call as a JSON line [program, args...]; FAKE_FFMPEG_SLEEP=S sleeps
    S seconds before ffmpeg writes. exiftool -json -n: FAKE_EXIFTOOL_FAIL=1 fails the whole call with no output;
    FAKE_EXIFTOOL_ERROR=TEXT gives each file whose path holds TEXT an entry with an Error field;
    FAKE_EXIFTOOL_EXIT=N prints the entries as usual and exits N; FAKE_EXIFTOOL_BARE=1 prints entries that hold
    only SourceFile and exits 1.
    Returns folder, to put first on PATH."""
    os.makedirs(folder, exist_ok=True)
    script = os.path.join(folder, "fake_media.py")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(_FAKE_MEDIA % os.path.dirname(os.path.realpath(__file__)))
    for program in ("ffmpeg", "ffprobe", "exiftool"):
        if os.name == "nt":
            path = os.path.join(folder, program + ".cmd")
            with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
                handle.write('@echo off\n"%s" -I "%s" %s %%*\n' % (sys.executable, script, program))
        else:
            path = os.path.join(folder, program)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("#!/bin/sh\nexec %s -I %s %s \"$@\"\n" % (
                    shlex.quote(sys.executable), shlex.quote(script), program))
            os.chmod(path, 0o755)
    return folder


def sample_media(sample, ws):
    """Make what the media.json of a kit sample lists: each file of "files" (fake_media of its kind and info, or
    "text") in a new folder outside ws, linked as ws/<"link">, and each file of "planted" inside ws. Returns the
    folder the link points to."""
    with open(os.path.join(sample, "media.json"), encoding="utf-8") as handle:
        listing = json.load(handle)
    outside = os.path.join(os.path.realpath(make_tmp()), "the media")
    for base, files in ((outside, listing["files"]), (ws, listing.get("planted", {}))):
        for relative, info in files.items():
            info = dict(info)
            kind = info.pop("kind")
            path = os.path.join(base, *relative.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(info["text"].encode("utf-8") if kind == "text" else fake_media(kind, **info))
    os.makedirs(outside, exist_ok=True)
    make_dir_link(outside, os.path.join(ws, listing["link"]))
    return outside


def copy_kit_sample(sample, ws):
    """The text files of a kit sample copied into ws, media.json left out."""
    shutil.copytree(sample, ws, dirs_exist_ok=True, ignore=lambda folder, names: (
        ["media.json"] if os.path.samefile(folder, sample) else []))


OLD_COMMIT = "65d6b79"  # plugin 0.3.0: blank, software and design workspaces it built must stay Healthy


def tree(folder):
    """{relative path: bytes} of every file below folder (links not followed)."""
    found = {}
    for here, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(here, name)
            if os.path.islink(path):
                found[os.path.relpath(path, folder)] = os.readlink(path).encode()
                continue
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder)] = handle.read()
    return found


def session_root(base, layout):
    """The session root of a layout below base and the workspace in it: a plain folder, or a git repository on
    main with one commit and werk/ inside."""
    if layout == "root":
        root = os.path.join(base, "ws one")
        os.makedirs(root)
        return root, root
    root = os.path.join(base, "repo two")
    os.makedirs(root)
    for args in (["init", "-q"], ["config", "user.name", "Werk Test"], ["config", "user.email", "test@example.com"],
                 ["switch", "-q", "-c", "main"], ["-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
                                                   "-m", "start"]):
        _git(args, root)
    return root, os.path.join(root, "werk")


def doctor_bin():
    """A folder holding only what ws doctor needs besides the kit's programs: python3, sh, dirname and git."""
    folder = os.path.join(make_tmp(), "bin one")
    os.makedirs(folder)
    if os.name == "nt":
        for name, target in (("python", sys.executable), ("python3", sys.executable), ("git", shutil.which("git"))):
            if target:
                with open(os.path.join(folder, name + ".cmd"), "w", encoding="utf-8", newline="\r\n") as handle:
                    handle.write('@echo off\n"%s" %%*\n' % target)
        return folder
    os.symlink(sys.executable, os.path.join(folder, "python3"))
    for program in ("sh", "dirname", "git"):
        os.symlink(shutil.which(program), os.path.join(folder, program))
    return folder



PREFERENCES_STEP = ("Read `../../_shared/preferences.md` and apply every line that fits this run without asking the "
                    "person again; say in one line which ones you applied.")


class MediaKitTests:
    """The sample and build tests every media kit shares, mixed into a TmpCase. A subclass sets KIT (the kit
    folder), WORD (its run word), REVIEW (its review stage), LOCKED (the file in the review stage's run folder a
    pass locks), GOOD (the steps of the good sample: ("check", stage), ("tool", script, args...) or ("review",)),
    BAD ({stage: line 1 of its check.md}) and MISSING (the required programs whose absence doctor is tested on).
    Its run is "sample"."""
    KIT = WORD = REVIEW = LOCKED = None
    MISSING = ()
    GOOD, BAD = (), {}

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def kit(self):
        return kitfile.load(os.path.basename(self.KIT))

    def built(self, layout):
        base = os.path.realpath(make_tmp())
        root, ws = session_root(base, layout)
        self.ok(run_ws(["new", os.path.join(self.KIT, "plan.json"), "--dir", root], cwd=base))
        return ws

    def with_sample(self, layout, name):
        """(workspace, PATH with the fake media tools first) of a fresh build holding the sample and its media."""
        ws = self.built(layout)
        sample = os.path.join(self.KIT, "samples", name)
        copy_kit_sample(sample, ws)
        sample_media(sample, ws)
        return ws, fake_media_tools(os.path.join(make_tmp(), "fake bin")) + os.pathsep + os.environ["PATH"]

    def check(self, ws, path, stage, *more):
        return run_ws(["check", stage, "sample"] + list(more), cwd=ws, env={"PATH": path})

    def tool(self, ws, path, script, *args):
        self.ok(subprocess.run([sys.executable, "-I", os.path.join(ws, "_tools", script)] + list(args), cwd=ws,
                               capture_output=True, text=True, env=dict(os.environ, PATH=path)))

    def check_lines(self, ws, stage):
        with open(os.path.join(ws, "stages", stage, "output", "sample", "check.md"), encoding="utf-8") as handle:
            return handle.read().splitlines()

    def run_steps(self, ws, path, steps, asks=True):
        """steps as GOOD holds them. At ("review",) the review check exits 2 and writes nothing, NOW.md asks for
        the review (when asks: a reopened run lists its reopened stages there instead), and the person's words
        pass it."""
        for step in steps:
            if step[0] == "tool":
                self.tool(ws, path, *step[1:])
            elif step[0] == "check":
                self.ok(self.check(ws, path, step[1]))
                self.assertEqual(self.check_lines(ws, step[1])[0], "pass")
            else:
                before = tree(ws)
                self.assertEqual(self.check(ws, path, self.REVIEW).returncode, 2)
                self.assertEqual(tree(ws), before)
                self.ok(run_ws(["brief"], cwd=ws))
                if asks:
                    with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                        self.assertIn("review %s/sample: open %s" % (self.REVIEW, self.kit()["review_artifact"]),
                                      handle.read())
                self.ok(self.owner_check(ws, path, self.REVIEW, "--pass", "these shots"))

    def owner_check(self, ws, path, stage, *more):
        return run_ws_as_owner(["check", stage, "sample"] + list(more), cwd=ws, env={"PATH": path})

    def good_run(self, layout):
        ws, path = self.with_sample(layout, "good")
        self.run_steps(ws, path, self.GOOD)
        return ws, path

    def test_kit_builds_from_canned_plan(self):
        kit = self.kit()
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                self.assertEqual(runs.stages(ws), kitfile.stage_folders(kit["stages"]))
                with open(os.path.join(ws, "AGENTS.md"), encoding="utf-8") as handle:
                    agents = handle.read()
                self.assertIn("| starting a new %s |" % self.WORD, agents)
                self.assertIn("4. %s\n5. %s\n" % tuple(kit["hard_rules"]), agents)
                self.assertNotEqual(run_ws(["make", "stage", "x"], cwd=ws).returncode, 0)
                self.assertFalse([name for name in os.listdir(os.path.join(ws, "stages")) if name.endswith("x")])

    def test_brief_applies_preferences_first(self):
        step = "1. " + PREFERENCES_STEP
        with open(os.path.join(self.KIT, "contracts", "01_brief.md"), encoding="utf-8") as handle:
            kit_text = handle.read()
        self.assertEqual(kit_text.split("## Process\n", 1)[1].splitlines()[0], step)
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                with open(os.path.join(self.built(layout), "stages", "01_brief", "CONTEXT.md"), encoding="utf-8") as handle:
                    text = handle.read()
                inputs = text.split("## Inputs\n", 1)[1].split("## ", 1)[0]
                self.assertIn("`../../_shared/preferences.md`", inputs)
                self.assertEqual(text.split("## Process\n", 1)[1].splitlines()[0], step)

    def test_render_same_bytes_twice(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                self.assertEqual(tree(self.built(layout)), tree(self.built(layout)))

    def test_doctor_and_links_pass_on_fresh_build(self):
        programs = doctor_bin()
        fakes = fake_media_tools(os.path.join(make_tmp(), "fake bin"))
        system = "macos" if sys.platform == "darwin" else ("windows" if sys.platform.startswith("win") else "linux")
        ext = ".cmd" if os.name == "nt" else ""
        missing = {}
        for tool in self.kit()["tools"]:
            if tool["name"] in self.MISSING:
                folder = fake_media_tools(os.path.join(make_tmp(), "fake bin without " + tool["name"]))
                os.remove(os.path.join(folder, tool["name"] + ext))
                missing[tool["name"]] = (folder, "[weakens it] %s is missing: %s. Fix: %s" % (
                    tool["name"], tool["reason"], tool["install"][system]))
        self.assertEqual(sorted(missing), sorted(self.MISSING))
        link = self.kit()["protected"][0]
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws = self.built(layout)
                outside = os.path.join(os.path.realpath(make_tmp()), "the media")
                os.makedirs(outside)
                make_dir_link(outside, os.path.join(ws, link))
                doctor = run_ws(["doctor"], cwd=ws, env={"PATH": fakes + os.pathsep + programs})
                self.ok(doctor)
                self.assertEqual(doctor.stdout.splitlines()[0], "Healthy.")
                self.ok(subprocess.run([sys.executable, "-I", os.path.join(ws, "_tools", "links.py"), ws],
                                       capture_output=True, text=True))
                for name in kitfile.tool_scripts(os.path.basename(self.KIT)):
                    with open(os.path.join(ws, "_tools", name), "rb") as copy, \
                            open(os.path.join(self.KIT, "tools", name), "rb") as original:
                        self.assertEqual(copy.read(), original.read(), name)
                for name, (folder, line) in missing.items():
                    without = run_ws(["doctor"], cwd=ws, env={"PATH": folder + os.pathsep + programs})
                    self.assertEqual(without.stdout.splitlines()[0], line, name)

    def test_good_sample_passes(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, _ = self.good_run(layout)
                self.assertTrue(runs.is_finished(ws, "sample"))

    def bad_sample_fails(self):
        """Each stage of BAD fails on the bad sample with its line; called by each kit's test_bad_sample_fails."""
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, path = self.with_sample(layout, "bad")
                for stage, line in self.BAD.items():
                    result = self.check(ws, path, stage)
                    self.assertEqual(result.returncode, 1, stage + result.stdout + result.stderr)
                    self.assertEqual(self.check_lines(ws, stage)[0], "fail: " + line)

    def test_passed_review_is_locked(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                ws, path = self.with_sample(layout, "good")
                review = self.GOOD.index(("review",))
                self.run_steps(ws, path, self.GOOD[:review + 1])
                target = os.path.join(ws, "stages", self.REVIEW, "output", "sample", self.LOCKED)
                reason = guard.decide({"tool_name": "Write", "cwd": ws,
                                       "tool_input": {"file_path": target, "content": "x"}})
                self.assertTrue(reason and reason.startswith("WERK-GUARD: "), reason)
                self.assertIn("passed", reason)

    def test_sample_sheets_equal_contact_output(self):
        contact = load_tool(os.path.join(self.KIT, "tools", "contact.py"))
        pairs = 0
        for sample in ("good", "bad"):
            root = os.path.join(self.KIT, "samples", sample)
            for here, _, names in os.walk(root):
                if "sheet.html" not in names:
                    continue
                with self.subTest(sample=sample, folder=here):
                    out = os.path.join(os.path.realpath(here), "sheet.html")
                    items = contact.read_list(os.path.join(here, "sheet.tsv"))
                    with open(out, encoding="utf-8") as handle:
                        self.assertEqual(handle.read(), contact.render(items, out, root, contact.TITLE))
                    pairs += 1
        self.assertGreaterEqual(pairs, 1, "no sheet.tsv and sheet.html pair in the samples of " + self.KIT)

    def test_samples_hold_no_media(self):
        for here, _, names in os.walk(os.path.join(self.KIT, "samples")):
            for name in names:
                with self.subTest(name=os.path.join(here, name)):
                    with open(os.path.join(here, name), "rb") as handle:
                        data = handle.read()
                    self.assertNotIn(b"\x00", data)
                    data.decode("utf-8")
                    self.assertLess(len(data), 8000)

    def test_older_workspaces_still_healthy(self):
        if subprocess.run(["git", "cat-file", "-e", OLD_COMMIT + "^{commit}"], cwd=ROOT,
                          capture_output=True).returncode != 0:
            if "CI" in os.environ:
                self.fail("git cannot read %s: CI needs fetch-depth 0" % OLD_COMMIT)
            self.skipTest("git cannot read %s" % OLD_COMMIT)
        old = os.path.join(os.path.realpath(make_tmp()), "plugin 0.3.0")
        os.makedirs(old)
        archive = subprocess.run(["git", "archive", OLD_COMMIT, "plugins/werk"], cwd=ROOT, capture_output=True,
                                 check=True).stdout
        subprocess.run(["tar", "-x", "-C", old], input=archive, check=True, capture_output=True)
        old_ws = os.path.join(old, "plugins", "werk", "bin", "ws")
        for kit in ("blank", "software", "design"):
            for layout in LAYOUTS:
                with self.subTest(kit=kit, layout=layout):
                    base = os.path.realpath(make_tmp())
                    root, ws = session_root(base, layout)
                    plan_file = os.path.join(old, "plugins", "werk", "kits", kit, "plan.json")
                    self.ok(subprocess.run([sys.executable, "-I", old_ws, "new", plan_file, "--dir", root],
                                           cwd=base, capture_output=True, text=True))
                    with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                        before = handle.read()
                    doctor = run_ws(["doctor"], cwd=ws)
                    self.ok(doctor)
                    non_version = [
                        line for line in doctor.stdout.splitlines()
                        if (line.startswith("[stops work]") or line.startswith("[weakens it]"))
                        and "The workspace was created with Werk 0.3.0" not in line
                    ]
                    self.assertEqual(non_version, [], doctor.stdout)
                    self.ok(run_ws(["brief"], cwd=ws))
                    with open(os.path.join(ws, "NOW.md"), encoding="utf-8") as handle:
                        self.assertEqual(handle.read(), before)
