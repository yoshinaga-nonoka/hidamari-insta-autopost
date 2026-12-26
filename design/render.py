#!/usr/bin/env python3
"""HTML を JPEG にする。フィードは 1080×1350（縦4:5）、ストーリー・リールのカバーは 1080×1920（縦9:16）。

使い方: python3 design/render.py <入力.html> <出力.jpg>
サイズは HTML の <meta name="canvas" content="1080x1920"> で決まる（なければ 1080×1350）。
Chrome（google-chrome / chromium）と Pillow が必要。Web フォントの読み込みを待ってから撮影する。
"""
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

from PIL import Image

FEED = (1080, 1350)


def canvas_size(html):
    m = re.search(r'<meta name="canvas" content="(\d+)x(\d+)"', html)
    return (int(m.group(1)), int(m.group(2))) if m else FEED


def chrome():
    for name in ("google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return name
    sys.exit("Chrome が見つかりません")


def main(src, dst):
    src = pathlib.Path(src).resolve()
    W, H = canvas_size(src.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        png = pathlib.Path(tmp) / "shot.png"
        subprocess.run([chrome(), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size={W},{H}", "--virtual-time-budget=8000",
                        "--allow-file-access-from-files", f"--screenshot={png}", src.as_uri()],
                       check=True, capture_output=True, timeout=120)
        img = Image.open(png).convert("RGB")
        if img.size != (W, H):
            img = img.resize((W, H))
        img.save(dst, "JPEG", quality=90, optimize=True, progressive=True)
    print(f"wrote {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
