#!/usr/bin/env python3
"""写真と動画を Instagram の形式に合わせて整える。

使い方:
  python3 design/media.py photo <入力> <出力.jpg> [--story]
      写真を中央で切り抜いて JPEG にする。フィード（カルーセルの2枚目以降など）は 1080×1350、
      --story を付けるとストーリー用の 1080×1920。
  python3 design/media.py video <入力> <出力.mp4> [--story]
      動画を 1080×1920（縦9:16）の MP4（H.264＋AAC、30fps、先頭に moov）に変換する。
      横や正方形の動画は中央を切り抜く。--story を付けると 60 秒で切る（ストーリーの上限）。
      変換後のファイルが 95MB を超えたら終了コード 2（GitHub に置ける1ファイルの上限が 100MB のため。
      目安としてリールはおよそ2分半まで）。
写真には Pillow、動画には ffmpeg が必要。
"""
import pathlib
import shutil
import subprocess
import sys

FEED = (1080, 1350)
STORY = (1080, 1920)
MAX_MB = 95  # GitHub の1ファイル上限 100MB に余裕を持たせる


def photo(src, dst, story):
    from PIL import Image, ImageOps
    w, h = STORY if story else FEED
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    img = ImageOps.fit(img, (w, h), Image.LANCZOS, centering=(0.5, 0.5))
    img.save(dst, "JPEG", quality=90, optimize=True, progressive=True)
    print(f"wrote {dst} ({w}x{h})")


def video(src, dst, story):
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg が見つかりません")
    w, h = STORY
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=30,format=yuv420p"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src)]
    if story:
        cmd += ["-t", "60"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "23",
            "-maxrate", "5M", "-bufsize", "10M", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "128k",
            "-movflags", "+faststart", str(dst)]
    subprocess.run(cmd, check=True)
    mb = pathlib.Path(dst).stat().st_size / 1e6
    print(f"wrote {dst} ({w}x{h}, {mb:.1f}MB)")
    if mb > MAX_MB:
        print(f"ファイルが {MAX_MB}MB を超えています。動画を短くしてください", file=sys.stderr)
        sys.exit(2)


def main(argv):
    args = [a for a in argv if a != "--story"]
    story = "--story" in argv
    if len(args) != 3 or args[0] not in ("photo", "video"):
        sys.exit(__doc__)
    (photo if args[0] == "photo" else video)(args[1], args[2], story)


if __name__ == "__main__":
    main(sys.argv[1:])
