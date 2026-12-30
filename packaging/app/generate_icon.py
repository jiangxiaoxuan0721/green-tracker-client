#!/usr/bin/env python3
"""生成 GTClient 跨平台应用图标（gtclient.png / gtclient.ico / macOS iconset）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def _render_icon(size: int = 512) -> Image.Image:
    scale = 2
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角矩形深青绿背景
    pad = int(s * 0.06)
    radius = int(s * 0.22)
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        fill=(18, 40, 52, 255),
    )

    # 渐变外框高光
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        outline=(94, 196, 212, 220),
        width=int(s * 0.024),
    )

    # 中心叶片轮廓
    cx, cy = s * 0.5, s * 0.51
    leaf_pts = [
        (cx - s * 0.22, cy + s * 0.16),
        (cx - s * 0.18, cy - s * 0.12),
        (cx + s * 0.18, cy - s * 0.22),
        (cx + s * 0.22, cy + s * 0.06),
        (cx + s * 0.02, cy + s * 0.22),
    ]
    draw.polygon(leaf_pts, fill=(46, 155, 106, 255))

    # 青色信号弧 / 叶脉
    draw.line(
        [(cx - s * 0.19, cy + s * 0.15), (cx + s * 0.14, cy - s * 0.15)],
        fill=(237, 244, 248, 255),
        width=int(s * 0.036),
    )
    dot_r = int(s * 0.055)
    dx, dy = cx + s * 0.15, cy - s * 0.16
    draw.ellipse(
        [dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r],
        fill=(94, 196, 212, 255),
    )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_icons(out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    master = _render_icon(512)

    png_path = out_dir / "gtclient.png"
    master.save(png_path, format="PNG")

    ico_path = out_dir / "gtclient.ico"
    ico_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ico_path, format="ICO", sizes=ico_sizes)

    outputs = {"png": png_path, "ico": ico_path}

    iconset_dir = out_dir / "gtclient.iconset"
    iconset_dir.mkdir(parents=True, exist_ok=True)
    for base in (16, 32, 128, 256, 512):
        master.resize((base, base), Image.Resampling.LANCZOS).save(
            iconset_dir / f"icon_{base}x{base}.png", format="PNG"
        )
        if base <= 256:
            retina = base * 2
            master.resize((retina, retina), Image.Resampling.LANCZOS).save(
                iconset_dir / f"icon_{base}x{base}@2x.png", format="PNG"
            )

    if sys.platform == "darwin":
        icns_path = out_dir / "gtclient.icns"
        try:
            subprocess.run(
                ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
                check=True,
                capture_output=True,
            )
            outputs["icns"] = icns_path
        except Exception:
            pass

    return outputs


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    target = Path(args[0]) if args else Path(__file__).resolve().parent / "assets"
    outputs = generate_icons(target)
    for kind, path in outputs.items():
        print(f"{kind}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
