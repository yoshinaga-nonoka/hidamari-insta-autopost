"""Instagram Graph API で投稿を公開する部品。scripts/bot.py が、✅ を確かめたあとに呼ぶ。

単独では実行しない（承認を通らずに投稿する道を作らないため）。投稿形式ごとの公開のしかた:
  feed   フィード投稿。"images" が1枚なら画像1枚、2〜10枚ならカルーセル（1枚目の比率 4:5 にそろう）
  story  ストーリー。"images" の1枚（1080×1920）か "video"（60秒まで）。キャプションは付かない
  reel   リール。"video"（必須）、"cover"（任意のカバー画像）、"share_to_feed"（既定 true）
画像は公開URL（raw.githubusercontent.com）で渡し、動画は rupload.facebook.com に直接アップロードする。

必要な環境変数（GitHub Secrets）:
  IG_USER_ID       Instagram ビジネスアカウントのユーザーID
  IG_ACCESS_TOKEN  Facebook ログインで取得した長期ページアクセストークン
  GITHUB_REPOSITORY  Actions が自動で設定（owner/repo）
任意: GRAPH_VERSION（既定 v23.0）
"""
import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent

GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{GRAPH_VERSION}"
PUBLIC_REF = "main"
FORMAT_NAMES = {"feed": "フィード", "story": "ストーリー", "reel": "リール"}


class Rejected(RuntimeError):
    """Graph API がはっきり断った（4xx）。投稿されていないと分かる失敗。"""


def _send(req):
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        kind = Rejected if 400 <= e.code < 500 else RuntimeError
        raise kind(f"Graph API {e.code}: {body}") from None


def api(method, path, **params):
    params = {k: v for k, v in params.items() if v is not None}
    params["access_token"] = os.environ["IG_ACCESS_TOKEN"]
    data = urllib.parse.urlencode(params).encode()
    url = f"{GRAPH}/{path}"
    if method == "GET":
        return _send(urllib.request.Request(f"{url}?{data.decode()}"))
    return _send(urllib.request.Request(url, data=data, method=method))


def upload_video(container, rel_path, upload_uri=None):
    """動画ファイルを rupload.facebook.com に送る（コンテナは upload_type=resumable で作ったもの）。"""
    body = (ROOT / rel_path).read_bytes()
    req = urllib.request.Request(upload_uri or f"{RUPLOAD}/{container}", data=body, method="POST", headers={
        "Authorization": f"OAuth {os.environ['IG_ACCESS_TOKEN']}",
        "offset": "0",
        "file_size": str(len(body)),
    })
    res = _send(req)
    if not res.get("success"):
        raise RuntimeError(f"動画のアップロードに失敗しました: {res}")


def public_url(rel_path):
    # PUBLIC_REF は画像を置いたコミット。main だと反映が遅れて古い画像になることがある
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://raw.githubusercontent.com/{repo}/{PUBLIC_REF}/{rel_path}"


def wait_ready(container, video=False):
    # 画像はおよそ5分、動画はおよそ15分まで待つ
    tries, interval = (60, 15) if video else (30, 10)
    for _ in range(tries):
        status = api("GET", container, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            detail = api("GET", container, fields="status").get("status", "")
            raise RuntimeError(f"コンテナの状態が {status} になりました {detail}".strip())
        time.sleep(interval)
    raise RuntimeError(f"{'動画' if video else '画像'}の準備が時間内に終わりませんでした")


def video_container(ig, rel_path, **params):
    created = api("POST", f"{ig}/media", upload_type="resumable", **params)
    upload_video(created["id"], rel_path, created.get("uri"))
    wait_ready(created["id"], video=True)
    return created["id"]


def build_container(item):
    """投稿形式に合わせてコンテナを作り、公開できる状態になったコンテナIDを返す。"""
    ig = os.environ["IG_USER_ID"]
    fmt = item.get("format", "feed")
    images = item.get("images") or []
    caption = item.get("caption")

    if fmt == "feed":
        if not images:
            raise RuntimeError("フィード投稿に画像がありません")
        if len(images) > 10:
            raise RuntimeError("カルーセルは10枚までです")
        if len(images) == 1:
            c = api("POST", f"{ig}/media", image_url=public_url(images[0]), caption=caption)["id"]
            wait_ready(c)
            return c
        children = []
        for img in images:
            c = api("POST", f"{ig}/media", image_url=public_url(img), is_carousel_item="true")["id"]
            wait_ready(c)
            children.append(c)
        c = api("POST", f"{ig}/media", media_type="CAROUSEL", children=",".join(children), caption=caption)["id"]
        wait_ready(c)
        return c

    if fmt == "story":
        if item.get("video"):
            return video_container(ig, item["video"], media_type="STORIES")
        if not images:
            raise RuntimeError("ストーリーに画像も動画もありません")
        c = api("POST", f"{ig}/media", media_type="STORIES", image_url=public_url(images[0]))["id"]
        wait_ready(c)
        return c

    if fmt == "reel":
        if not item.get("video"):
            raise RuntimeError("リールに動画がありません")
        return video_container(
            ig, item["video"], media_type="REELS", caption=caption,
            share_to_feed="true" if item.get("share_to_feed", True) else "false",
            cover_url=public_url(item["cover"]) if item.get("cover") else None,
        )

    raise RuntimeError(f"投稿形式 {fmt!r} は使えません（feed / story / reel）")


def publish_container(container):
    """公開する。ここから先は、失敗しても投稿済みかもしれないので、同じ投稿を自動でやり直さない。"""
    return api("POST", f"{os.environ['IG_USER_ID']}/media_publish", creation_id=container)["id"]


def permalink(media_id):
    try:
        return api("GET", media_id, fields="permalink").get("permalink", "")
    except Exception:  # noqa: BLE001  投稿はできているので、リンクが取れなくても失敗にしない
        return ""
