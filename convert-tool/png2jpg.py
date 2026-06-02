#!/usr/bin/env python3
"""
PNG to JPG Converter with ComfyUI Workflow Metadata
====================================================
Scans a directory for PNG files containing ComfyUI workflow metadata,
converts them to JPG format, and preserves the workflow info in EXIF
UserComment (tag 0x9286) — compatible with the comfyui-jpg-metadata plugin.

EXIF APP1 segment has a ~64KB practical limit. If the serialized metadata
exceeds this limit, the metadata is saved as a separate .json file instead,
while the image is still converted to JPG (without embedded workflow).

Usage:
    python png2jpg.py [OPTIONS] [INPUT_DIR]

Examples:
    # Convert all PNGs in the ComfyUI output directory
    python png2jpg.py "D:/tools/comfyui/ComfyUI/output"

    # Recursive scan with quality 90
    python png2jpg.py --recursive --quality 90 "D:/tools/comfyui/ComfyUI/output"

    # Dry-run to preview conversions without actually converting
    python png2jpg.py --dry-run "D:/tools/comfyui/ComfyUI/output"
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime
from pathlib import Path

from PIL import Image

# ============================================================
# Default Configuration — edit these or use command-line flags
# ============================================================
DEFAULT_INPUT_DIR = r"D:\tools\comfyui\ComfyUI\output"
DEFAULT_QUALITY = 95
DEFAULT_RECURSIVE = False
DEFAULT_DELETE_ORIGINAL = False
DEFAULT_DRY_RUN = False

# EXIF APP1 segment max is 65535 bytes (16-bit length field).
# After TIFF header (6 bytes), IFD overhead (~26 bytes), we have ~65500 usable.
# Use 64000 as a safe threshold for the serialized JSON string.
EXIF_SAFE_LIMIT = 64000

# Metadata keys to extract from PNG tEXt chunks
METADATA_KEYS = ("prompt", "workflow", "secret_for_private_image")


def setup_logging(log_file: Path) -> logging.Logger:
    """Configure dual-output logging (console + file)."""
    logger = logging.getLogger("png2jpg")
    logger.setLevel(logging.DEBUG)

    if logger.handlers:
        return logger

    # File handler — full detail with timestamp
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S",
    ))
    logger.addHandler(fh)

    # Console handler — concise, no timestamp
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(ch)

    return logger


def read_png_metadata(png_path: Path) -> dict:
    """
    Read ComfyUI workflow metadata from a PNG file's tEXt chunks.

    Returns a dict with all found metadata keys, or an empty dict
    if no workflow-related metadata is present.
    """
    img = Image.open(png_path)
    metadata = {}

    for key in METADATA_KEYS:
        value = img.info.get(key)
        if value is not None:
            # PNG tEXt values are strings; try to parse as JSON
            if isinstance(value, str):
                try:
                    metadata[key] = json.loads(value)
                except (json.JSONDecodeError, ValueError):
                    metadata[key] = value
            else:
                metadata[key] = value

    img.close()
    return metadata


def convert_png_to_jpg(
    png_path: Path,
    jpg_path: Path,
    quality: int,
    logger: logging.Logger = None,
    require_metadata: bool = True,
) -> dict:
    """
    Convert a single PNG to JPG with ComfyUI workflow metadata in EXIF.

    When require_metadata=True (default), PNGs without workflow metadata are
    skipped. When False, they are still converted (just without embedded metadata).

    Returns a result dict with status information:
        {
            "status": "converted" | "skipped" | "error",
            "metadata_size": int,
            "exif_embedded": bool,
            "json_sidecar": str | None,
            "original_size": int,
            "converted_size": int,
            "message": str,
        }
    """
    result = {
        "status": "converted",
        "metadata_size": 0,
        "exif_embedded": True,
        "json_sidecar": None,
        "original_size": png_path.stat().st_size,
        "converted_size": 0,
        "message": "",
    }

    # --- Read metadata ---
    metadata = read_png_metadata(png_path)
    full_json_bytes = b""
    workflow_json_bytes = b""
    if not metadata:
        if require_metadata:
            result["status"] = "skipped"
            result["message"] = "No workflow metadata found"
            return result
        else:
            result["message"] = "No workflow metadata found — converting anyway"
            result["exif_embedded"] = False
    else:
        # Build EXIF payload: keep workflow, strip prompt/secret to save space
        exif_payload = {"workflow": metadata.get("workflow")}
        full_json_str = json.dumps(exif_payload, ensure_ascii=False)
        full_json_bytes = full_json_str.encode("utf-8")
        result["metadata_size"] = len(full_json_bytes)

        # Workflow-only for sidecar (when too large for EXIF)
        wf = metadata.get("workflow")
        if wf:
            workflow_json_str = json.dumps(wf, ensure_ascii=False)
            workflow_json_bytes = workflow_json_str.encode("utf-8")

    # --- Convert image ---
    img = Image.open(png_path)
    if img.mode in ("RGBA", "P", "LA"):
        img = img.convert("RGB")
    elif img.mode != "RGB":
        img = img.convert("RGB")

    exif_data = None
    if full_json_bytes and len(full_json_bytes) <= EXIF_SAFE_LIMIT:
        # Embed full metadata dict in EXIF (plugin expects this format)
        exif_data = img.getexif()
        exif_data[0x9286] = full_json_str
    elif workflow_json_bytes:
        # Too large for EXIF — save workflow-only as sidecar JSON
        result["exif_embedded"] = False
        sidecar_path = jpg_path.with_suffix(".json")
        result["json_sidecar"] = str(sidecar_path.name)
        with open(sidecar_path, "w", encoding="utf-8") as f:
            f.write(workflow_json_str)

    # --- Save JPG ---
    save_kwargs = {"format": "JPEG", "quality": quality}
    if exif_data is not None:
        save_kwargs["exif"] = exif_data

    img.save(str(jpg_path), **save_kwargs)
    img.close()

    result["converted_size"] = jpg_path.stat().st_size
    saved = result["original_size"] - result["converted_size"]
    pct = (saved / result["original_size"]) * 100 if result["original_size"] > 0 else 0
    result["message"] = "saved %.1f%% (%s -> %s)" % (
        pct,
        format_size(result["original_size"]),
        format_size(result["converted_size"]),
    )

    return result


def format_size(size_bytes: int) -> str:
    """Format a file size in human-readable form."""
    if size_bytes < 1024:
        return "%d B" % size_bytes
    elif size_bytes < 1024 * 1024:
        return "%.1f KB" % (size_bytes / 1024)
    else:
        return "%.2f MB" % (size_bytes / (1024 * 1024))


def scan_and_convert(
    input_dir: Path,
    quality: int,
    recursive: bool,
    delete_original: bool,
    dry_run: bool,
    logger: logging.Logger,
) -> dict:
    """
    Scan directory for PNG files with workflow metadata and convert them.

    Returns a summary dict with counts and statistics.
    """
    stats = {
        "total_pngs": 0,
        "with_metadata": 0,
        "converted": 0,
        "skipped_no_metadata": 0,
        "skipped_existing_jpg": 0,
        "errors": 0,
        "total_original_size": 0,
        "total_converted_size": 0,
        "sidecar_count": 0,
    }

    # Collect PNG files
    pattern = "**/*.png" if recursive else "*.png"
    png_files = sorted(input_dir.glob(pattern))

    if not png_files:
        logger.warning("No PNG files found in: %s", input_dir)
        return stats

    stats["total_pngs"] = len(png_files)
    logger.info("Found %d PNG(s)", len(png_files))

    for i, png_path in enumerate(png_files, 1):
        rel_path = png_path.relative_to(input_dir)
        jpg_path = png_path.with_suffix(".jpg")

        # Quick check: does this PNG have workflow metadata?
        try:
            metadata = read_png_metadata(png_path)
        except Exception as e:
            logger.error("[ERR] %s - %s", rel_path, e)
            stats["errors"] += 1
            continue

        if not metadata:
            logger.debug("skip %s (no metadata)", rel_path)
            stats["skipped_no_metadata"] += 1
            continue

        stats["with_metadata"] += 1

        # Check if JPG already exists
        if jpg_path.exists():
            logger.info("[skip] %s (jpg already exists)", rel_path)
            stats["skipped_existing_jpg"] += 1
            continue

        if dry_run:
            json_str = json.dumps(metadata, ensure_ascii=False)
            meta_size = len(json_str.encode("utf-8"))
            note = "exif" if meta_size <= EXIF_SAFE_LIMIT else "sidecar json"
            logger.info("[dry] %s (%d bytes meta, %s)", rel_path, meta_size, note)
            continue

        # Convert
        try:
            result = convert_png_to_jpg(png_path, jpg_path, quality, logger)

            if result["status"] == "converted":
                stats["converted"] += 1
                stats["total_original_size"] += result["original_size"]
                stats["total_converted_size"] += result["converted_size"]
                if result["json_sidecar"]:
                    stats["sidecar_count"] += 1
                    logger.info("[ok] %s - %s + sidecar %s",
                                rel_path, result["message"], result["json_sidecar"])
                else:
                    logger.info("[ok] %s - %s", rel_path, result["message"])

                if delete_original:
                    try:
                        png_path.unlink()
                    except OSError as e:
                        logger.warning("[warn] failed to delete %s: %s", rel_path, e)

            elif result["status"] == "skipped":
                stats["skipped_no_metadata"] += 1

        except Exception as e:
            logger.error("[ERR] %s - %s", rel_path, e, exc_info=True)
            stats["errors"] += 1
            if jpg_path.exists():
                try:
                    jpg_path.unlink()
                except OSError:
                    pass

    return stats


def main():
    parser = argparse.ArgumentParser(
        description="Convert ComfyUI PNG files (with workflow metadata) to JPG format.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s "D:/tools/comfyui/ComfyUI/output"
  %(prog)s --recursive --quality 90 "D:/tools/comfyui/ComfyUI/output"
  %(prog)s --dry-run --recursive "D:/tools/comfyui/ComfyUI/output"
        """,
    )
    parser.add_argument(
        "input_dir",
        nargs="?",
        default=DEFAULT_INPUT_DIR,
        help="Directory containing PNG files (default: %(default)s)",
    )
    parser.add_argument(
        "-q", "--quality",
        type=int,
        default=DEFAULT_QUALITY,
        help="JPEG quality 1-100 (default: %(default)s)",
    )
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        default=DEFAULT_RECURSIVE,
        help="Recursively scan subdirectories",
    )
    parser.add_argument(
        "--delete-original",
        action="store_true",
        default=DEFAULT_DELETE_ORIGINAL,
        help="Delete original PNG after successful conversion (use with caution!)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=DEFAULT_DRY_RUN,
        help="Preview conversions without making changes",
    )
    parser.add_argument(
        "-o", "--output-log",
        type=str,
        default=None,
        help="Log file path (default: convert_YYYYMMDD_HHMMSS.log in input dir)",
    )

    args = parser.parse_args()

    input_dir = Path(args.input_dir).resolve()
    if not input_dir.is_dir():
        print("Error: Directory not found: %s" % input_dir)
        sys.exit(1)

    # Setup logging
    if args.output_log:
        log_file = Path(args.output_log).resolve()
    else:
        log_file = input_dir / ("convert_%s.log" % datetime.now().strftime("%Y%m%d_%H%M%S"))

    logger = setup_logging(log_file)

    # Print header
    logger.info("png2jpg - quality=%d, recursive=%s, dir=%s", args.quality, args.recursive, input_dir)
    if args.dry_run:
        logger.info("(dry run mode)")
    if args.delete_original:
        logger.warning("!! delete-original enabled !!")

    # Run conversion
    stats = scan_and_convert(
        input_dir=input_dir,
        quality=args.quality,
        recursive=args.recursive,
        delete_original=args.delete_original,
        dry_run=args.dry_run,
        logger=logger,
    )

    # Print summary
    logger.info("")
    if args.dry_run:
        logger.info("Done. %d PNG(s) with metadata (dry run, nothing changed)", stats["with_metadata"])
    else:
        parts = ["converted=%d" % stats["converted"]]
        if stats["skipped_existing_jpg"]:
            parts.append("skipped=%d" % stats["skipped_existing_jpg"])
        if stats["sidecar_count"]:
            parts.append("sidecar=%d" % stats["sidecar_count"])
        if stats["total_original_size"] > 0:
            total_saved = stats["total_original_size"] - stats["total_converted_size"]
            pct = (total_saved / stats["total_original_size"]) * 100
            parts.append("saved %s (%.0f%%)" % (format_size(total_saved), pct))
        logger.info("Done. %s", ", ".join(parts))

    if stats["skipped_no_metadata"]:
        logger.info("  %d PNG(s) skipped (no workflow metadata)", stats["skipped_no_metadata"])
    if stats["errors"]:
        logger.info("  %d error(s)", stats["errors"])

    # Return non-zero exit code if there were errors
    if stats["errors"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
