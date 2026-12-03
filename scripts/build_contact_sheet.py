import argparse
import os
import sys
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TILE_SIZE = 256
PADDING = 16
LABEL_HEIGHT = 32
BG_COLOR = (255, 0, 255, 255)
LABEL_BG_OK = (24, 24, 28, 255)
LABEL_BG_WARN = (190, 0, 0, 255)
TEXT_COLOR_OK = (255, 255, 255, 255)
TEXT_COLOR_WARN = (255, 255, 0, 255)
BORDER_WARN = (255, 255, 0, 255)
BORDER_OK = (40, 40, 40, 255)


def load_font(size: int = 13) -> ImageFont.ImageFont:
    for font_name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(font_name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "..."
    trimmed = text
    while trimmed and draw.textlength(trimmed + ellipsis, font=font) > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + ellipsis) if trimmed else ellipsis


def collect_png_files(input_dir: str) -> List[str]:
    entries = []
    for name in sorted(os.listdir(input_dir), key=lambda s: s.lower()):
        full_path = os.path.join(input_dir, name)
        if os.path.isfile(full_path) and name.lower().endswith(".png"):
            entries.append(full_path)
    return entries


def build_contact_sheet(
    input_dir: str,
    output_path: Optional[str] = None,
    columns: int = 8,
) -> Tuple[str, int, List[str]]:
    resolved_dir = os.path.abspath(input_dir)
    if not os.path.isdir(resolved_dir):
        raise FileNotFoundError(f"Directory not found: {resolved_dir}")

    png_files = collect_png_files(resolved_dir)
    if not png_files:
        raise ValueError(f"No PNG files found in {resolved_dir}")

    dir_name = os.path.basename(os.path.normpath(resolved_dir)) or "sheet"
    if output_path is None:
        output_path = os.path.join(BASE_DIR, "tmp", f"contact_sheet_{dir_name}.png")
    else:
        output_path = os.path.abspath(output_path)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    cols = max(1, min(columns, len(png_files)))
    rows = (len(png_files) + cols - 1) // cols

    cell_w = TILE_SIZE
    cell_h = TILE_SIZE + LABEL_HEIGHT
    sheet_w = PADDING + cols * (cell_w + PADDING)
    sheet_h = PADDING + rows * (cell_h + PADDING)

    sheet = Image.new("RGBA", (sheet_w, sheet_h), BG_COLOR)
    draw = ImageDraw.Draw(sheet)
    font = load_font(13)
    warnings: List[str] = []

    for idx, file_path in enumerate(png_files):
        filename = os.path.basename(file_path)
        col = idx % cols
        row = idx // cols
        x = PADDING + col * (cell_w + PADDING)
        y = PADDING + row * (cell_h + PADDING)

        is_valid = True
        warn_reason = ""
        tile_img: Optional[Image.Image] = None

        try:
            with Image.open(file_path) as opened:
                orig_size = opened.size
                orig_mode = opened.mode
                if orig_size != (TILE_SIZE, TILE_SIZE) or orig_mode != "RGBA":
                    is_valid = False
                    warn_reason = f"size={orig_size[0]}x{orig_size[1]}, mode={orig_mode}"
                rgba_img = opened.convert("RGBA")
                if rgba_img.size != (TILE_SIZE, TILE_SIZE):
                    tile_img = ImageOps.contain(rgba_img, (TILE_SIZE, TILE_SIZE), Image.Resampling.LANCZOS)
                else:
                    tile_img = rgba_img.copy()
        except Exception as err:
            is_valid = False
            warn_reason = f"unreadable ({err})"

        if not is_valid:
            msg = f"WARNING: {filename}: {warn_reason} (expected {TILE_SIZE}x{TILE_SIZE} RGBA)"
            warnings.append(msg)
            print(msg, file=sys.stderr)

        if tile_img is not None:
            paste_x = x + (TILE_SIZE - tile_img.width) // 2
            paste_y = y + (TILE_SIZE - tile_img.height) // 2
            sheet.alpha_composite(tile_img, dest=(paste_x, paste_y))

        border_color = BORDER_WARN if not is_valid else BORDER_OK
        border_width = 4 if not is_valid else 1
        draw.rectangle(
            [x, y, x + TILE_SIZE - 1, y + TILE_SIZE - 1],
            outline=border_color,
            width=border_width,
        )

        label_y = y + TILE_SIZE
        label_bg = LABEL_BG_WARN if not is_valid else LABEL_BG_OK
        label_fg = TEXT_COLOR_WARN if not is_valid else TEXT_COLOR_OK
        draw.rectangle([x, label_y, x + TILE_SIZE - 1, label_y + LABEL_HEIGHT - 1], fill=label_bg)

        label_text = fit_text(draw, filename, font, TILE_SIZE - 10)
        bbox = draw.textbbox((0, 0), label_text, font=font)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]
        text_x = x + (TILE_SIZE - text_w) // 2
        text_y = label_y + (LABEL_HEIGHT - text_h) // 2 - bbox[1]
        draw.text((text_x, text_y), label_text, fill=label_fg, font=font)

    sheet.save(output_path, format="PNG")
    return output_path, len(png_files), warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a contact sheet from PNG icons.")
    parser.add_argument("input_dir", help="Path to directory containing PNG icons")
    parser.add_argument("--output", "-o", default=None, help="Output PNG path")
    parser.add_argument("--columns", "-c", type=int, default=8, help="Number of columns")
    args = parser.parse_args()

    out_path, total, warnings = build_contact_sheet(
        args.input_dir,
        output_path=args.output,
        columns=args.columns,
    )
    print(f"Saved contact sheet: {out_path} ({total} icons, {len(warnings)} warnings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
