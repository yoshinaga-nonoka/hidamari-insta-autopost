#!/usr/bin/env python3
"""queue/ にある投稿予定のうち、時刻が来たものを Instagram Graph API で公開する。

GitHub Actions から15分ごとに実行される。投稿形式（queue の "format"）ごとに次のように公開する。
  feed   フィード投稿。"images" が1枚なら画像1枚、2〜10枚ならカルーセル（1枚目の比率 4:5 にそろう）
  story  ストーリー。"images" の1枚（1080×1920）か "video"（60秒まで）。キャプションは付かない
  reel   リール。"video"（必須）、"cover"（任意のカバー画像）、"share_to_feed"（既定 true）
画像は公開URL（raw.githubusercontent.com）で渡し、動画はリポジトリのファイルを
rupload.facebook.com に直接アップロードする（resumable upload）。公開できた動画はリポジトリから消す。

必要な環境変数（GitHub Secrets）:
  IG_USER_ID       Instagram ビジネスアカウントのユーザーID
  IG_ACCESS_TOKEN  Facebook ログインで取得した長期ページアクセストークン
  GITHUB_REPOSITORY  Actions が自動で設定（owner/repo）
任意:
  GRAPH_VERSION    既定 v23.0
  STALE_HOURS      予定時刻をこの時間以上過ぎた投稿は公開せず failed/ に回す（既定 6）
"""
import datetime as dt
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
QUEUE = ROOT / "queue"
POSTED = ROOT / "posted"
FAILED = ROOT / "failed"
NOTIFY = ROOT / "notify" / "pending"

GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
RUPLOAD = f"https://rupload.facebook.com/ig-api-upload/{GRAPH_VERSION}"
JST = dt.timezone(dt.timedelta(hours=9))
FORMAT_NAMES = {"feed": "フィード", "story": "ストーリー", "reel": "リール"}


def _send(req):
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Graph API {e.code}: {body}") from None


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
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://raw.githubusercontent.com/{repo}/main/{rel_path}"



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


def images_of(item):
    # 以前の queue（"image" が1枚だけ）もそのまま読めるようにする
    return item.get("images") or ([item["image"]] if item.get("image") else [])


def build_container(item):
    """投稿形式に合わせてコンテナを作り、公開できる状態になったコンテナIDを返す。"""
    ig = os.environ["IG_USER_ID"]
    fmt = item.get("format", "feed")
    images = images_of(item)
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


def publish(item):
    ig = os.environ["IG_USER_ID"]
    container = build_container(item)
    media = api("POST", f"{ig}/media_publish", creation_id=container)
    info = api("GET", media["id"], fields="permalink")
    return media["id"], info.get("permalink", "")


def alert(text):
    NOTIFY.mkdir(parents=True, exist_ok=True)
    name = dt.datetime.now(JST).strftime("%Y%m%d-%H%M%S-%f") + "-alert.json"
    (NOTIFY / name).write_text(json.dumps({"content": text}, ensure_ascii=False), encoding="utf-8")


def main():
    now = dt.datetime.now(JST)
    stale = dt.timedelta(hours=float(os.environ.get("STALE_HOURS", "6")))
    done = 0
    for f in sorted(QUEUE.glob("*.json")):
        item = json.loads(f.read_text(encoding="utf-8"))
        when = dt.datetime.fromisoformat(item["publish_at"])
        if when.tzinfo is None:
            when = when.replace(tzinfo=JST)
        if when > now:
            continue
        fmt = FORMAT_NAMES.get(item.get("format", "feed"), item.get("format"))
        label = f"{when:%m/%d %H:%M} {fmt}「{item.get('title', item['id'])}」"
        if now - when > stale:
            item["error"] = f"予定時刻を{stale}以上過ぎていたため公開しませんでした"
            FAILED.joinpath(f.name).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
            f.unlink()
            alert(f"⚠️ {label} は予定時刻を大きく過ぎたため公開を止めました。必要なら台帳の日時を直してください。")
            continue
        try:
            media_id, permalink = publish(item)
        except Exception as e:  # noqa: BLE001
            item["error"] = str(e)
            item["failed_at"] = now.isoformat()
            FAILED.joinpath(f.name).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
            f.unlink()
            alert(f"❌ {label} の投稿に失敗しました。\n```{str(e)[:1500]}```")
            print(f"FAILED {f.name}: {e}", file=sys.stderr)
            continue
        item.update(media_id=media_id, permalink=permalink, posted_at=dt.datetime.now(JST).isoformat())
        if item.get("video"):  # 公開できた動画はリポジトリを軽く保つために消す（履歴には残る）
            ROOT.joinpath(item["video"]).unlink(missing_ok=True)
        POSTED.joinpath(f.name).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
        f.unlink()
        alert(f"✅ {label} を投稿しました。\n{permalink}")
        done += 1
        print(f"POSTED {f.name} {permalink}")
    print(f"published {done} item(s)")


if __name__ == "__main__":
    main()
