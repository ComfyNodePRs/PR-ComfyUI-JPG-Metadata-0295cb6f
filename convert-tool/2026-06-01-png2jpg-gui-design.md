# PNG2JPG GUI Design

## Overview

Add a PySide6-based GUI (`png2jpg_gui.py`) to the existing `convert-tool/`, reusing core conversion logic from `png2jpg.py`. Users can drag & drop files/folders, configure settings, and batch-convert PNGs to JPG while preserving ComfyUI workflow metadata.

### Existing state

- `png2jpg.py` (408 lines): CLI tool + core conversion functions (`read_png_metadata`, `convert_png_to_jpg`, `format_size`, `scan_and_convert`)
- `convert_png_to_jpg` has a hard `logger` parameter — needs to become optional so GUI can call it without a logger

### Files changed / added

| File | Action |
|------|--------|
| `png2jpg.py` | Minor: make `logger` param optional in `convert_png_to_jpg` |
| `png2jpg_gui.py` | New: ~500 lines, single-file GUI |

---

## Architecture

```
png2jpg.py (CLI + core logic)
    ├── read_png_metadata()
    ├── convert_png_to_jpg()      ← GUI calls this directly
    ├── format_size()
    ├── METADATA_KEYS
    ├── EXIF_SAFE_LIMIT
    └── main() / scan_and_convert()

png2jpg_gui.py (PySide6 GUI)
    ├── FileListModel             ← QAbstractListModel for drag-drop items
    ├── DropZoneWidget            ← Custom QListView accepting drops
    ├── ScanWorker (QThread)      ← Background file scanning
    ├── ConvertWorker (QThread)   ← Background batch conversion
    └── MainWindow                ← Layout + signal wiring
```

`png2jpg_gui.py` imports core functions from `png2jpg.py`. No subprocess, no duplication.

---

## Layout

```
┌─────────────────────────────────────────────────────┐
│  PNG → JPG Converter                    (title bar)  │
├─────────────────────────────┬───────────────────────┤
│                             │                       │
│  Drop Zone (QListView)      │  Settings (QGroupBox) │
│  - supports file & folder   │                       │
│  - shows file name + size   │  Quality: [slider] 95 │
│  - per-item status icon     │                       │
│                             │  Min size: [spin] MB  │
│  [Clear List] button        │                       │
│                             │  [ ] Only with meta   │
│                             │  [ ] Delete original   │
│                             │  [ ] Auto-start       │
│                             │                       │
│                             │  Output: [combo+btn]  │
│                             │  Threads: [spin]      │
├─────────────────────────────┴───────────────────────┤
│  Preview bar: "Scanned 3 files, 2 to convert, ~8MB" │
│  Progress bar + [Start] [Cancel]                    │
├─────────────────────────────────────────────────────┤
│  Log area (QPlainTextEdit, read-only, monospace)    │
│  [10:23] ✓ img1.png → 1.2 MB (saved 71%)            │
│  [10:23] ⊘ img2.png — below size threshold          │
│  [10:23] ✗ img3.png — error: ...                    │
└─────────────────────────────────────────────────────┘
```

---

## Components

### MainWindow

- Title: "PNG → JPG Converter"
- Default size: 900×600, resizable
- Left panel: drop zone (60% width), right panel: settings (40% width)
- Bottom: preview bar + progress + log

### DropZoneWidget (QListView + custom model)

- `acceptDrops`: accepts file URLs and folder URLs
- On drop: walks folders recursively, collects `.png` files, adds to model
- Each item shows: filename, file size (human-readable), status icon (pending/ok/skip/error)
- Duplicate paths are filtered out
- **Clear List** button at bottom-left: clears all items and resets status

### FileListModel (QAbstractListModel)

- Stores list of `(Path, file_size, status)` tuples
- Roles: `DisplayRole` (name), `DecorationRole` (icon), `ToolTipRole` (full path)
- `reapply_filters()`: re-evaluates each file against current filter settings, emits signal with counts for preview bar update

### Settings Panel (QGroupBox)

| Control | Type | Default | Description |
|---------|------|---------|-------------|
| Quality | QSlider + QLabel | 95 (1–100) | JPEG compression quality |
| Min file size | QSpinBox | 4 MB (0–100) | Skip PNGs smaller than this |
| Only with metadata | QCheckBox | Checked | Only convert PNGs with ComfyUI workflow metadata |
| Delete original | QCheckBox | Unchecked | Delete PNG after successful conversion |
| Auto-start on drop | QCheckBox | Unchecked | Skip [Start] button, begin immediately |
| Output directory | QComboBox + QPushButton | "Same as source" | "Same as source" or "Custom..." (opens QFileDialog) |
| Thread count | QSpinBox | 4 (1–16) | Number of parallel conversion workers |

All filter/option changes emit `settings_changed` → triggers preview bar refresh.

### Preview Bar (QHBoxLayout with QLabel)

Shows one line of text updated in real-time:
> "Scanned 12 PNGs, 8 will be converted (~ 34.5 MB estimated savings)"

Updated on:
- Items added/removed from file list
- Any filter/settings change
- After each file conversion completes

Calculation:
- "will be converted" = count of files passing all active filters, excluding already-converted ones
- "estimated savings" = sum of (file_size * estimated_compression_ratio) for candidate files

### Progress Area

- `QProgressBar` (determinate, 0–100%)
- [Start] button: begins conversion, disabled while converting
- [Cancel] button: requests cancellation, enabled only while converting

### Log Area (QPlainTextEdit)

- Read-only, monospace font
- Color-coded entries: ✓ green (success), ⊘ gray (skipped), ✗ red (error)
- Auto-scrolls to bottom

---

## Workers (QThread)

### ScanWorker

Purpose: quickly scan dropped files for metadata (without converting), so the preview bar can show accurate estimates.

Signals:
- `file_checked(Path, has_metadata: bool)` — per file
- `finished(total_with_meta: int, total_size: int)`

### ConvertWorker

Purpose: performs the actual PNG→JPG conversion using `convert_png_to_jpg()` from `png2jpg.py`.

Signals:
- `progress(current, total)` — updates progress bar
- `file_done(Path, result: dict)` — per-file result for log
- `finished()`
- `cancelled()`

Runs a thread pool (`concurrent.futures.ThreadPoolExecutor` with size = thread_count) for parallel conversion of multiple files. Cancellation: set a `threading.Event`, check between files.

Lifecycle:
1. User clicks [Start] → MainWindow collects eligible files (passing all filters)
2. `ConvertWorker` starts, emits `progress` as files complete
3. If [Cancel] clicked → set cancel event, worker finishes current file then stops
4. On `finished` → update preview bar with final stats

---

## Data Flow

```
User drops files/folders
        ↓
MainWindow collects .png paths, deduplicates
        ↓
FileListModel populated with paths + file sizes
        ↓
ScanWorker runs → checks metadata presence per file
        ↓
FileListModel updates status icons (has_meta / no_meta)
        ↓
Preview bar updates with counts (triggered by settings_changed)
        ↓
User clicks [Start] (or auto-start fires)
        ↓
ConvertWorker runs convert_png_to_jpg() per eligible file in thread pool
        ↓
Per file: log entry + progress bar + preview bar refresh
        ↓
Done or cancelled → final log summary
```

---

## png2jpg.py changes

Minimal: make `logger` parameter optional with default `None` in `convert_png_to_jpg()`:

```python
def convert_png_to_jpg(png_path, jpg_path, quality, logger=None):
```

When `logger is None`, skip all `logger.info/debug/warning` calls. The function returns the result dict — GUI uses the dict directly.

---

## Error handling

- Invalid file drops (non-.png, non-existent paths): silently ignored
- Corrupt PNG: caught in `convert_png_to_jpg` → logged as error, continue to next file
- File permission errors: caught, logged, continue
- Output path conflicts (JPG already exists): skip with log message
- Thread cancellation: clean stop between files, no partial writes

---

## Dependencies

- `PySide6` — GUI framework (install via `pip install PySide6`)
- `Pillow` — already required by existing tool
- Python 3.10+ (uses `pathlib`, `concurrent.futures`)
