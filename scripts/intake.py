"""Discord に届いた写真・動画を受け取り、暗号化して保存する。

写真は撮影場所などの情報を消し、長い辺 2160px までの JPEG にそろえる（iPhone の HEIC も開ける）。
"""
import io
import sys
import urllib.parse
import urllib.request

import draftbox

HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
LIMIT = 60_000_000
SIDE = 2160
SOURCE_SIDE = 1800  # チャンネルからまとめて取り込む写真は枚数が多いので小さめに


def download(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise ValueError("Discord の添付ではありません")
    req = urllib.request.Request(url, headers={"User-Agent": "hidamari-insta-autopost"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("大きすぎます")
    return data


def to_jpeg(data, side=SIDE):
    import pillow_heif
    from PIL import Image, ImageOps
    pillow_heif.register_heif_opener()
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    img.thumbnail((side, side), Image.LANCZOS)
    img.info.clear()
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92, optimize=True)
    return out.getvalue()


def store(attachment, folder, stem, key, side=SIDE):
    """保存したファイル名を返す。写真・動画でないか、開けなければ None。"""
    for ext in ("jpg", "mp4"):
        if (folder / f"{stem}.{ext}.enc").exists():
            return f"{stem}.{ext}.enc"
    try:
        data = download(attachment["url"])
        video = data[4:8] == b"ftyp" and (attachment.get("content_type") or "").startswith("video/")
        data, ext = (data, "mp4") if video else (to_jpeg(data, side), "jpg")
    except Exception as e:  # noqa: BLE001  開けない添付が1つあっても、ほかの素材は受け取る
        print(f"添付を開けません ({type(e).__name__})", file=sys.stderr)
        return None
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{stem}.{ext}.enc"
    (folder / name).write_bytes(draftbox.seal_photo(data, key))
    return name
