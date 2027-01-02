"""承認待ちの下書き（画像・キャプション・日時）を暗号化して受け渡すための共通処理。

リポジトリは公開なので、承認前の内容をそのまま置くと誰でも見られてしまう。そこで Claude は
drafts/public_key.txt の公開鍵で暗号化した drafts/<投稿ID>.enc だけをコミットし、GitHub Actions が
Secrets の DISCORD_BOT_TOKEN から作る秘密鍵で開く。Claude 自身も、一度暗号化したものは開けない。
"""
import datetime as dt
import hashlib
import hmac
import io
import json
import pathlib
import re
import zipfile

from nacl.encoding import HexEncoder
from nacl.public import PrivateKey, PublicKey, SealedBox
from nacl.secret import SecretBox

JST = dt.timezone(dt.timedelta(hours=9))
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
# Instagram に出る内容。ここが1つでも変われば、もう一度 ✅ が必要になる
CONTENT_KEYS = ("id", "format", "type", "title", "publish_at", "caption", "share_to_feed", "test")


# フィードとリールのキャプションに必ず入れるお店の紹介文（2027/1/2 ののか指定）。本文の下・ハッシュタグの上に入る
FOOTER_FILE = pathlib.Path(__file__).resolve().parent.parent / "design" / "caption-footer.txt"
HASHTAG_LINE = re.compile(r"^\s*([#＃][^\s#＃]+\s*)+$")


def footer():
    return FOOTER_FILE.read_text(encoding="utf-8").strip() if FOOTER_FILE.exists() else ""


def with_footer(caption, fmt="feed"):
    """キャプションの本文とハッシュタグのあいだに紹介文を入れる。すでに入っていれば何もしない。"""
    text = footer()
    if fmt == "story" or not caption or not text or text in caption:
        return caption
    lines = caption.rstrip().split("\n")
    cut = len(lines)
    while cut > 0 and (HASHTAG_LINE.match(lines[cut - 1]) or (not lines[cut - 1].strip() and cut < len(lines))):
        cut -= 1
    body = "\n".join(lines[:cut]).rstrip()
    tags = "\n".join(l for l in lines[cut:] if l.strip())
    return "\n\n".join(x for x in (body, text, tags) if x)


def private_key(bot_token):
    seed = hmac.new(b"hidamari-draft-box-v1", bot_token.encode(), hashlib.sha256).digest()
    return PrivateKey(seed)


def public_key_hex(bot_token):
    return private_key(bot_token).public_key.encode(HexEncoder).decode()


def media_names(meta):
    names = list(meta.get("images") or [])
    names += [meta[k] for k in ("video", "cover") if meta.get(k)]
    return names


def content_hash(meta, files):
    body = {k: meta.get(k) for k in CONTENT_KEYS}
    body["media"] = [[n, hashlib.sha256(files[n]).hexdigest()] for n in media_names(meta)]
    body["roles"] = [meta.get("images") or [], meta.get("video"), meta.get("cover")]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ledger_hash(row):
    """台帳の行の指紋。下書きを作ったあとに、人が台帳を直したかどうかを見分けるために使う。"""
    clean = {k: str(v).strip() for k, v in row.items() if str(v or "").strip()}
    return hashlib.sha256(json.dumps(clean, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def publish_time(meta):
    when = dt.datetime.fromisoformat(meta["publish_at"])
    return when if when.tzinfo else when.replace(tzinfo=JST)


def validate(meta, files):
    """投稿できない下書きを、承認に出す前にはじく。問題があれば ValueError。"""
    if not ID_RE.fullmatch(str(meta.get("id", ""))):
        raise ValueError("投稿ID は英数字とハイフンだけにしてください")
    fmt = meta.get("format")
    if fmt not in ("feed", "story", "reel"):
        raise ValueError("format は feed / story / reel のどれかにしてください")
    if not meta.get("title"):
        raise ValueError("title がありません")
    publish_time(meta)
    if meta.get("valid_hours") is not None and not 0 < float(meta["valid_hours"]) <= 24 * 14:
        raise ValueError("valid_hours は 336 までの数にしてください")
    if meta.get("approved_in") not in (None, "claude"):
        raise ValueError("approved_in に書けるのは claude だけです")
    images = meta.get("images") or []
    names = media_names(meta) + list(meta.get("sources") or [])
    if meta.get("preview"):
        names.append(meta["preview"])
    for n in names:
        if not NAME_RE.fullmatch(n) or n not in files:
            raise ValueError(f"ファイルがないか、名前が使えません: {n}")
    for n in images + ([meta["cover"]] if meta.get("cover") else []):
        if files[n][:3] != b"\xff\xd8\xff":
            raise ValueError(f"画像は JPEG にしてください: {n}")
        if len(files[n]) > 8_000_000:
            raise ValueError(f"画像は 8MB までです: {n}")
    if fmt == "feed" and not 1 <= len(images) <= 10:
        raise ValueError("フィードの画像は1〜10枚にしてください")
    if fmt == "story" and (len(images) == 1) == bool(meta.get("video")):
        raise ValueError("ストーリーは画像1枚か動画のどちらかにしてください")
    if fmt == "reel" and not meta.get("video"):
        raise ValueError("リールに動画がありません")
    if meta.get("video") and not meta.get("preview"):
        raise ValueError("動画には Discord で見るための preview が必要です")
    if meta.get("preview") and len(files[meta["preview"]]) > 9_000_000:
        raise ValueError("preview は 9MB までです")
    caption = meta.get("caption") or ""
    if fmt == "story" and caption:
        raise ValueError("ストーリーにキャプションは付けられません")
    if fmt != "story" and not caption:
        raise ValueError("caption がありません")
    if len(caption) > 2200:
        raise ValueError("キャプションは2,200文字までです")
    if len(re.findall(r"[#＃][^\s#＃]+", caption)) > 3:
        raise ValueError("ハッシュタグは3つまでです")


def seal(meta, files, pub_hex):
    meta = dict(meta, caption=with_footer(meta.get("caption"), meta.get("format")))
    validate(meta, files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("draft.json", json.dumps(meta, ensure_ascii=False))
        for name, data in files.items():
            z.writestr("files/" + name, data)
    return SealedBox(PublicKey(pub_hex.strip().encode(), HexEncoder)).encrypt(buf.getvalue())


def snowflake(when):
    """その時刻に当たる Discord のメッセージID。"""
    return (int(when.timestamp() * 1000) - 1420070400000) << 22


def validate_collect(data):
    """素材集めのお願い。Discord に送れないものを先にはじく。"""
    if not ID_RE.fullmatch(str(data.get("id", ""))) or not str(data["id"]).startswith("collect-"):
        raise ValueError("id は collect- で始めてください")
    if not data.get("title") or not 0 < len(data.get("text") or "") <= 2000:
        raise ValueError("title と、2,000文字までの text を入れてください")
    if not dt.datetime.fromisoformat(data["until"]).tzinfo:
        raise ValueError("until に +09:00 を付けてください")
    if not data.get("items") or not all(ID_RE.fullmatch(str(i.get("id", ""))) for i in data["items"]):
        raise ValueError("items に投稿IDを入れてください")
    for src in (i["source"] for i in data["items"] if i.get("source")):
        start, end = (dt.datetime.fromisoformat(src[k]) for k in ("from", "to"))
        if not str(src.get("channel", "")).isdigit() or not start.tzinfo or not end.tzinfo or start >= end:
            raise ValueError("source は channel（数字）, from, to（+09:00 付き）にしてください")


# Discord に届いた写真・動画。Claude があとで開けるように、素材集めごとの鍵で暗号化し、
# 「ファイルの場所#鍵」を Claude に渡す。この文字列は台帳だけに書き、リポジトリには書かない。

def photo_key(bot_token, collect_id):
    return hmac.new(b"hidamari-photo-v1", f"{bot_token}\n{collect_id}".encode(), hashlib.sha256).digest()


def photo_ref(collect_id, name, key):
    return f"collect/{collect_id}/{name}#{key.hex()}"


def seal_photo(data, key):
    return SecretBox(key).encrypt(data)


def unseal_photo(ref, root):
    m = re.fullmatch(r"(collect/[A-Za-z0-9-]+/[0-9]+-[0-9]+\.(?:jpg|mp4)\.enc)#([0-9a-f]{64})", ref.strip())
    if not m:
        raise ValueError("「collect/…enc#鍵」の形ではありません")
    return SecretBox(bytes.fromhex(m[2])).decrypt((root / m[1]).read_bytes())


def seal_text(text, pub_hex):
    return SealedBox(PublicKey(pub_hex.strip().encode(), HexEncoder)).encrypt(text.encode())


def unseal_text(blob, bot_token):
    return SealedBox(private_key(bot_token)).decrypt(blob).decode()


def unseal(blob, bot_token):
    with zipfile.ZipFile(io.BytesIO(SealedBox(private_key(bot_token)).decrypt(blob))) as z:
        meta = json.loads(z.read("draft.json"))
        files = {n[len("files/"):]: z.read(n) for n in z.namelist() if n.startswith("files/")}
    validate(meta, files)
    return meta, files
