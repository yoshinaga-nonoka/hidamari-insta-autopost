#!/usr/bin/env python3
"""queue/ にある投稿予定のうち、時刻が来たものを Instagram Graph API で公開する。

GitHub Actions から15分ごとに実行される。必要な環境変数（GitHub Secrets）:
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

GRAPH = f"https://graph.facebook.com/{os.environ.get('GRAPH_VERSION', 'v23.0')}"
JST = dt.timezone(dt.timedelta(hours=9))


def api(method, path, **params):
    params["access_token"] = os.environ["IG_ACCESS_TOKEN"]
    data = urllib.parse.urlencode(params).encode()
    url = f"{GRAPH}/{path}"
    if method == "GET":
        req = urllib.request.Request(f"{url}?{data.decode()}")
    else:
        req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"Graph API {e.code}: {body}") from None


def image_url(rel_path):
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://raw.githubusercontent.com/{repo}/main/{rel_path}"


def publish(item):
    ig = os.environ["IG_USER_ID"]
    created = api("POST", f"{ig}/media", image_url=image_url(item["image"]), caption=item["caption"])
    container = created["id"]
    for _ in range(30):  # 最大およそ5分待つ
        status = api("GET", container, fields="status_code").get("status_code")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"コンテナの状態が {status} になりました")
        time.sleep(10)
    else:
        raise RuntimeError("画像の準備が5分以内に終わりませんでした")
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
        label = f"{when:%m/%d %H:%M}「{item.get('title', item['id'])}」"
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
        POSTED.joinpath(f.name).write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
        f.unlink()
        alert(f"✅ {label} を投稿しました。\n{permalink}")
        done += 1
        print(f"POSTED {f.name} {permalink}")
    print(f"published {done} item(s)")


if __name__ == "__main__":
    main()
