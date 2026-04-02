#!/usr/bin/env python3
"""YouTube Downloader — paste links, pick quality, download."""

import importlib.util
import json
import os
import shutil
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

# ── Optional extras ────────────────────────────────────────────────────────────
SV_TTK_AVAILABLE = False
try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    pass

YT_DLP_AVAILABLE = importlib.util.find_spec("yt_dlp") is not None
FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None

# ── Settings persistence ───────────────────────────────────────────────────────
CONFIG_DIR  = Path(os.path.expandvars("%APPDATA%")) / "ytDownloader"
CONFIG_FILE = CONFIG_DIR / "settings.json"
DESKTOP     = Path.home() / "Desktop"


def _subprocess_kwargs() -> dict:
    kw: dict = {}
    if sys.platform == "win32":
        import subprocess
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kw


# ── App ────────────────────────────────────────────────────────────────────────
class DownloaderApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("YouTube Downloader")
        self.geometry("780x680")
        self.minsize(640, 560)

        if SV_TTK_AVAILABLE:
            sv_ttk.set_theme("dark")

        # State
        self.output_folder   = tk.StringVar()
        self.mode_var        = tk.StringVar(value="video")
        self.video_quality   = tk.StringVar(value="Best")
        self.video_fmt_var   = tk.StringVar(value="mp4")
        self.audio_fmt_var   = tk.StringVar(value="mp3")
        self.audio_bitrate   = tk.StringVar(value="320k")
        self.progress_var    = tk.DoubleVar()

        self._stop_event   = threading.Event()
        self._running      = False
        self._current_idx  = 0
        self._total        = 0
        self._queued_urls: list[str] = []

        self._build_ui()
        self._load_settings()
        self._check_dependencies()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ────────────────────────────────────────────────────────

    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}

        # Header
        hdr = tk.Frame(self, height=56, bg="#181818")
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="YouTube Downloader",
                 font=("Segoe UI", 14, "bold"), bg="#181818", fg="#f0f0f0"
                 ).pack(side="left", padx=18, pady=(12, 0))
        tk.Label(hdr, text="paste links · pick quality · download",
                 font=("Segoe UI", 9), bg="#181818", fg="#777777"
                 ).pack(side="left", padx=(6, 0), pady=(17, 0))

        # URLs section
        url_lf = ttk.LabelFrame(self, text="URLs", padding=8)
        url_lf.pack(fill="x", **pad)

        txt_row = tk.Frame(url_lf)
        txt_row.pack(fill="x")
        url_sb = ttk.Scrollbar(txt_row, orient="vertical")
        self.url_text = tk.Text(
            txt_row, height=7, font=("Segoe UI", 9),
            wrap="none", yscrollcommand=url_sb.set,
        )
        url_sb.config(command=self.url_text.yview)
        self.url_text.pack(side="left", fill="both", expand=True)
        url_sb.pack(side="right", fill="y")

        tk.Label(url_lf,
                 text="Paste one URL per line. Supports YouTube, Vimeo, Twitter/X, and 1000+ sites.",
                 font=("Segoe UI", 8), fg="#666666"
                 ).pack(anchor="w", pady=(3, 5))

        url_btns = tk.Frame(url_lf)
        url_btns.pack(fill="x")
        ttk.Button(url_btns, text="Paste from Clipboard", command=self._paste_urls).pack(side="left", padx=(0, 4))
        ttk.Button(url_btns, text="Clear",                command=self._clear_urls).pack(side="left")

        # Output folder
        out_lf = ttk.LabelFrame(self, text="Output Folder", padding=8)
        out_lf.pack(fill="x", **pad)

        out_row = tk.Frame(out_lf)
        out_row.pack(fill="x")
        ttk.Entry(out_row, textvariable=self.output_folder,
                  font=("Segoe UI", 9)
                  ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(out_row, text="Browse",     command=self._browse_output).pack(side="left", padx=(0, 4))
        self.open_btn = ttk.Button(out_row, text="Open Folder",
                                   command=self._open_output_folder, state="disabled")
        self.open_btn.pack(side="left")

        tk.Label(out_lf, text="Leave blank to download to your Desktop.",
                 font=("Segoe UI", 8), fg="#666666"
                 ).pack(anchor="w", pady=(3, 0))

        # Format / Quality
        fmt_lf = ttk.LabelFrame(self, text="Format & Quality", padding=8)
        fmt_lf.pack(fill="x", **pad)

        mode_row = tk.Frame(fmt_lf)
        mode_row.pack(fill="x", pady=(0, 6))
        tk.Label(mode_row, text="Mode:", font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        ttk.Radiobutton(mode_row, text="Video + Audio", variable=self.mode_var,
                        value="video", command=self._on_mode_change).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(mode_row, text="Audio Only", variable=self.mode_var,
                        value="audio", command=self._on_mode_change).pack(side="left")

        # Video options sub-frame
        self.vid_opts = tk.Frame(fmt_lf)
        tk.Label(self.vid_opts, text="Quality:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.vid_opts, textvariable=self.video_quality,
                     values=["Best", "1080p", "720p", "480p", "360p"],
                     state="readonly", width=9, font=("Segoe UI", 9)
                     ).pack(side="left", padx=(4, 16))
        tk.Label(self.vid_opts, text="Format:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.vid_opts, textvariable=self.video_fmt_var,
                     values=["mp4", "mkv", "webm"],
                     state="readonly", width=7, font=("Segoe UI", 9)
                     ).pack(side="left", padx=4)

        # Audio options sub-frame
        self.aud_opts = tk.Frame(fmt_lf)
        tk.Label(self.aud_opts, text="Format:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.aud_opts, textvariable=self.audio_fmt_var,
                     values=["mp3", "m4a", "opus", "flac"],
                     state="readonly", width=7, font=("Segoe UI", 9)
                     ).pack(side="left", padx=(4, 16))
        tk.Label(self.aud_opts, text="Bitrate:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(self.aud_opts, textvariable=self.audio_bitrate,
                     values=["320k", "256k", "192k", "128k"],
                     state="readonly", width=7, font=("Segoe UI", 9)
                     ).pack(side="left", padx=4)

        # ffmpeg warning (hidden by default)
        self._ffmpeg_warn = tk.Label(
            fmt_lf,
            text="⚠  ffmpeg not found — audio extraction and video merging unavailable. Install ffmpeg and add it to PATH.",
            font=("Segoe UI", 8), fg="#facc15", wraplength=700, justify="left",
        )

        # yt-dlp missing warning (shown if needed)
        self._ytdlp_warn = tk.Label(
            fmt_lf,
            text="⚠  yt-dlp not installed. Run install_and_run.bat to install dependencies.",
            font=("Segoe UI", 8), fg="#f87171", wraplength=700, justify="left",
        )

        self._on_mode_change()  # Show correct sub-frame initially

        # Action buttons (bottom-docked)
        btn_bar = tk.Frame(self)
        btn_bar.pack(side="bottom", fill="x", padx=10, pady=6)

        self.stop_btn = ttk.Button(btn_bar, text="Stop",
                                   command=self._stop_download, state="disabled")
        self.stop_btn.pack(side="right", padx=(4, 0))

        dl_style = "Accent.TButton" if SV_TTK_AVAILABLE else "TButton"
        self.download_btn = ttk.Button(btn_bar, text="Download",
                                       command=self._start_download, style=dl_style)
        self.download_btn.pack(side="right")

        # Progress section
        prog_lf = ttk.LabelFrame(self, text="Progress", padding=8)
        prog_lf.pack(fill="both", expand=True, **pad)

        self.progress_bar = ttk.Progressbar(prog_lf, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(fill="x", pady=(0, 4))

        self.status_lbl = tk.Label(prog_lf, text="Ready.", anchor="w", font=("Segoe UI", 9))
        self.status_lbl.pack(fill="x")

        log_wrap = tk.Frame(prog_lf)
        log_wrap.pack(fill="both", expand=True, pady=(4, 0))
        log_sb = ttk.Scrollbar(log_wrap, orient="vertical")
        self.log = tk.Text(
            log_wrap, height=7, state="disabled",
            font=("Consolas", 9), bg="#141414", fg="#94a3b8",
            relief="flat", wrap="none", yscrollcommand=log_sb.set,
        )
        log_sb.config(command=self.log.yview)
        self.log.pack(side="left", fill="both", expand=True)
        log_sb.pack(side="right", fill="y")

        self.log.tag_config("done",    foreground="#4ade80")
        self.log.tag_config("error",   foreground="#f87171")
        self.log.tag_config("warning", foreground="#facc15")
        self.log.tag_config("info",    foreground="#94a3b8")

    # ── UI helpers ─────────────────────────────────────────────────────────────

    def _on_mode_change(self):
        mode = self.mode_var.get()
        self.vid_opts.pack_forget()
        self.aud_opts.pack_forget()
        if mode == "video":
            self.vid_opts.pack(fill="x", pady=(0, 4))
        else:
            self.aud_opts.pack(fill="x", pady=(0, 4))

    def _paste_urls(self):
        try:
            text = self.clipboard_get()
        except tk.TclError:
            return
        current = self.url_text.get("1.0", tk.END).rstrip("\n")
        if current:
            text = "\n" + text
        self.url_text.insert(tk.END, text)

    def _clear_urls(self):
        self.url_text.delete("1.0", tk.END)

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_folder.set(folder)
            self.open_btn.config(state="normal")

    def _open_output_folder(self):
        folder = self._resolve_out_dir()
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))

    def _resolve_out_dir(self) -> Path:
        raw = self.output_folder.get().strip()
        return Path(raw) if raw else DESKTOP

    def _get_urls(self) -> list[str]:
        raw = self.url_text.get("1.0", tk.END)
        return [line.strip() for line in raw.splitlines() if line.strip()]

    def _set_status(self, text: str):
        self.status_lbl.config(text=text)

    def _log(self, message: str, tag: str = "info"):
        self.log.config(state="normal")
        self.log.insert(tk.END, message + "\n", tag)
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def _clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", tk.END)
        self.log.config(state="disabled")

    # ── Dependency check ───────────────────────────────────────────────────────

    def _check_dependencies(self):
        if not YT_DLP_AVAILABLE:
            self._ytdlp_warn.pack(anchor="w", pady=(4, 0))
            self.download_btn.config(state="disabled")
        if not FFMPEG_AVAILABLE:
            self._ffmpeg_warn.pack(anchor="w", pady=(4, 0))

    # ── Download logic ─────────────────────────────────────────────────────────

    def _start_download(self):
        if not YT_DLP_AVAILABLE:
            messagebox.showerror("Missing dependency",
                                 "yt-dlp is not installed.\nRun install_and_run.bat first.")
            return

        urls = self._get_urls()
        if not urls:
            messagebox.showwarning("No URLs", "Paste at least one URL before downloading.")
            return

        self._queued_urls = urls
        self._running = True
        self._stop_event.clear()
        self.download_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.progress_var.set(0)
        self._clear_log()
        self._set_status(f"Starting — {len(urls)} URL(s) queued…")

        out_dir = self._resolve_out_dir()
        if self.output_folder.get().strip():
            self.open_btn.config(state="normal")

        thread = threading.Thread(target=self._run_downloads, daemon=True)
        thread.start()

    def _stop_download(self):
        self._stop_event.set()
        self.after(0, self._set_status, "Stopping after current download…")

    def _build_ydl_opts(self, out_dir: Path) -> dict:
        mode = self.mode_var.get()
        opts: dict = {
            "outtmpl":         str(out_dir / "%(title)s.%(ext)s"),
            "quiet":           True,
            "no_warnings":     False,
            "progress_hooks":  [self._ydl_progress_hook],
            "postprocessor_hooks": [self._ydl_pp_hook],
        }
        if sys.platform == "win32":
            opts["windowsfilenames"] = True

        if mode == "audio":
            fmt     = self.audio_fmt_var.get().lower()
            bitrate = self.audio_bitrate.get().replace("k", "")
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [{
                "key":              "FFmpegExtractAudio",
                "preferredcodec":   fmt,
                "preferredquality": bitrate,
            }]
        else:
            quality  = self.video_quality.get()
            fmt_ext  = self.video_fmt_var.get().lower()
            if quality == "Best":
                opts["format"] = f"bestvideo[ext={fmt_ext}]+bestaudio/best/bestvideo+bestaudio/best"
            else:
                h = quality.rstrip("p")
                opts["format"] = (
                    f"bestvideo[height<={h}][ext={fmt_ext}]+bestaudio/best"
                    f"/bestvideo[height<={h}]+bestaudio/best"
                    f"/best[height<={h}]/best"
                )
            opts["merge_output_format"] = fmt_ext

        return opts

    def _ydl_progress_hook(self, d: dict):
        if d["status"] == "downloading":
            pct_str  = (d.get("_percent_str") or "").strip()
            speed    = (d.get("_speed_str")   or "").strip()
            eta      = (d.get("_eta_str")     or "").strip()
            filename = Path(d.get("filename") or "").name
            parts = [p for p in [pct_str, speed, f"ETA {eta}" if eta else ""] if p]
            detail = f"  ({', '.join(parts)})" if parts else ""
            status = f"Downloading {self._current_idx}/{self._total} — {filename}{detail}"
            try:
                pct = float(pct_str.rstrip("%"))
            except (ValueError, AttributeError):
                pct = 0.0
            overall = ((self._current_idx - 1) + pct / 100) / max(self._total, 1) * 100
            self.after(0, self._set_status, status)
            self.after(0, self.progress_var.set, overall)
        elif d["status"] == "finished":
            filename = Path(d.get("filename") or "").name
            self.after(0, self._log, f"[POST-PROC] {filename}", "info")

    def _ydl_pp_hook(self, d: dict):
        if d["status"] == "finished":
            filename = Path(d.get("info_dict", {}).get("filepath") or "").name
            if filename:
                self.after(0, self._log, f"[SAVED]     {filename}", "info")

    def _run_downloads(self):
        import yt_dlp  # imported here so startup is fast even if missing

        urls    = self._queued_urls
        out_dir = self._resolve_out_dir()
        out_dir.mkdir(parents=True, exist_ok=True)

        self._total = len(urls)
        errors = 0

        self.after(0, self._log,
                   f"[INFO] Downloading {self._total} URL(s) → {out_dir}", "info")

        for i, url in enumerate(urls, 1):
            if self._stop_event.is_set():
                self.after(0, self._log, "[STOPPED] Cancelled by user.", "warning")
                break
            self._current_idx = i
            self.after(0, self._set_status, f"Fetching info {i}/{self._total}…")
            self.after(0, self._log, f"[INFO] ({i}/{self._total}) {url}", "info")
            try:
                opts = self._build_ydl_opts(out_dir)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    ydl.download([url])
                self.after(0, self._log, f"[DONE]  {url}", "done")
            except Exception as exc:  # noqa: BLE001
                errors += 1
                msg = str(exc)
                # Trim very long ffmpeg tracebacks
                if len(msg) > 400:
                    msg = msg[:400] + "…"
                self.after(0, self._log, f"[ERROR] {url}\n        {msg}", "error")

        self.after(0, self._finish, len(urls), errors)

    def _finish(self, total: int, errors: int):
        self._running = False
        self.download_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.progress_var.set(100)

        if errors == 0:
            self._set_status(f"Done — {total} download(s) complete.")
            self.open_btn.config(state="normal")
        else:
            ok = total - errors
            self._set_status(f"Done — {ok} succeeded, {errors} failed. See log for details.")
            if ok > 0:
                self.open_btn.config(state="normal")

    # ── Settings ───────────────────────────────────────────────────────────────

    def _load_settings(self):
        if not CONFIG_FILE.exists():
            return
        try:
            with open(CONFIG_FILE) as f:
                s = json.load(f)
            if "geometry"      in s: self.geometry(s["geometry"])
            if "output_folder" in s: self.output_folder.set(s["output_folder"])
            if s.get("output_folder"):
                self.open_btn.config(state="normal")
            if s.get("mode")          in ("video", "audio"):
                self.mode_var.set(s["mode"])
                self._on_mode_change()
            if "video_quality" in s: self.video_quality.set(s["video_quality"])
            if "video_format"  in s: self.video_fmt_var.set(s["video_format"])
            if "audio_format"  in s: self.audio_fmt_var.set(s["audio_format"])
            if "audio_bitrate" in s: self.audio_bitrate.set(s["audio_bitrate"])
        except Exception:
            pass

    def _save_settings(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w") as f:
                json.dump({
                    "geometry":      self.geometry(),
                    "output_folder": self.output_folder.get(),
                    "mode":          self.mode_var.get(),
                    "video_quality": self.video_quality.get(),
                    "video_format":  self.video_fmt_var.get(),
                    "audio_format":  self.audio_fmt_var.get(),
                    "audio_bitrate": self.audio_bitrate.get(),
                }, f)
        except Exception:
            pass

    def _on_close(self):
        self._save_settings()
        self.destroy()


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = DownloaderApp()
    app.mainloop()
