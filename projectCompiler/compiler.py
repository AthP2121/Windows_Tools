#!/usr/bin/env python3
"""Project Compiler — select a project and build it to a standalone .exe."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk

# ── Optional extras ────────────────────────────────────────────────────────────
SV_TTK_AVAILABLE = False
try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    pass

# ── Constants ──────────────────────────────────────────────────────────────────
# Maps requirement names (lowercase) to the PyInstaller flags they need.
# Longer keys must be checked before shorter prefix-matches (pillow-heif > pillow).
PACKAGE_FLAGS: dict[str, list[str]] = {
    "pillow-heif": ["--collect-all", "pillow_heif",
                    "--hidden-import", "PIL._tkinter_finder"],
    "pillow":      ["--hidden-import", "PIL._tkinter_finder"],
    "sv-ttk":      ["--collect-all", "sv_ttk"],
    "tkinterdnd2": ["--collect-all", "tkinterdnd2"],
    "yt-dlp":      ["--collect-all", "yt_dlp"],
    "pystray":     ["--collect-all", "pystray",
                    "--hidden-import", "pystray._win32"],
    "pywin32":     ["--collect-all", "win32clipboard",
                    "--hidden-import", "win32api",
                    "--hidden-import", "win32con"],
}
# Sorted longest-first so more-specific keys win.
_SORTED_PKG_KEYS = sorted(PACKAGE_FLAGS.keys(), key=len, reverse=True)

ENTRY_FALLBACKS = ["converter.py", "downloader.py", "main.py", "app.py"]

CONFIG_DIR  = Path(os.path.expandvars("%APPDATA%")) / "projectCompiler"
CONFIG_FILE = CONFIG_DIR / "settings.json"

_REQ_STRIP = re.compile(r"[><=!~\s].*")   # strips version specifiers


# ── Project discovery helpers ──────────────────────────────────────────────────

def _find_entry(d: Path, py_files: list[Path]) -> Path:
    """Return the most likely entry-point .py file in project dir d."""
    for f in py_files:
        try:
            src = f.read_text(encoding="utf-8", errors="ignore")
            if '__name__ == "__main__"' in src or "__name__ == '__main__'" in src:
                return f
        except OSError:
            pass
    for name in ENTRY_FALLBACKS:
        candidate = d / name
        if candidate.exists():
            return candidate
    return sorted(py_files)[0]


def _parse_requirements(req_file: Path) -> list[str]:
    """Return lowercase package names from a requirements.txt."""
    deps: list[str] = []
    for line in req_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = _REQ_STRIP.sub("", line).lower()
        if name:
            deps.append(name)
    return deps


def _detect_built(d: Path) -> bool:
    dist = d / "dist"
    return dist.is_dir() and any(dist.glob("*.exe"))


def discover_projects() -> list[dict]:
    """Scan sibling directories and return a list of compilable project dicts."""
    parent = Path(__file__).parent.parent
    results: list[dict] = []
    for d in sorted(parent.iterdir()):
        if not d.is_dir():
            continue
        if d.name.startswith(".") or d.name == Path(__file__).parent.name:
            continue
        py_files = list(d.glob("*.py"))
        req_file = d / "requirements.txt"
        if not py_files or not req_file.exists():
            continue
        entry = _find_entry(d, py_files)
        deps  = _parse_requirements(req_file)
        results.append({
            "name":  d.name,
            "dir":   d,
            "entry": entry,
            "deps":  deps,
            "built": _detect_built(d),
        })
    return results


def _dir_to_appname(name: str) -> str:
    """Convert a directory name to a PascalCase app name."""
    parts = re.split(r"[\s_\-]+", name)
    return "".join((p[0].upper() + p[1:]) if p else "" for p in parts)


def _build_pyinstaller_cmd(project: dict, app_name: str) -> list[str]:
    """Assemble the full PyInstaller command list for a project."""
    cmd = [sys.executable, "-m", "PyInstaller",
           "--onefile", "--windowed",
           "--name", app_name,
           "--distpath", str(project["dir"] / "dist"),
           "--workpath", str(project["dir"] / "build"),
           "--specpath", str(project["dir"])]

    added: set[str] = set()
    for dep in project["deps"]:
        for key in _SORTED_PKG_KEYS:
            if dep == key:
                sig = " ".join(PACKAGE_FLAGS[key])
                if sig not in added:
                    cmd += PACKAGE_FLAGS[key]
                    added.add(sig)
                break

    cmd.append(str(project["entry"]))
    return cmd


def _classify_line(line: str) -> str:
    """Assign a log color tag based on PyInstaller output content."""
    lower = line.lower()
    if any(w in lower for w in ("error", "exception", "traceback", "failed", "no such")):
        return "error"
    if any(w in lower for w in ("warn", "warning")):
        return "warning"
    if any(w in lower for w in ("successfully built", "exe built ok",
                                 "building exe", "completed successfully")):
        return "done"
    return "info"


# ── Application ────────────────────────────────────────────────────────────────

class CompilerApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("Project Compiler")
        self.geometry("860x660")
        self.minsize(720, 540)

        if SV_TTK_AVAILABLE:
            sv_ttk.set_theme("dark")

        # Runtime state
        self._projects: list[dict] = []
        self._selected: dict | None = None
        self._building = False
        self._last_selected_name = ""

        # Tk variables
        self.app_name_var   = tk.StringVar()
        self.clean_var      = tk.BooleanVar(value=True)
        self.open_after_var = tk.BooleanVar(value=True)

        self._build_ui()
        self._load_settings()
        self._refresh_projects()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ────────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_header()
        # Action bar packed before progress so it stays visible when window shrinks
        self._build_action_bar()
        self._build_projects_panel()
        self._build_config_panel()
        self._build_progress_panel()

    def _build_header(self):
        hdr = tk.Frame(self, height=56, bg="#181818")
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="Project Compiler",
                 font=("Segoe UI", 14, "bold"), bg="#181818", fg="#f0f0f0"
                 ).pack(side="left", padx=18, pady=(12, 0))
        tk.Label(hdr, text="select · configure · build",
                 font=("Segoe UI", 9), bg="#181818", fg="#777777"
                 ).pack(side="left", padx=(6, 0), pady=(17, 0))

    def _build_projects_panel(self):
        lf = ttk.LabelFrame(self, text="Projects", padding=8)
        lf.pack(fill="x", padx=10, pady=4)

        tree_wrap = tk.Frame(lf)
        tree_wrap.pack(fill="x")

        sb = ttk.Scrollbar(tree_wrap, orient="vertical")
        self.tree = ttk.Treeview(
            tree_wrap,
            columns=("name", "entry", "status"),
            show="headings",
            height=4,
            selectmode="browse",
            yscrollcommand=sb.set,
        )
        sb.config(command=self.tree.yview)

        self.tree.heading("name",   text="Project",      anchor="w")
        self.tree.heading("entry",  text="Entry Point",  anchor="w")
        self.tree.heading("status", text="Status",       anchor="center")
        self.tree.column("name",   width=200, stretch=True,  anchor="w")
        self.tree.column("entry",  width=180, stretch=True,  anchor="w")
        self.tree.column("status", width=110, stretch=False, anchor="center")

        self.tree.pack(side="left", fill="x", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        btn_row = tk.Frame(lf)
        btn_row.pack(fill="x", pady=(6, 0))
        ttk.Button(btn_row, text="Refresh", command=self._refresh_projects).pack(side="left")

    def _build_config_panel(self):
        self.cfg_lf = ttk.LabelFrame(self, text="Build Configuration", padding=8)
        self.cfg_lf.pack(fill="x", padx=10, pady=4)

        # App name
        name_row = tk.Frame(self.cfg_lf)
        name_row.pack(fill="x", pady=(0, 4))
        tk.Label(name_row, text="App name:", font=("Segoe UI", 9),
                 width=18, anchor="w").pack(side="left")
        self._name_entry = ttk.Entry(name_row, textvariable=self.app_name_var,
                                     font=("Segoe UI", 9))
        self._name_entry.pack(side="left", fill="x", expand=True)

        # Options
        self._clean_chk = ttk.Checkbutton(self.cfg_lf,
                                           text="Clean build artifacts after compile",
                                           variable=self.clean_var)
        self._clean_chk.pack(anchor="w")
        self._open_chk = ttk.Checkbutton(self.cfg_lf,
                                          text="Open dist folder when done",
                                          variable=self.open_after_var)
        self._open_chk.pack(anchor="w")

        # Detected dependencies
        dep_row = tk.Frame(self.cfg_lf)
        dep_row.pack(fill="x", pady=(6, 0))
        tk.Label(dep_row, text="Dependencies:", font=("Segoe UI", 9),
                 width=18, anchor="w").pack(side="left")
        self.deps_label = tk.Label(dep_row, text="Select a project above",
                                   font=("Segoe UI", 9), fg="#555555", anchor="w")
        self.deps_label.pack(side="left", fill="x", expand=True)

        # PyInstaller flags preview
        flags_row = tk.Frame(self.cfg_lf)
        flags_row.pack(fill="x", pady=(2, 0))
        tk.Label(flags_row, text="Extra flags:", font=("Segoe UI", 9),
                 width=18, anchor="w").pack(side="left")
        self.flags_label = tk.Label(flags_row, text="—",
                                    font=("Segoe UI", 8), fg="#555555",
                                    anchor="w", wraplength=560, justify="left")
        self.flags_label.pack(side="left", fill="x", expand=True)

        self._set_config_state("disabled")

    def _build_action_bar(self):
        bar = tk.Frame(self)
        bar.pack(side="bottom", fill="x", padx=10, pady=6)

        self.open_dist_btn = ttk.Button(bar, text="Open Output Folder",
                                        command=self._open_dist_folder, state="disabled")
        self.open_dist_btn.pack(side="right", padx=(4, 0))

        compile_style = "Accent.TButton" if SV_TTK_AVAILABLE else "TButton"
        self.compile_btn = ttk.Button(bar, text="Compile",
                                      command=self._start_build, style=compile_style)
        self.compile_btn.pack(side="right")

    def _build_progress_panel(self):
        lf = ttk.LabelFrame(self, text="Progress", padding=8)
        lf.pack(fill="both", expand=True, padx=10, pady=4)

        self.progress_bar = ttk.Progressbar(lf, mode="indeterminate")
        self.progress_bar.pack(fill="x", pady=(0, 4))

        self.status_lbl = tk.Label(lf, text="Ready.", anchor="w", font=("Segoe UI", 9))
        self.status_lbl.pack(fill="x")

        log_wrap = tk.Frame(lf)
        log_wrap.pack(fill="both", expand=True, pady=(4, 0))

        log_sb = ttk.Scrollbar(log_wrap, orient="vertical")
        self.log = tk.Text(
            log_wrap, state="disabled",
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

    # ── Config panel helpers ───────────────────────────────────────────────────

    def _set_config_state(self, state: str):
        for widget in (self._name_entry, self._clean_chk, self._open_chk):
            try:
                widget.config(state=state)
            except tk.TclError:
                pass

    def _update_config_for(self, project: dict):
        self.app_name_var.set(_dir_to_appname(project["name"]))
        self.deps_label.config(
            text=", ".join(project["deps"]) if project["deps"] else "none",
            fg="#94a3b8"
        )
        # Build a readable preview of extra flags (excluding --onefile etc.)
        cmd = _build_pyinstaller_cmd(project, "APP")
        # Extract only the "extra" flags between windowed and the entry point
        try:
            start = cmd.index("--windowed") + 1
            # Skip --name APP --distpath ... --workpath ... --specpath ...
            extra = []
            i = start
            while i < len(cmd) - 1:  # -1 to skip entry point (last item)
                flag = cmd[i]
                if flag in ("--name", "--distpath", "--workpath", "--specpath"):
                    i += 2
                elif flag.endswith(".py"):
                    i += 1
                else:
                    extra.append(flag)
                    i += 1
            self.flags_label.config(
                text=" ".join(extra) if extra else "(none)",
                fg="#94a3b8"
            )
        except ValueError:
            self.flags_label.config(text="—")

    # ── Treeview operations ────────────────────────────────────────────────────

    def _refresh_projects(self):
        self._projects = discover_projects()
        for row in self.tree.get_children():
            self.tree.delete(row)

        for p in self._projects:
            status = "✓  Built" if p["built"] else "—  Not built"
            self.tree.insert("", tk.END, iid=p["name"],
                             values=(p["name"], p["entry"].name, status))

        # Restore prior selection
        if self._last_selected_name:
            match = next((p for p in self._projects
                          if p["name"] == self._last_selected_name), None)
            if match:
                self.tree.selection_set(match["name"])
                self.tree.focus(match["name"])
                self._selected = match
                self._update_config_for(match)
                self._set_config_state("normal")
                if match["built"]:
                    self.open_dist_btn.config(state="normal")
                return

        self._selected = None
        self._set_config_state("disabled")

    def _on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        name = sel[0]
        project = next((p for p in self._projects if p["name"] == name), None)
        if project is None:
            return

        self._selected = project
        self._last_selected_name = name
        self._update_config_for(project)
        self._set_config_state("normal")

        if project["built"]:
            self.open_dist_btn.config(state="normal")
        else:
            self.open_dist_btn.config(state="disabled")

    # ── Build pipeline ─────────────────────────────────────────────────────────

    def _start_build(self):
        if self._building:
            return
        if self._selected is None:
            messagebox.showwarning("No Project", "Select a project from the list first.")
            return
        app_name = self.app_name_var.get().strip()
        if not app_name:
            messagebox.showwarning("App Name", "App name cannot be empty.")
            return

        self._building = True
        self.compile_btn.config(state="disabled")
        self._clear_log()
        self._set_status("Checking PyInstaller…")
        self.progress_bar.start(12)

        project = self._selected
        self._ensure_pyinstaller(
            lambda: self._install_project_deps(project, app_name)
        )

    def _ensure_pyinstaller(self, callback):
        if importlib.util.find_spec("PyInstaller") is not None:
            self.after(0, callback)
            return

        self._log("PyInstaller not found — installing via pip…", "warning")

        def _install():
            kw: dict = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
            }
            if sys.platform == "win32":
                kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.Popen(
                [sys.executable, "-m", "pip", "install", "pyinstaller"], **kw
            )
            for line in proc.stdout:
                self.after(0, self._log, line.rstrip(), "info")
            proc.wait()
            if proc.returncode == 0:
                self.after(0, self._log, "PyInstaller installed successfully.", "done")
                self.after(0, callback)
            else:
                self.after(0, self._log, "Failed to install PyInstaller.", "error")
                self.after(0, self._on_build_done, False, None)

        threading.Thread(target=_install, daemon=True).start()

    def _install_project_deps(self, project: dict, app_name: str):
        """Silently pip-install the project's requirements before PyInstaller runs."""
        req_file = project["dir"] / "requirements.txt"
        if not req_file.exists():
            self.after(0, self._run_build, project, app_name)
            return

        self.after(0, self._set_status, "Installing project dependencies…")
        self.after(0, self._log, "[INFO] pip install -r requirements.txt  (silent)", "info")

        def _install():
            kw: dict = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text":   True,
            }
            if sys.platform == "win32":
                kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.Popen(
                [sys.executable, "-m", "pip", "install", "-r", str(req_file), "-q"],
                **kw,
            )
            output = proc.stdout.read().strip()
            proc.wait()
            if proc.returncode == 0:
                self.after(0, self._log, "[INFO] Dependencies ready.", "info")
                self.after(0, self._run_build, project, app_name)
            else:
                self.after(0, self._log,
                           f"[ERROR] pip install failed:\n{output}", "error")
                self.after(0, self._on_build_done, False, None)

        threading.Thread(target=_install, daemon=True).start()

    def _run_build(self, project: dict, app_name: str):
        cmd = _build_pyinstaller_cmd(project, app_name)
        self._set_status(f"Building {app_name}.exe…")
        self._log(f"[INFO] Project : {project['dir']}", "info")
        self._log(f"[INFO] Entry   : {project['entry'].name}", "info")
        self._log(f"[INFO] Command : {' '.join(cmd)}", "info")
        self._log("", "info")
        threading.Thread(
            target=self._build_worker,
            args=(project, app_name, cmd),
            daemon=True,
        ).start()

    def _build_worker(self, project: dict, app_name: str, cmd: list[str]):
        kw: dict = {
            "stdout":   subprocess.PIPE,
            "stderr":   subprocess.STDOUT,
            "text":     True,
            "encoding": "utf-8",
            "errors":   "replace",
            "cwd":      str(project["dir"]),
        }
        if sys.platform == "win32":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW

        try:
            proc = subprocess.Popen(cmd, **kw)
        except FileNotFoundError as exc:
            self.after(0, self._log, f"[ERROR] {exc}", "error")
            self.after(0, self._on_build_done, False, project)
            return

        for raw in proc.stdout:
            line = raw.rstrip()
            if line:
                self.after(0, self._log, line, _classify_line(line))

        proc.wait()
        self.after(0, self._on_build_done, proc.returncode == 0, project)

    def _on_build_done(self, success: bool, project: dict | None):
        self._building = False
        self.progress_bar.stop()
        self.compile_btn.config(state="normal")

        if not success or project is None:
            self._set_status("Build failed. See log for details.")
            self._log("[ERROR] Build did not complete successfully.", "error")
            return

        app_name = self.app_name_var.get().strip()
        exe_path = project["dir"] / "dist" / f"{app_name}.exe"
        self._log("", "info")
        self._log(f"[DONE]  Build succeeded → {exe_path}", "done")
        self._set_status(f"Done — {app_name}.exe is ready.")

        project["built"] = True
        try:
            self.tree.set(project["name"], "status", "✓  Built")
        except tk.TclError:
            pass
        self.open_dist_btn.config(state="normal")

        if self.clean_var.get():
            self._clean_build_artifacts(project, app_name)

        if self.open_after_var.get():
            self._open_dist_folder_for(project)

    def _clean_build_artifacts(self, project: dict, app_name: str):
        build_dir = project["dir"] / "build"
        spec_file = project["dir"] / f"{app_name}.spec"
        if build_dir.exists():
            shutil.rmtree(build_dir, ignore_errors=True)
            self._log(f"[INFO] Cleaned: {build_dir}", "info")
        if spec_file.exists():
            spec_file.unlink(missing_ok=True)
            self._log(f"[INFO] Removed: {spec_file.name}", "info")

    # ── Output folder ──────────────────────────────────────────────────────────

    def _open_dist_folder(self):
        if self._selected:
            self._open_dist_folder_for(self._selected)

    def _open_dist_folder_for(self, project: dict):
        dist = project["dir"] / "dist"
        dist.mkdir(parents=True, exist_ok=True)
        os.startfile(str(dist))

    # ── Log / status helpers ───────────────────────────────────────────────────

    def _log(self, line: str, tag: str = "info"):
        self.log.config(state="normal")
        self.log.insert(tk.END, line + "\n", tag)
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def _clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", tk.END)
        self.log.config(state="disabled")

    def _set_status(self, text: str):
        self.status_lbl.config(text=text)

    # ── Settings ───────────────────────────────────────────────────────────────

    def _load_settings(self):
        if not CONFIG_FILE.exists():
            return
        try:
            with open(CONFIG_FILE) as f:
                s = json.load(f)
            if "geometry"      in s: self.geometry(s["geometry"])
            if "last_project"  in s: self._last_selected_name = s["last_project"]
            if "clean_after"   in s: self.clean_var.set(s["clean_after"])
            if "open_after"    in s: self.open_after_var.set(s["open_after"])
        except Exception:
            pass

    def _save_settings(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w") as f:
                json.dump({
                    "geometry":     self.geometry(),
                    "last_project": self._selected["name"] if self._selected else "",
                    "clean_after":  self.clean_var.get(),
                    "open_after":   self.open_after_var.get(),
                }, f, indent=2)
        except Exception:
            pass

    def _on_close(self):
        self._save_settings()
        self.destroy()


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = CompilerApp()
    app.mainloop()
