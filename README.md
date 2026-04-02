# Windows Tools

A collection of lightweight Windows desktop utilities built with Python and tkinter. Each tool is self-contained, ships with a dark theme, and requires no technical knowledge to use — just run `install_and_run.bat`.

---

## Tools

### 🖼 HEICtoJPG
Batch-convert HEIC/HEIF images (from iPhone/iPad) to JPG.

- Add one or more source folders
- Set JPEG quality and optionally preserve subfolder structure
- Outputs converted files to a custom folder or auto-created `_converted` sibling

**Dependencies:** `pillow`, `pillow-heif`

---

### 🔄 Universal Media Converter
Convert images, video, and audio between almost any format.

- Supports drag-and-drop of files and folders
- Images: JPEG, PNG, WebP, BMP, GIF, TIFF, HEIC, ICO, TGA
- Video: MP4, MKV, MOV, AVI, WMV, FLV, WebM
- Audio: MP3, FLAC, WAV, AAC, OGG, OPUS, M4A, WMA, AIFF
- Quality/CRF/bitrate controls per format

**Dependencies:** `pillow`, `pillow-heif`, `sv-ttk`, `tkinterdnd2` + [ffmpeg](https://ffmpeg.org/download.html) on PATH for video/audio

---

### ▶ YouTube Downloader
Download video or audio from YouTube and 1000+ other sites by pasting links.

- Paste multiple URLs at once (one per line)
- Video: choose quality (Best / 1080p / 720p / 480p / 360p) and format (mp4 / mkv / webm)
- Audio only: mp3, m4a, opus, flac with selectable bitrate
- Live per-file progress with speed and ETA

**Dependencies:** `yt-dlp`, `sv-ttk` + [ffmpeg](https://ffmpeg.org/download.html) on PATH for audio extraction and video merging

---

### 📋 Clipboard Manager
Keeps a searchable history of everything you copy — text and images.

- Runs in the system tray; close the window to minimise, click the tray icon to reopen
- Stores up to 200 entries (text and images)
- Search filters entries in real time
- Double-click or press Enter to copy an item back to the clipboard
- Image preview thumbnail shown in the detail pane

**Dependencies:** `pillow`, `pystray`, `sv-ttk`, `pywin32`

---

### 🔨 Project Compiler
A GUI frontend for PyInstaller — compile any tool in this collection into a standalone `.exe`.

- Auto-discovers all projects in the directory
- Detects each project's dependencies and applies the correct PyInstaller flags automatically
- Installs missing dependencies before building
- Streams build output live with colour-coded log
- Cleans up `build/` artifacts and opens the `dist/` folder on completion

**Dependencies:** `sv-ttk` + PyInstaller (installed automatically on first build)

---

## Getting Started

Each tool is independent. To run any of them:

```
cd <tool-folder>
install_and_run.bat   # first run — installs Python dependencies then launches
run.bat               # subsequent runs
```

> **Requirements:** Python 3.10+ must be installed and on your PATH.
> Download from [python.org](https://www.python.org/downloads/).

### ffmpeg (for video/audio tools)

Universal Media Converter and YouTube Downloader require ffmpeg for video and audio processing.

1. Download from [ffmpeg.org](https://ffmpeg.org/download.html) or install via winget:
   ```
   winget install ffmpeg
   ```
2. Ensure `ffmpeg` is on your system PATH — both apps will warn you at startup if it's missing.

---

## Project Structure

```
Windows_Tools/
├── HEICtoJPG/
│   ├── converter.py
│   └── requirements.txt
├── universalMediaConverter/
│   ├── converter.py
│   └── requirements.txt
├── ytDownloader/
│   ├── downloader.py
│   └── requirements.txt
├── clipboardManager/
│   ├── manager.py
│   └── requirements.txt
└── projectCompiler/
    ├── compiler.py
    └── requirements.txt
```

Each folder also contains `install_and_run.bat` and `run.bat`.

---

## Compiling to .exe

Use the **Project Compiler** tool to build any project into a standalone executable that runs without Python installed:

```
cd projectCompiler
install_and_run.bat
```

Select a project, adjust the app name if needed, and click **Compile**. The `.exe` will appear in `<project>/dist/`.
