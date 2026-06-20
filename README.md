# simple_video_editor

A small desktop video and audio editor built with Python, PySide6, and FFmpeg.

It focuses on quick local edits: trim a range, export to another format, change FPS, resize, rotate, split into parts, or extract/convert audio.

![simple_video_editor screenshot](screenshot%20simple_video_editor.jpg)

## Features

- Open common video and audio files.
- Preview media with a PySide6 desktop UI.
- Set IN and OUT points with sliders or keyboard shortcuts.
- Export MP4, MKV, MOV, WEBM, GIF, MP3, M4A, WAV, and FLAC.
- Change FPS with presets from 12 to 60 FPS.
- Resize by percentage or max side.
- Rotate 90 degrees clockwise, 90 degrees counter-clockwise, or 180 degrees.
- Keep or remove audio when exporting video.
- Fast copy mode for quick trims when no re-encoding is needed.
- Auto split the selected range into multiple output files.

## Requirements

- Python 3.10 or newer.
- FFmpeg and FFprobe installed and available on `PATH`.
- Python package: `PySide6`.

Check FFmpeg:

```bash
ffmpeg -version
ffprobe -version
```

If those commands are not found, install FFmpeg and add its `bin` folder to your system `PATH`.

## Installation

```bash
git clone https://github.com/Shai7net/simple_video_editor.git
cd simple_video_editor
python -m venv .venv
```

Activate the environment:

```bash
# Windows
.\.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate
```

Install dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Run

```bash
python simple_video_editor.py
```

On Windows, you can also run:

```bat
simple_video_editor.bat
```

The batch file launches the app from its own folder and checks that PySide6 is installed.

## Basic Workflow

1. Click `Open` and choose a video or audio file.
2. Move the playhead and set IN/OUT points.
3. Choose format, FPS, resize, rotate, audio, and split options.
4. Choose an output folder and file name.
5. Click `Export`.

## Shortcuts

- `Ctrl+O`: open media.
- `Ctrl+E`: export.
- `Space`: play or pause.
- `I`: set IN from playhead.
- `O`: set OUT from playhead.

## Notes

- Fast copy is fastest, but it can cut on keyframes and cannot apply FPS, resize, or rotation changes.
- Re-encoding is required for resize, rotate, FPS conversion, GIF export, and most format conversions.
- Generated files and smoke-test media are intentionally ignored by Git.

## License

MIT. See `LICENSE`.
