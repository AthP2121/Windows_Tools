#!/usr/bin/env python3
"""Universal Media Converter — convert images, video & audio to almost any format."""

import importlib.util
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

# ── Optional extras ────────────────────────────────────────────────────────────
SV_TTK_AVAILABLE = False
TKDND_AVAILABLE  = False
HEIF_AVAILABLE   = False
FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None

try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    pass

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    TKDND_AVAILABLE = True
except ImportError:
    pass

try:
    from pillow_heif import register_heif_opener
    from PIL import Image
    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        Image = None  # type: ignore

# ── Format definitions ─────────────────────────────────────────────────────────
IMAGE_FORMATS = {
    ".jpeg", ".jpg", ".png", ".bmp", ".gif", ".tiff", ".tif",
    ".webp", ".heic", ".heif", ".ico", ".tga",
}
VIDEO_FORMATS = {".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".webm", ".gif"}
AUDIO_FORMATS = {
    ".mp3", ".wav", ".flac", ".aac", ".ogg", ".opus",
    ".m4a", ".wma", ".aiff", ".aif",
}

FORMAT_GROUPS = [
    ("── Images ──", ["JPEG", "PNG", "WebP", "BMP", "GIF", "TIFF", "HEIC", "ICO", "TGA"]),
    ("── Video  ──", ["MP4", "MKV", "MOV", "AVI", "WMV", "FLV", "WebM"]),
    ("── Audio  ──", ["MP3", "FLAC", "WAV", "AAC", "OGG", "OPUS", "M4A", "WMA", "AIFF"]),
]
FORMAT_SEPARATORS = {g[0] for g in FORMAT_GROUPS}

FORMAT_TO_MEDIA: dict = {
    "JPEG": "image", "PNG": "image", "BMP": "image", "GIF": "image",
    "TIFF": "image", "WebP": "image", "HEIC": "image", "ICO": "image", "TGA": "image",
    "MP4": "video",  "AVI": "video",  "MKV": "video",  "MOV": "video",
    "WMV": "video",  "FLV": "video",  "WebM": "video",
    "MP3": "audio",  "WAV": "audio",  "FLAC": "audio", "AAC": "audio",
    "OGG": "audio",  "OPUS": "audio", "M4A": "audio",  "WMA": "audio", "AIFF": "audio",
}

FORMAT_TO_EXT: dict = {
    "JPEG": ".jpg",  "PNG": ".png",   "BMP": ".bmp",   "GIF": ".gif",
    "TIFF": ".tiff", "WebP": ".webp", "HEIC": ".heic", "ICO": ".ico",  "TGA": ".tga",
    "MP4":  ".mp4",  "AVI": ".avi",   "MKV": ".mkv",   "MOV": ".mov",
    "WMV":  ".wmv",  "FLV": ".flv",   "WebM": ".webm",
    "MP3":  ".mp3",  "WAV": ".wav",   "FLAC": ".flac", "AAC": ".aac",
    "OGG":  ".ogg",  "OPUS": ".opus", "M4A": ".m4a",   "WMA": ".wma", "AIFF": ".aiff",
}

# (extra_flags, use_crf, use_preset)
VIDEO_CODEC_MAP: dict = {
    "MP4":  (["-c:v", "libx264",    "-c:a", "aac"],                        True,  True),
    "MKV":  (["-c:v", "libx264",    "-c:a", "aac"],                        True,  True),
    "MOV":  (["-c:v", "libx264",    "-c:a", "aac"],                        True,  True),
    "AVI":  (["-c:v", "libxvid",    "-q:v", "5", "-c:a", "libmp3lame"],    False, False),
    "WMV":  (["-c:v", "wmv2",       "-q:v", "5", "-c:a", "wmav2"],         False, False),
    "FLV":  (["-c:v", "flv",        "-c:a", "libmp3lame"],                 False, False),
    "WebM": (["-c:v", "libvpx-vp9", "-b:v", "0", "-c:a", "libopus"],       True,  False),
}

# (codec, supports_bitrate)
AUDIO_CODEC_MAP: dict = {
    "MP3":  ("libmp3lame", True),
    "AAC":  ("aac",        True),
    "WAV":  ("pcm_s16le",  False),
    "FLAC": ("flac",       False),
    "OGG":  ("libvorbis",  True),
    "OPUS": ("libopus",    True),
    "M4A":  ("aac",        True),
    "WMA":  ("wmav2",      True),
    "AIFF": ("pcm_s16be",  False),
}

CONFIG_DIR  = Path(os.path.expandvars("%APPDATA%")) / "universalMediaConverter"
CONFIG_FILE = CONFIG_DIR / "settings.json"


# ── Helpers ────────────────────────────────────────────────────────────────────
def _fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1_048_576:
        return f"{n/1024:.1f} KB"
    return f"{n/1_048_576:.2f} MB"


def _subprocess_kwargs() -> dict:
    kw = {"capture_output": True, "text": True}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kw


# ── Application ────────────────────────────────────────────────────────────────
_Base = TkinterDnD.Tk if TKDND_AVAILABLE else tk.Tk


class ConverterApp(_Base):

    def __init__(self):
        super().__init__()
        self.title("Universal Media Converter")
        self.geometry("800x680")
        self.minsize(680, 560)

        if SV_TTK_AVAILABLE:
            sv_ttk.set_theme("dark")

        # ── State ──
        self.source_items: list = []          # list[Path] — files or folders
        self.output_folder  = tk.StringVar()
        self.running        = False
        self._stop_event    = threading.Event()
        self.selected_format   = tk.StringVar(value="JPEG")
        self._last_valid_fmt   = "JPEG"
        self.quality_var       = tk.IntVar(value=90)
        self.crf_var           = tk.IntVar(value=23)
        self.video_preset_var  = tk.StringVar(value="medium")
        self.audio_bitrate_var = tk.StringVar(value="192k")
        self.preserve_var      = tk.BooleanVar(value=True)
        self.progress_var      = tk.DoubleVar(value=0.0)
        self._last_out_dir     = None         # Path | None

        self._build_ui()
        self._load_settings()
        self.after(60, self._check_dependencies)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── Settings ───────────────────────────────────────────────────────────────

    def _load_settings(self):
        if not CONFIG_FILE.exists():
            return
        try:
            with open(CONFIG_FILE) as f:
                s = json.load(f)
            if "geometry" in s:
                self.geometry(s["geometry"])
            if "output_folder" in s:
                self.output_folder.set(s["output_folder"])
            if s.get("format") in FORMAT_TO_MEDIA:
                self.selected_format.set(s["format"])
                self._last_valid_fmt = s["format"]
                self._update_options_panel()
        except Exception:
            pass

    def _save_settings(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w") as f:
                json.dump({
                    "geometry":      self.geometry(),
                    "output_folder": self.output_folder.get(),
                    "format":        self.selected_format.get(),
                }, f)
        except Exception:
            pass

    def _on_close(self):
        self._save_settings()
        self.destroy()

    # ── UI ─────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}

        # Header
        hdr = tk.Frame(self, height=56, bg="#181818")
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="Universal Media Converter",
                 font=("Segoe UI", 14, "bold"), bg="#181818", fg="#f0f0f0"
                 ).pack(side="left", padx=18, pady=(12, 0))
        tk.Label(hdr, text="images · video · audio",
                 font=("Segoe UI", 9), bg="#181818", fg="#777777"
                 ).pack(side="left", padx=(6, 0), pady=(17, 0))

        # Source
        src_lf = ttk.LabelFrame(self, text="Sources", padding=8)
        src_lf.pack(fill="x", **pad)

        list_row = tk.Frame(src_lf)
        list_row.pack(fill="x")
        sb = ttk.Scrollbar(list_row, orient="vertical")
        self.src_listbox = tk.Listbox(
            list_row, height=5, selectmode="extended",
            font=("Segoe UI", 9), activestyle="none",
            yscrollcommand=sb.set,
        )
        sb.config(command=self.src_listbox.yview)
        self.src_listbox.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        tk.Label(src_lf,
                 text="Drag folders or files here, or use the buttons below.",
                 font=("Segoe UI", 8), fg="#666666"
                 ).pack(anchor="w", pady=(3, 5))

        btns = tk.Frame(src_lf)
        btns.pack(fill="x")
        ttk.Button(btns, text="Add Folder", command=self._add_folder ).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Add Files",  command=self._add_files  ).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Remove Selected", command=self._remove_selected).pack(side="left")

        if TKDND_AVAILABLE:
            self.src_listbox.drop_target_register(DND_FILES)
            self.src_listbox.dnd_bind("<<Drop>>", self._on_drop)

        # Output format
        fmt_lf = ttk.LabelFrame(self, text="Output Format", padding=8)
        fmt_lf.pack(fill="x", **pad)

        fmt_row = tk.Frame(fmt_lf)
        fmt_row.pack(fill="x")
        tk.Label(fmt_row, text="Convert to:", font=("Segoe UI", 9)).pack(side="left")

        all_fmts = []
        for header, fmts in FORMAT_GROUPS:
            all_fmts.append(header)
            all_fmts.extend(fmts)

        self.fmt_combo = ttk.Combobox(
            fmt_row, textvariable=self.selected_format,
            values=all_fmts, state="readonly", width=22, font=("Segoe UI", 9),
        )
        self.fmt_combo.pack(side="left", padx=10)
        self.fmt_combo.bind("<<ComboboxSelected>>", self._on_format_change)

        tk.Label(fmt_lf,
                 text="Only files of the matching media type will be processed.",
                 font=("Segoe UI", 8), fg="#666666"
                 ).pack(anchor="w", pady=(4, 0))

        # Output folder
        out_lf = ttk.LabelFrame(self, text="Output Folder", padding=8)
        out_lf.pack(fill="x", **pad)

        out_row = tk.Frame(out_lf)
        out_row.pack(fill="x")
        ttk.Entry(out_row, textvariable=self.output_folder,
                  font=("Segoe UI", 9)
                  ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(out_row, text="Browse", command=self._browse_output).pack(side="left", padx=(0, 4))
        self.open_btn = ttk.Button(out_row, text="Open Folder",
                                   command=self._open_output_folder, state="disabled")
        self.open_btn.pack(side="left")

        tk.Label(out_lf,
                 text="Leave blank to create a '_converted' folder next to each source.",
                 font=("Segoe UI", 8), fg="#666666"
                 ).pack(anchor="w", pady=(4, 0))

        # Options
        self.opt_lf = ttk.LabelFrame(self, text="Options", padding=8)
        self.opt_lf.pack(fill="x", **pad)

        # Image sub-frame
        self.img_opts = tk.Frame(self.opt_lf)
        tk.Label(self.img_opts, text="Quality:", font=("Segoe UI", 9)).pack(side="left")
        self._qlabel = tk.Label(self.img_opts, text="90", width=3, font=("Segoe UI", 9))
        self.quality_var.trace_add("write", lambda *_: self._qlabel.config(
            text=str(int(self.quality_var.get()))))
        ttk.Scale(self.img_opts, from_=50, to=100, orient="horizontal",
                  length=160, variable=self.quality_var).pack(side="left", padx=6)
        self._qlabel.pack(side="left")

        # Video sub-frame
        self.vid_opts = tk.Frame(self.opt_lf)
        tk.Label(self.vid_opts, text="CRF:", font=("Segoe UI", 9)).pack(side="left")
        self._crflabel = tk.Label(self.vid_opts, text="23", width=3, font=("Segoe UI", 9))
        self.crf_var.trace_add("write", lambda *_: self._crflabel.config(
            text=str(int(self.crf_var.get()))))
        ttk.Scale(self.vid_opts, from_=0, to=51, orient="horizontal",
                  length=140, variable=self.crf_var).pack(side="left", padx=6)
        self._crflabel.pack(side="left")
        tk.Label(self.vid_opts, text="  Preset:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.vid_opts, textvariable=self.video_preset_var,
                     values=["ultrafast", "fast", "medium", "slow", "veryslow"],
                     state="readonly", width=10, font=("Segoe UI", 9)
                     ).pack(side="left", padx=4)

        # Audio sub-frame
        self.aud_opts = tk.Frame(self.opt_lf)
        tk.Label(self.aud_opts, text="Bitrate:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.aud_opts, textvariable=self.audio_bitrate_var,
                     values=["96k", "128k", "192k", "256k", "320k"],
                     state="readonly", width=8, font=("Segoe UI", 9)
                     ).pack(side="left", padx=6)

        # ffmpeg-missing inline warning
        self._ffmpeg_warn = tk.Label(
            self.opt_lf,
            text="⚠  ffmpeg not found — video/audio conversion unavailable.",
            font=("Segoe UI", 9), fg="#facc15",
        )

        ttk.Checkbutton(self.opt_lf, text="Preserve subfolder structure",
                        variable=self.preserve_var).pack(anchor="w", pady=(8, 0))

        # Action buttons (bottom-docked)
        btn_bar = tk.Frame(self)
        btn_bar.pack(side="bottom", fill="x", padx=10, pady=6)
        self.stop_btn = ttk.Button(btn_bar, text="Stop",
                                   command=self._stop_conversion, state="disabled")
        self.stop_btn.pack(side="right", padx=(4, 0))

        convert_style = "Accent.TButton" if SV_TTK_AVAILABLE else "TButton"
        self.convert_btn = ttk.Button(btn_bar, text="Convert",
                                      command=self._start_conversion, style=convert_style)
        self.convert_btn.pack(side="right")

        self._update_options_panel()

        # Progress
        prog_lf = ttk.LabelFrame(self, text="Progress", padding=8)
        prog_lf.pack(fill="both", expand=True, **pad)

        ttk.Progressbar(prog_lf, variable=self.progress_var,
                        maximum=100).pack(fill="x", pady=(0, 4))
        self.status_lbl = tk.Label(prog_lf, text="Ready.", anchor="w",
                                   font=("Segoe UI", 9))
        self.status_lbl.pack(fill="x")

        log_wrap = tk.Frame(prog_lf)
        log_wrap.pack(fill="both", expand=True, pady=(4, 0))
        log_sb = ttk.Scrollbar(log_wrap, orient="vertical")
        self.log = tk.Text(
            log_wrap, height=7, state="disabled",
            font=("Consolas", 9), bg="#141414", fg="#94a3b8",
            insertbackground="#94a3b8", relief="flat",
            wrap="none", yscrollcommand=log_sb.set,
        )
        log_sb.config(command=self.log.yview)
        self.log.pack(side="left", fill="both", expand=True)
        log_sb.pack(side="right", fill="y")

        self.log.tag_config("converted", foreground="#4ade80")
        self.log.tag_config("copied",    foreground="#60a5fa")
        self.log.tag_config("error",     foreground="#f87171")
        self.log.tag_config("warning",   foreground="#facc15")
        self.log.tag_config("info",      foreground="#94a3b8")

    # ── Dependency checks ──────────────────────────────────────────────────────

    def _check_dependencies(self):
        self._set_status("Checking dependencies…")
        q: queue.Queue = queue.Queue()

        def worker():
            q.put({
                "heif":  importlib.util.find_spec("pillow_heif") is not None,
                "ffmpeg": shutil.which("ffmpeg") is not None,
            })

        threading.Thread(target=worker, daemon=True).start()

        def poll():
            try:
                r = q.get_nowait()
                global HEIF_AVAILABLE, FFMPEG_AVAILABLE
                HEIF_AVAILABLE   = r["heif"]
                FFMPEG_AVAILABLE = r["ffmpeg"]
                self._handle_missing(not r["heif"], not r["ffmpeg"])
            except queue.Empty:
                self.after(100, poll)

        self.after(100, poll)

    def _handle_missing(self, heif_missing: bool, ffmpeg_missing: bool):
        if heif_missing:
            if messagebox.askokcancel(
                "Install pillow-heif?",
                "pillow-heif is not installed.\n\n"
                "Install it now to enable HEIC/HEIF input support?\n"
                "(requires pip)",
                parent=self,
            ):
                self._pip_install("pillow-heif",
                                  on_done=lambda ok: self._after_heif(ok, ffmpeg_missing))
                return
        self._maybe_ffmpeg(ffmpeg_missing)

    def _pip_install(self, package: str, on_done):
        self._set_status(f"Installing {package}…")
        q: queue.Queue = queue.Queue()

        def do():
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", package],
                **_subprocess_kwargs(),
            )
            q.put(r.returncode == 0)

        threading.Thread(target=do, daemon=True).start()

        def poll():
            try:
                q.get_nowait() and on_done(True) or on_done(False)
            except Exception:
                on_done(False)
            except queue.Empty:
                self.after(300, poll)
                return

        self.after(300, poll)

    def _after_heif(self, success: bool, ffmpeg_missing: bool):
        global HEIF_AVAILABLE
        if success:
            try:
                from pillow_heif import register_heif_opener as _reg
                _reg()
                HEIF_AVAILABLE = True
                self._write_log("pillow-heif installed — HEIC/HEIF input enabled.", "info")
            except ImportError:
                self._write_log("pillow-heif installed; restart the app to activate it.", "warning")
        else:
            self._write_log("pillow-heif installation failed.", "error")
        self._maybe_ffmpeg(ffmpeg_missing)

    def _maybe_ffmpeg(self, ffmpeg_missing: bool):
        if ffmpeg_missing:
            if messagebox.askokcancel(
                "Install ffmpeg?",
                "ffmpeg is not installed.\n\n"
                "Video and audio conversion requires ffmpeg.\n\n"
                "Install it now via winget?\n"
                "(requires Windows Package Manager)",
                parent=self,
            ):
                self._install_ffmpeg()
                return
        self._dep_done()

    def _install_ffmpeg(self):
        self._set_status("Installing ffmpeg via winget — this may take a minute…")
        q: queue.Queue = queue.Queue()

        def do():
            r = subprocess.run(
                ["winget", "install", "Gyan.FFmpeg",
                 "--accept-package-agreements", "--accept-source-agreements"],
                **_subprocess_kwargs(),
            )
            q.put(r.returncode == 0)

        threading.Thread(target=do, daemon=True).start()

        def poll():
            try:
                success = q.get_nowait()
                global FFMPEG_AVAILABLE
                if success and shutil.which("ffmpeg"):
                    FFMPEG_AVAILABLE = True
                    self._write_log("ffmpeg installed successfully.", "info")
                elif success:
                    self._write_log(
                        "ffmpeg installed — please restart the app to enable video/audio conversion.",
                        "warning",
                    )
                else:
                    self._write_log(
                        "ffmpeg installation failed. Run manually: winget install Gyan.FFmpeg",
                        "error",
                    )
                self._dep_done()
            except queue.Empty:
                self.after(500, poll)

        self.after(500, poll)

    def _dep_done(self):
        self._update_options_panel()
        self._set_status("Ready.")

    # ── Format helpers ─────────────────────────────────────────────────────────

    def _media_type(self, fmt: str) -> str:
        return FORMAT_TO_MEDIA.get(fmt, "unknown")

    def _src_exts(self, media: str) -> set:
        return {"image": IMAGE_FORMATS, "video": VIDEO_FORMATS,
                "audio": AUDIO_FORMATS}.get(media, set())

    # ── UI callbacks ───────────────────────────────────────────────────────────

    def _on_format_change(self, _event=None):
        val = self.selected_format.get()
        if val in FORMAT_SEPARATORS:
            self.selected_format.set(self._last_valid_fmt)
            return
        self._last_valid_fmt = val
        self._update_options_panel()

    def _update_options_panel(self):
        media = self._media_type(self.selected_format.get())
        for w in (self.img_opts, self.vid_opts, self.aud_opts, self._ffmpeg_warn):
            w.pack_forget()

        if media == "image":
            self.img_opts.pack(fill="x", pady=(0, 4))
            self.convert_btn.config(state="normal")
        elif media == "video":
            if FFMPEG_AVAILABLE:
                self.vid_opts.pack(fill="x", pady=(0, 4))
                self.convert_btn.config(state="normal")
            else:
                self._ffmpeg_warn.pack(anchor="w", pady=(0, 4))
                self.convert_btn.config(state="disabled")
        elif media == "audio":
            if FFMPEG_AVAILABLE:
                self.aud_opts.pack(fill="x", pady=(0, 4))
                self.convert_btn.config(state="normal")
            else:
                self._ffmpeg_warn.pack(anchor="w", pady=(0, 4))
                self.convert_btn.config(state="disabled")

    def _add_folder(self):
        folder = filedialog.askdirectory(parent=self)
        if folder:
            p = Path(folder)
            if str(p) not in [str(x) for x in self.source_items]:
                self.source_items.append(p)
                self.src_listbox.insert("end", str(p))

    def _add_files(self):
        img_ext = " ".join(f"*{e}" for e in sorted(IMAGE_FORMATS))
        vid_ext = " ".join(f"*{e}" for e in sorted(VIDEO_FORMATS))
        aud_ext = " ".join(f"*{e}" for e in sorted(AUDIO_FORMATS))
        all_ext = f"{img_ext} {vid_ext} {aud_ext}"
        files = filedialog.askopenfilenames(
            parent=self,
            title="Select media files",
            filetypes=[
                ("All media files", all_ext),
                ("Images",          img_ext),
                ("Video",           vid_ext),
                ("Audio",           aud_ext),
                ("All files",       "*.*"),
            ],
        )
        for f in files:
            p = Path(f)
            if str(p) not in [str(x) for x in self.source_items]:
                self.source_items.append(p)
                self.src_listbox.insert("end", str(p))

    def _remove_selected(self):
        for i in reversed(self.src_listbox.curselection()):
            self.src_listbox.delete(i)
            del self.source_items[i]

    def _browse_output(self):
        folder = filedialog.askdirectory(parent=self)
        if folder:
            self.output_folder.set(folder)

    def _open_output_folder(self):
        if self._last_out_dir and self._last_out_dir.exists():
            subprocess.Popen(["explorer", str(self._last_out_dir)])

    def _on_drop(self, event):
        for p_str in self.tk.splitlist(event.data):
            p = Path(p_str)
            if str(p) not in [str(x) for x in self.source_items]:
                self.source_items.append(p)
                self.src_listbox.insert("end", str(p))

    # ── Logging ────────────────────────────────────────────────────────────────

    def _write_log(self, msg: str, tag: str = "info"):
        def _do():
            self.log.config(state="normal")
            self.log.insert("end", msg + "\n", tag)
            self.log.see("end")
            self.log.config(state="disabled")
        self.after(0, _do)

    def _set_status(self, text: str):
        self.after(0, lambda: self.status_lbl.config(text=text))

    # ── Output path ────────────────────────────────────────────────────────────

    def _resolve_out(self, src_root: Path, src_file: Path, out_ext: str) -> Path:
        output_root = self.output_folder.get().strip() or None
        preserve    = self.preserve_var.get()

        if src_root.is_file():
            # Single file was added directly
            out_dir = Path(output_root) if output_root \
                      else src_root.parent / (src_root.parent.name + "_converted")
        elif output_root:
            out_base = Path(output_root)
            rel      = src_file.relative_to(src_root)
            out_dir  = out_base / src_root.name / rel.parent if preserve \
                       else out_base / src_root.name
        else:
            conv_root = src_root.parent / (src_root.name + "_converted")
            rel       = src_file.relative_to(src_root)
            out_dir   = conv_root / rel.parent if preserve else conv_root

        out_dir.mkdir(parents=True, exist_ok=True)
        candidate = out_dir / (src_file.stem + out_ext)
        return self._no_clobber(candidate)

    def _no_clobber(self, path: Path) -> Path:
        if not path.exists():
            return path
        n = 1
        while True:
            p = path.parent / f"{path.stem}_{n}{path.suffix}"
            if not p.exists():
                return p
            n += 1

    # ── Conversion control ─────────────────────────────────────────────────────

    def _start_conversion(self):
        fmt = self.selected_format.get()
        if fmt in FORMAT_SEPARATORS:
            messagebox.showerror("No format", "Please select an output format.", parent=self)
            return
        if fmt == "HEIC":
            messagebox.showerror(
                "Unsupported output",
                "HEIC output is not supported. Choose a different format.",
                parent=self,
            )
            return
        media = self._media_type(fmt)
        if media in ("video", "audio") and not FFMPEG_AVAILABLE:
            messagebox.showerror(
                "ffmpeg required",
                "ffmpeg is not installed. Video/audio conversion is unavailable.",
                parent=self,
            )
            return
        if not self.source_items:
            messagebox.showwarning("No sources", "Add at least one folder or file.", parent=self)
            return

        self.running = True
        self._stop_event.clear()
        self.convert_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.progress_var.set(0)

        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

        threading.Thread(target=self._run, daemon=True).start()

    def _stop_conversion(self):
        self._stop_event.set()
        self._set_status("Stopping…")

    # ── Worker ─────────────────────────────────────────────────────────────────

    def _run(self):
        fmt   = self.selected_format.get()
        media = self._media_type(fmt)
        ext   = FORMAT_TO_EXT.get(fmt, f".{fmt.lower()}")
        exts  = self._src_exts(media)

        # Collect files
        all_files = []   # list of (src_root: Path, src_file: Path)
        for item in self.source_items:
            if item.is_file():
                if item.suffix.lower() in exts:
                    all_files.append((item, item))
            elif item.is_dir():
                for f in item.rglob("*"):
                    if (f.is_file()
                            and not f.name.startswith("._")
                            and f.suffix.lower() in exts):
                        all_files.append((item, f))

        total = len(all_files)
        if total == 0:
            self._write_log(f"No {media} files found in selected sources.", "warning")
            self.after(0, self._finish)
            return

        self._write_log(f"Found {total} file(s) to process.", "info")
        converted = copied = errors = 0

        for i, (src_root, src_file) in enumerate(all_files):
            if self._stop_event.is_set():
                break

            self.after(0, lambda v=i: self.progress_var.set(v / total * 100))
            self._set_status(f"Processing {i+1} / {total}  —  {src_file.name}")

            src_size = src_file.stat().st_size

            try:
                out_file = self._resolve_out(src_root, src_file, ext)

                if media == "image":
                    tag, out_size = self._conv_image(src_file, out_file, fmt)
                elif media == "video":
                    tag, out_size = self._conv_video(src_file, out_file, fmt)
                else:
                    tag, out_size = self._conv_audio(src_file, out_file, fmt)

                delta = self._delta(src_size, out_size)
                if tag == "copied":
                    self._write_log(f"[COPIED]     {src_file.name}  {delta}", "copied")
                    copied += 1
                else:
                    self._write_log(f"[CONVERTED]  {src_file.name}  {delta}", "converted")
                    converted += 1

                if self._last_out_dir is None:
                    self._last_out_dir = out_file.parent
                    self.after(0, lambda: self.open_btn.config(state="normal"))

            except Exception as exc:
                self._write_log(f"[ERROR]      {src_file.name}  {exc}", "error")
                errors += 1

        self.after(0, lambda: self.progress_var.set(100))
        prefix  = "Stopped. " if self._stop_event.is_set() else "Done. "
        summary = f"{prefix}Converted: {converted}  Copied: {copied}  Errors: {errors}"
        self._write_log(summary, "info")
        self._set_status(summary)
        self.after(0, self._finish)

    def _delta(self, before: int, after: int) -> str:
        if after == 0:
            return f"({_fmt_size(before)})"
        pct  = (after - before) / before * 100
        sign = "+" if pct >= 0 else ""
        return f"({_fmt_size(before)} → {_fmt_size(after)}, {sign}{pct:.0f}%)"

    def _finish(self):
        self.running = False
        self.stop_btn.config(state="disabled")
        self._update_options_panel()

    # ── Image conversion ───────────────────────────────────────────────────────

    def _conv_image(self, src: Path, out: Path, fmt: str):
        if src.suffix.lower() == out.suffix.lower():
            shutil.copy2(src, out)
            return "copied", out.stat().st_size

        img = Image.open(src)

        # Warn about animated GIF losing frames
        if fmt != "GIF" and hasattr(img, "n_frames") and img.n_frames > 1:
            self._write_log(
                f"  ⚠  Animated GIF — only first frame saved: {src.name}", "warning"
            )

        save_kw = {}

        if fmt == "ICO":
            img = img.convert("RGBA")
            save_kw["sizes"] = [(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)]

        elif fmt == "JPEG":
            save_kw["quality"]  = int(self.quality_var.get())
            save_kw["optimize"] = True
            if img.mode in ("RGBA", "P", "LA"):
                bg = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode == "P":
                    img = img.convert("RGBA")
                mask = img.split()[-1] if img.mode in ("RGBA", "LA") else None
                bg.paste(img, mask=mask)
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

        elif fmt == "BMP":
            if img.mode in ("RGBA", "P", "LA"):
                img = img.convert("RGB")

        elif fmt == "WebP":
            save_kw["quality"] = int(self.quality_var.get())

        img.save(out, **save_kw)
        return "converted", out.stat().st_size

    # ── Video conversion ───────────────────────────────────────────────────────

    def _conv_video(self, src: Path, out: Path, fmt: str):
        if src.suffix.lower() == out.suffix.lower():
            shutil.copy2(src, out)
            return "copied", out.stat().st_size

        kw = _subprocess_kwargs()

        if fmt == "GIF":
            palette = out.with_name(out.stem + "_pal.png")
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(src),
                     "-vf", "fps=10,scale=480:-1:flags=lanczos,palettegen",
                     str(palette)],
                    **kw,
                )
                r = subprocess.run(
                    ["ffmpeg", "-y", "-i", str(src), "-i", str(palette),
                     "-filter_complex",
                     "fps=10,scale=480:-1:flags=lanczos[x];[x][1:v]paletteuse",
                     str(out)],
                    **kw,
                )
            finally:
                if palette.exists():
                    palette.unlink()
            if r.returncode != 0:
                raise RuntimeError(r.stderr[-600:])
            return "converted", out.stat().st_size

        codec_flags, use_crf, use_preset = VIDEO_CODEC_MAP.get(
            fmt, (["-c:v", "libx264", "-c:a", "aac"], True, True)
        )
        cmd = ["ffmpeg", "-y", "-i", str(src)]
        if use_crf:
            cmd += ["-crf", str(int(self.crf_var.get()))]
        if use_preset:
            cmd += ["-preset", self.video_preset_var.get()]
        cmd += codec_flags + [str(out)]

        r = subprocess.run(cmd, **kw)
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-600:])
        return "converted", out.stat().st_size

    # ── Audio conversion ───────────────────────────────────────────────────────

    def _conv_audio(self, src: Path, out: Path, fmt: str):
        if src.suffix.lower() == out.suffix.lower():
            shutil.copy2(src, out)
            return "copied", out.stat().st_size

        codec, has_bitrate = AUDIO_CODEC_MAP.get(fmt, ("copy", False))
        cmd = ["ffmpeg", "-y", "-i", str(src), "-c:a", codec]
        if has_bitrate:
            cmd += ["-b:a", self.audio_bitrate_var.get()]
        cmd.append(str(out))

        r = subprocess.run(cmd, **_subprocess_kwargs())
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-600:])
        return "converted", out.stat().st_size


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = ConverterApp()
    app.mainloop()
