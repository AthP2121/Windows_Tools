import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import shutil
from pathlib import Path

try:
    from pillow_heif import register_heif_opener
    from PIL import Image
    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:
    HEIF_AVAILABLE = False


SUPPORTED_EXTENSIONS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp"}


class ConverterApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("HEIC to JPG Converter")
        self.geometry("700x520")
        self.resizable(True, True)
        self.configure(bg="#f0f0f0")

        self.source_folders = []
        self.output_folder = tk.StringVar()
        self.running = False
        self._stop_event = threading.Event()

        self._build_ui()
        self._check_dependencies()

    def _check_dependencies(self):
        if not HEIF_AVAILABLE:
            messagebox.showwarning(
                "Missing Dependencies",
                "pillow-heif is not installed.\n\n"
                "Run the following command to install it:\n\n"
                "    pip install pillow pillow-heif\n\n"
                "HEIC conversion will not work until this is done."
            )

    def _build_ui(self):
        pad = {"padx": 10, "pady": 5}

        # --- Source folders ---
        src_frame = ttk.LabelFrame(self, text="Source Folders", padding=8)
        src_frame.pack(fill="x", **pad)

        list_frame = tk.Frame(src_frame)
        list_frame.pack(fill="both", expand=True)

        scrollbar = ttk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")

        self.folder_listbox = tk.Listbox(
            list_frame, yscrollcommand=scrollbar.set,
            selectmode=tk.EXTENDED, height=6,
            font=("Segoe UI", 9)
        )
        self.folder_listbox.pack(fill="both", expand=True)
        scrollbar.config(command=self.folder_listbox.yview)

        btn_row = tk.Frame(src_frame)
        btn_row.pack(fill="x", pady=(6, 0))
        ttk.Button(btn_row, text="Add Folder", command=self._add_folder).pack(side="left", padx=(0, 4))
        ttk.Button(btn_row, text="Remove Selected", command=self._remove_selected).pack(side="left")

        # --- Output folder ---
        out_frame = ttk.LabelFrame(self, text="Output Folder", padding=8)
        out_frame.pack(fill="x", **pad)

        out_row = tk.Frame(out_frame)
        out_row.pack(fill="x")
        ttk.Entry(out_row, textvariable=self.output_folder, font=("Segoe UI", 9)).pack(
            side="left", fill="x", expand=True, padx=(0, 6)
        )
        ttk.Button(out_row, text="Browse", command=self._browse_output).pack(side="right")

        out_hint = tk.Label(
            out_frame,
            text="Leave blank to create a '_converted' folder next to each source folder.",
            fg="#666", font=("Segoe UI", 8)
        )
        out_hint.pack(anchor="w", pady=(4, 0))

        # --- Options ---
        opt_frame = ttk.LabelFrame(self, text="Options", padding=8)
        opt_frame.pack(fill="x", **pad)

        self.quality_var = tk.IntVar(value=90)
        q_row = tk.Frame(opt_frame)
        q_row.pack(fill="x")
        tk.Label(q_row, text="JPEG Quality:", font=("Segoe UI", 9)).pack(side="left")
        ttk.Scale(q_row, from_=50, to=100, variable=self.quality_var, orient="horizontal", length=160).pack(side="left", padx=8)
        self.quality_label = tk.Label(q_row, text="90", width=3, font=("Segoe UI", 9))
        self.quality_label.pack(side="left")
        self.quality_var.trace_add("write", self._update_quality_label)

        self.preserve_structure_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt_frame, text="Preserve subfolder structure", variable=self.preserve_structure_var).pack(anchor="w", pady=(4, 0))

        # --- Action buttons (packed before progress so they're always visible) ---
        action_row = tk.Frame(self, bg="#f0f0f0")
        action_row.pack(fill="x", padx=10, pady=(4, 10), side="bottom")

        self.convert_btn = ttk.Button(action_row, text="Convert", command=self._start_conversion)
        self.convert_btn.pack(side="right", padx=(6, 0))
        self.stop_btn = ttk.Button(action_row, text="Stop", command=self._stop_conversion, state="disabled")
        self.stop_btn.pack(side="right")

        # --- Progress ---
        prog_frame = ttk.LabelFrame(self, text="Progress", padding=8)
        prog_frame.pack(fill="both", expand=True, **pad)

        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(prog_frame, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(fill="x")

        self.status_label = tk.Label(prog_frame, text="Ready.", anchor="w", font=("Segoe UI", 9), fg="#333")
        self.status_label.pack(fill="x", pady=(4, 0))

        self.log_text = tk.Text(prog_frame, height=5, state="disabled", font=("Consolas", 8), bg="#1e1e1e", fg="#d4d4d4")
        self.log_text.pack(fill="both", expand=True, pady=(4, 0))

    def _update_quality_label(self, *_):
        self.quality_label.config(text=str(self.quality_var.get()))

    def _add_folder(self):
        folder = filedialog.askdirectory(title="Select Source Folder")
        if folder and folder not in self.source_folders:
            self.source_folders.append(folder)
            self.folder_listbox.insert(tk.END, folder)

    def _remove_selected(self):
        selected = list(self.folder_listbox.curselection())
        for idx in reversed(selected):
            self.folder_listbox.delete(idx)
            del self.source_folders[idx]

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_folder.set(folder)

    def _log(self, message):
        self.log_text.config(state="normal")
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.config(state="disabled")

    def _set_status(self, text):
        self.status_label.config(text=text)

    def _start_conversion(self):
        if not HEIF_AVAILABLE:
            messagebox.showerror("Error", "pillow-heif is not installed.\nRun: pip install pillow pillow-heif")
            return
        if not self.source_folders:
            messagebox.showwarning("No Folders", "Please add at least one source folder.")
            return

        self.running = True
        self._stop_event.clear()
        self.convert_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.progress_var.set(0)
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", tk.END)
        self.log_text.config(state="disabled")

        thread = threading.Thread(target=self._run_conversion, daemon=True)
        thread.start()

    def _stop_conversion(self):
        self._stop_event.set()
        self._set_status("Stopping...")

    def _run_conversion(self):
        quality = self.quality_var.get()
        preserve = self.preserve_structure_var.get()
        output_root = self.output_folder.get().strip() or None

        all_files = []
        for src in self.source_folders:
            src_path = Path(src)
            for f in src_path.rglob("*"):
                if f.is_file() and not f.name.startswith("._") and f.suffix.lower() in SUPPORTED_EXTENSIONS:
                    all_files.append((src_path, f))

        total = len(all_files)
        if total == 0:
            self.after(0, self._set_status, "No supported image files found.")
            self.after(0, self._finish)
            return

        converted = 0
        copied = 0
        skipped = 0
        errors = 0

        for i, (src_root, src_file) in enumerate(all_files):
            if self._stop_event.is_set():
                break

            # Determine output path
            if output_root:
                out_base = Path(output_root)
                if preserve:
                    rel = src_file.relative_to(src_root)
                    out_dir = out_base / src_root.name / rel.parent
                else:
                    out_dir = out_base / src_root.name
            else:
                converted_root = src_root.parent / (src_root.name + "_converted")
                if preserve:
                    rel = src_file.relative_to(src_root)
                    out_dir = converted_root / rel.parent
                else:
                    out_dir = converted_root

            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / (src_file.stem + ".jpg")

            ext = src_file.suffix.lower()
            try:
                if ext in (".heic", ".heif"):
                    img = Image.open(src_file)
                    img = img.convert("RGB")
                    img.save(out_file, "JPEG", quality=quality)
                    converted += 1
                    self.after(0, self._log, f"[CONVERTED] {src_file.name}")
                elif ext in (".jpg", ".jpeg"):
                    shutil.copy2(src_file, out_file)
                    copied += 1
                    self.after(0, self._log, f"[COPIED]    {src_file.name}")
                else:
                    img = Image.open(src_file)
                    img = img.convert("RGB")
                    img.save(out_file, "JPEG", quality=quality)
                    converted += 1
                    self.after(0, self._log, f"[CONVERTED] {src_file.name}")
            except Exception as e:
                errors += 1
                self.after(0, self._log, f"[ERROR]     {src_file.name} — {e}")

            pct = (i + 1) / total * 100
            self.after(0, self.progress_var.set, pct)
            self.after(0, self._set_status, f"Processing {i + 1} / {total}...")

        summary = f"Done. Converted: {converted}  Copied: {copied}  Errors: {errors}"
        if self._stop_event.is_set():
            summary = f"Stopped. " + summary
        self.after(0, self._set_status, summary)
        self.after(0, self._log, "--- " + summary + " ---")
        self.after(0, self._finish)

    def _finish(self):
        self.running = False
        self.convert_btn.config(state="normal")
        self.stop_btn.config(state="disabled")


if __name__ == "__main__":
    app = ConverterApp()
    app.mainloop()
