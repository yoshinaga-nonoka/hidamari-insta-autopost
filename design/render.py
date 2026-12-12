#!/usr/bin/env python3
"""HTML を 1080×1350 の JPEG にする。

使い方: python3 design/render.py <入力.html> <出力.jpg>
Chrome（google-chrome / chromium）と Pillow が必要。Web フォントの読み込みを待ってから撮影する。
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile

from PIL import Image

W, H = 1080, 1350


def chrome():
    for name in ("google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return name
    sys.exit("Chrome が見つかりません")


def main(src, dst):
    src = pathlib.Path(src).resolve()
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
