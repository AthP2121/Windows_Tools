#!/usr/bin/env python3
"""Clipboard Manager — history, search, and re-paste for text and images."""

import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk

# ── Optional dependencies ──────────────────────────────────────────────────────
try:
    import pystray
    PYSTRAY_AVAILABLE = True
except ImportError:
    PYSTRAY_AVAILABLE = False

try:
    import sv_ttk
    SV_TTK_AVAILABLE = True
except ImportError:
    SV_TTK_AVAILABLE = False

try:
    from PIL import Image, ImageDraw, ImageGrab, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
    Image = ImageDraw = ImageGrab = ImageTk = None  # type: ignore

try:
    import win32clipboard
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

# ── Constants ──────────────────────────────────────────────────────────────────
CONFIG_DIR   = Path(os.path.expandvars("%APPDATA%")) / "clipboardManager"
CONFIG_FILE  = CONFIG_DIR / "settings.json"
MAX_HISTORY  = 200
POLL_MS      = 500   # clipboard poll interval (milliseconds)

# ── Data model ─────────────────────────────────────────────────────────────────
_uid_seq = 0

def _uid() -> int:
    global _uid_seq
    _uid_seq += 1
    return _uid_seq


@dataclass
class ClipEntry:
    uid:     int
    kind:    str    # "text" | "image"
    content: object # str  |  PIL.Image.Image
    ts:      datetime
    preview: str    # display string (truncated / dimensions)


# ── Tray icon (drawn with PIL) ─────────────────────────────────────────────────
def _make_tray_icon() -> "Image.Image":
    size = 64
    img  = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d    = ImageDraw.Draw(img)
    # Body
    d.rounded_rectangle([6, 14, 58, 60], radius=6, fill="#64748b")
    # Clip tab
    d.rounded_rectangle([21, 7, 43, 21], radius=4, fill="#475569")
    # Text lines
    for y in [27, 34, 41, 48]:
        w = 36 if y < 48 else 22
        d.rectangle([14, y, 14 + w, y + 3], fill="#e2e8f0")
    return img


# ── Windows image clipboard write ──────────────────────────────────────────────
def _write_image_to_clipboard(img: "Image.Image") -> None:
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]  # strip 14-byte BMP file header → CF_DIB
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
    finally:
        win32clipboard.CloseClipboard()


# ── App ────────────────────────────────────────────────────────────────────────
class ClipboardManager:
    def __init__(self):
        # Hidden root — needed for mainloop + clipboard API
        self.root = tk.Tk()
        self.root.withdraw()

        if SV_TTK_AVAILABLE:
            sv_ttk.set_theme("dark")

        # Runtime state
        self._entries:  list[ClipEntry] = []
        self._running   = True
        self._suppress  = False  # True while we're writing clipboard ourselves
        self._thumb     = None   # keep ImageTk ref alive
        self._icon      = None   # pystray.Icon

        self._build_window()
        self._load_settings()

        # Always show the window on launch; tray icon lets user reopen after closing
        self._show_window()

        if PYSTRAY_AVAILABLE and PIL_AVAILABLE:
            self._start_tray()

        self._start_monitor()

    # ── History window ─────────────────────────────────────────────────────────

    def _build_window(self):
        self.win = tk.Toplevel(self.root)
        self.win.title("Clipboard Manager")
        self.win.geometry("660x580")
        self.win.minsize(500, 400)
        self.win.protocol("WM_DELETE_WINDOW", self.win.withdraw)

        pad = {"padx": 10, "pady": 4}

        # ── Header
        hdr = tk.Frame(self.win, height=56, bg="#181818")
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="Clipboard Manager",
                 font=("Segoe UI", 14, "bold"), bg="#181818", fg="#f0f0f0",
                 ).pack(side="left", padx=18, pady=(12, 0))
        self.count_lbl = tk.Label(hdr, text="0 items",
                                  font=("Segoe UI", 9), bg="#181818", fg="#777777")
        self.count_lbl.pack(side="left", padx=(8, 0), pady=(17, 0))

        # ── Search row
        search_row = tk.Frame(self.win)
        search_row.pack(fill="x", **pad)

        self.search_var = tk.StringVar()
        self._search_entry = ttk.Entry(search_row, textvariable=self.search_var,
                                       font=("Segoe UI", 10))
        self._search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._search_placeholder = True
        self._search_entry.insert(0, "Search…")
        self._search_entry.config(foreground="#555555")
        self._search_entry.bind("<FocusIn>",  self._search_focus_in)
        self._search_entry.bind("<FocusOut>", self._search_focus_out)

        ttk.Button(search_row, text="Clear All", command=self._clear_all).pack(side="right")

        # ── Entry list
        list_frame = tk.Frame(self.win)
        list_frame.pack(fill="both", expand=True, **pad)

        list_sb = ttk.Scrollbar(list_frame, orient="vertical")
        self.tree = ttk.Treeview(
            list_frame,
            columns=("time", "type", "preview"),
            show="headings",
            selectmode="browse",
            yscrollcommand=list_sb.set,
        )
        list_sb.config(command=self.tree.yview)

        self.tree.heading("time",    text="Time",    anchor="w")
        self.tree.heading("type",    text="Type",    anchor="w")
        self.tree.heading("preview", text="Content", anchor="w")
        self.tree.column("time",    width=52,  stretch=False, anchor="w")
        self.tree.column("type",    width=52,  stretch=False, anchor="w")
        self.tree.column("preview", width=500, stretch=True,  anchor="w")

        self.tree.pack(side="left", fill="both", expand=True)
        list_sb.pack(side="right", fill="y")

        # Safe to add now — self.tree exists
        self.search_var.trace_add("write", lambda *_: self._refresh_list())

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>",         lambda e: self._copy_selected())
        self.tree.bind("<Return>",           lambda e: self._copy_selected())
        self.tree.bind("<Delete>",           lambda e: self._delete_selected())

        # ── Detail / preview pane
        detail_lf = ttk.LabelFrame(self.win, text="Preview", padding=6)
        detail_lf.pack(fill="x", **pad)

        self.detail_text = tk.Text(
            detail_lf, height=4, state="disabled", wrap="word",
            font=("Segoe UI", 9), relief="flat",
            bg="#141414", fg="#94a3b8",
        )
        self.detail_text.pack(fill="x")

        self.detail_img  = tk.Label(detail_lf, bg="#141414", anchor="nw", text="")
        # shown/hidden per entry type

        # ── Action bar (bottom-docked, packed before progress frame convention)
        btn_bar = tk.Frame(self.win)
        btn_bar.pack(fill="x", padx=10, pady=(2, 8))

        copy_style = "Accent.TButton" if SV_TTK_AVAILABLE else "TButton"
        self.copy_btn = ttk.Button(btn_bar, text="Copy to Clipboard",
                                   command=self._copy_selected, style=copy_style)
        self.copy_btn.pack(side="left", padx=(0, 4))
        ttk.Button(btn_bar, text="Delete", command=self._delete_selected).pack(side="left")

    # ── Search placeholder helpers ─────────────────────────────────────────────

    def _search_focus_in(self, _e=None):
        if self._search_placeholder:
            self._search_entry.delete(0, tk.END)
            self._search_entry.config(foreground="")
            self._search_placeholder = False

    def _search_focus_out(self, _e=None):
        if not self._search_entry.get():
            self._search_entry.insert(0, "Search…")
            self._search_entry.config(foreground="#555555")
            self._search_placeholder = True

    def _get_query(self) -> str:
        return "" if self._search_placeholder else self.search_var.get().strip().lower()

    # ── System-tray ────────────────────────────────────────────────────────────

    def _start_tray(self):
        icon_img = _make_tray_icon()
        menu = pystray.Menu(
            pystray.MenuItem("Show History",
                             lambda: self.root.after(0, self._show_window),
                             default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Clear History",
                             lambda: self.root.after(0, self._clear_all)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit",
                             lambda: self.root.after(0, self._quit)),
        )
        self._icon = pystray.Icon(
            "ClipboardManager", icon_img, "Clipboard Manager", menu
        )
        threading.Thread(target=self._icon.run, daemon=True).start()

    def _show_window(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    # ── Clipboard monitor ──────────────────────────────────────────────────────

    def _start_monitor(self):
        threading.Thread(target=self._monitor_loop, daemon=True).start()

    def _monitor_loop(self):
        last_text:     str | None = None
        last_img_hash: int | None = None

        while self._running:
            try:
                # ── Text ───────────────────────────────────────────────────
                try:
                    text = self.root.clipboard_get()
                    if text and text != last_text:
                        if self._suppress:
                            # We wrote this ourselves — update tracker, skip add
                            self._suppress = False
                        else:
                            self.root.after(0, self._add_text, text)
                        last_text = text
                except tk.TclError:
                    pass

                # ── Image ──────────────────────────────────────────────────
                if PIL_AVAILABLE:
                    clip = ImageGrab.grabclipboard()
                    if isinstance(clip, Image.Image):
                        h = hash(clip.tobytes()[:4096])
                        if h != last_img_hash:
                            last_img_hash = h
                            self.root.after(0, self._add_image, clip.copy())

            except Exception:
                pass

            time.sleep(POLL_MS / 1000)

    # ── Entry management ───────────────────────────────────────────────────────

    def _add_text(self, text: str):
        # Skip if already the newest entry
        if self._entries and self._entries[0].kind == "text" \
                and self._entries[0].content == text:
            return
        preview = text.replace("\n", " ").replace("\t", " ")[:140]
        self._entries.insert(0, ClipEntry(
            uid=_uid(), kind="text", content=text,
            ts=datetime.now(), preview=preview,
        ))
        self._trim()
        self._refresh_list()

    def _add_image(self, img: "Image.Image"):
        # Skip if most recent is same-sized image (rough dedupe)
        if self._entries and self._entries[0].kind == "image" \
                and self._entries[0].content.size == img.size:
            return
        preview = f"Image  {img.width} × {img.height}"
        self._entries.insert(0, ClipEntry(
            uid=_uid(), kind="image", content=img,
            ts=datetime.now(), preview=preview,
        ))
        self._trim()
        self._refresh_list()

    def _trim(self):
        if len(self._entries) > MAX_HISTORY:
            self._entries = self._entries[:MAX_HISTORY]

    def _refresh_list(self):
        query = self._get_query()
        for row in self.tree.get_children():
            self.tree.delete(row)

        for e in self._entries:
            if query:
                haystack = e.preview.lower()
                if e.kind == "text":
                    haystack += " " + e.content.lower()
                if query not in haystack:
                    continue
            self.tree.insert("", tk.END, iid=str(e.uid), values=(
                e.ts.strftime("%H:%M"),
                "Text" if e.kind == "text" else "Image",
                e.preview,
            ))

        n = len(self._entries)
        self.count_lbl.config(text=f"{n} item{'s' if n != 1 else ''}")

    # ── Selection → detail pane ────────────────────────────────────────────────

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        entry = self._entry_by_uid(int(sel[0]))
        if entry:
            self._show_detail(entry)

    def _show_detail(self, entry: ClipEntry):
        self.detail_text.pack_forget()
        self.detail_img.pack_forget()
        self._thumb = None

        if entry.kind == "text":
            self.detail_text.pack(fill="x")
            self.detail_text.config(state="normal")
            self.detail_text.delete("1.0", tk.END)
            self.detail_text.insert("1.0", entry.content)
            self.detail_text.config(state="disabled")
        elif PIL_AVAILABLE:
            self.detail_img.pack(fill="x")
            img = entry.content
            max_h = 130
            ratio = min(1.0, max_h / img.height, 600 / img.width)
            w, h  = max(1, int(img.width * ratio)), max(1, int(img.height * ratio))
            thumb = img.resize((w, h), Image.LANCZOS)
            self._thumb = ImageTk.PhotoImage(thumb)
            self.detail_img.config(image=self._thumb, text="")
        else:
            self.detail_text.pack(fill="x")
            self.detail_text.config(state="normal")
            self.detail_text.delete("1.0", tk.END)
            self.detail_text.insert("1.0", entry.preview)
            self.detail_text.config(state="disabled")

    # ── Actions ────────────────────────────────────────────────────────────────

    def _entry_by_uid(self, uid: int) -> "ClipEntry | None":
        return next((e for e in self._entries if e.uid == uid), None)

    def _copy_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        entry = self._entry_by_uid(int(sel[0]))
        if entry is None:
            return

        self._suppress = True  # tell monitor to ignore the clipboard change we're about to make

        if entry.kind == "text":
            self.root.clipboard_clear()
            self.root.clipboard_append(entry.content)
        else:
            if WIN32_AVAILABLE:
                try:
                    _write_image_to_clipboard(entry.content)
                except Exception as exc:
                    self._suppress = False
                    messagebox.showerror("Copy failed",
                                         f"Could not copy image to clipboard:\n{exc}",
                                         parent=self.win)
                    return
            else:
                self._suppress = False
                messagebox.showinfo(
                    "Install pywin32",
                    "Image clipboard requires pywin32.\n"
                    "Run:  pip install pywin32",
                    parent=self.win,
                )
                return

        # Bubble entry to top so it reflects as "most recent"
        self._entries.remove(entry)
        entry.ts = datetime.now()
        self._entries.insert(0, entry)
        self._refresh_list()
        if self.tree.exists(str(entry.uid)):
            self.tree.selection_set(str(entry.uid))

    def _delete_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        uid = int(sel[0])
        self._entries = [e for e in self._entries if e.uid != uid]
        self.tree.delete(str(uid))
        n = len(self._entries)
        self.count_lbl.config(text=f"{n} item{'s' if n != 1 else ''}")
        self._clear_detail()

    def _clear_all(self):
        if not self._entries:
            return
        if not messagebox.askyesno("Clear History",
                                    f"Delete all {len(self._entries)} clipboard entries?",
                                    parent=self.win):
            return
        self._entries.clear()
        self._refresh_list()
        self._clear_detail()

    def _clear_detail(self):
        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.config(state="disabled")
        self.detail_img.config(image="", text="")
        self._thumb = None

    # ── Settings ───────────────────────────────────────────────────────────────

    def _load_settings(self):
        if not CONFIG_FILE.exists():
            return
        try:
            with open(CONFIG_FILE) as f:
                s = json.load(f)
            if "geometry" in s:
                self.win.geometry(s["geometry"])
        except Exception:
            pass

    def _save_settings(self):
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with open(CONFIG_FILE, "w") as f:
                json.dump({"geometry": self.win.geometry()}, f)
        except Exception:
            pass

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def _quit(self):
        self._running = False
        self._save_settings()
        if self._icon:
            self._icon.stop()
        self.root.quit()

    def run(self):
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self._quit()


# ── Entry point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = ClipboardManager()
    app.run()
