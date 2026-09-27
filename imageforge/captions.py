"""Caption burn-in — early deliverable of video-forge's overlay duty.

Burns each scene's caption onto its generated image (lower third, wrapped,
handwritten-style font with a paper-cream halo) producing a complete
images/captioned/ sequence. Images without captions are copied through
unchanged so the captioned directory is always the full story in order.

This does not replace video-forge's timed overlays later — the clean images
and caption text still travel separately in the image package; this step just
makes viewable captioned stills available now. Requires Pillow (see .venv).
"""

import json
import re
import shutil
from pathlib import Path

from .errors import Issue, PackageInvalid, BLOCKER

CAPTIONED_DIR = "images/captioned"
INK = (43, 39, 35)          # velvet ink
HALO = (239, 232, 216)      # paper cream

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
    "/System/Library/Fonts/Supplemental/Chalkboard.ttc",
    "/System/Library/Fonts/Supplemental/Comic Sans MS.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
TAMIL_FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Tamil MN.ttc",
    "/System/Library/Fonts/Supplemental/Tamil Sangam MN.ttc",
]
_TAMIL = re.compile(r"[஀-௿]")


def _pick_font_path(caption, override=None):
    if override:
        return override
    candidates = TAMIL_FONT_CANDIDATES + FONT_CANDIDATES if _TAMIL.search(caption) \
        else FONT_CANDIDATES
    for c in candidates:
        if Path(c).exists():
            return c
    return None


def _wrap(draw, text, font, max_width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=font) > max_width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def burn(project_dir, font_override=None):
    """Returns (output_dir, captioned_count, warnings)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        raise PackageInvalid([Issue("pillow-missing", BLOCKER,
                                    "Pillow is required: run with image-forge/.venv/bin/python "
                                    "(create via: python3 -m venv .venv && .venv/bin/pip install Pillow)")])
    project_dir = Path(project_dir)
    pkg_path = project_dir / "reports" / "image-package.json"
    if not pkg_path.exists():
        raise PackageInvalid([Issue("no-image-package", BLOCKER,
                                    "reports/image-package.json not found — run/ingest images first")])
    package = json.loads(pkg_path.read_text())
    out_dir = project_dir / CAPTIONED_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    warnings, captioned = [], 0
    for rec in package["images"]:
        src = project_dir / rec["file"]
        dest = out_dir / f"{rec['scene_id']}.png"
        caption = rec["caption"].strip()
        if not caption:
            shutil.copyfile(src, dest)
            rec["captioned_file"] = f"{CAPTIONED_DIR}/{dest.name}"
            continue

        img = Image.open(src).convert("RGB")
        draw = ImageDraw.Draw(img)
        width, height = img.size
        font_path = _pick_font_path(caption, font_override)
        if not font_path:
            warnings.append(f"{rec['scene_id']}: no suitable font found, used Pillow default")
        if _TAMIL.search(caption):
            from PIL import features
            if not features.check("raqm"):
                warnings.append(f"{rec['scene_id']}: Tamil text without raqm shaping — "
                                "verify the rendered caption reads correctly")

        # shrink to fit: the caption block may use at most ~30% of the height
        size = max(12, width // 14)
        while True:
            font = (ImageFont.truetype(font_path, size) if font_path
                    else ImageFont.load_default(size))
            lines = _wrap(draw, caption, font, int(width * 0.86))
            line_h = int(size * 1.3)
            if line_h * len(lines) <= height * 0.30 or size <= 12:
                break
            size = max(12, int(size * 0.9))
        if line_h * len(lines) > height * 0.30:
            warnings.append(f"{rec['scene_id']}: caption very long — overflows the lower third even at minimum size")
        block_h = line_h * len(lines)
        y = int(height * 0.94) - block_h   # block floats in the lower third
        stroke = max(2, size // 10)
        for line in lines:
            w = draw.textlength(line, font=font)
            draw.text(((width - w) / 2, y), line, font=font, fill=INK,
                      stroke_width=stroke, stroke_fill=HALO)
            y += line_h
        img.save(dest)
        rec["captioned_file"] = f"{CAPTIONED_DIR}/{dest.name}"
        captioned += 1

    package["captioned_dir"] = CAPTIONED_DIR
    pkg_path.write_text(json.dumps(package, indent=2, ensure_ascii=False) + "\n")
    return out_dir, captioned, warnings
