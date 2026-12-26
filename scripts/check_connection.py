#!/usr/bin/env python3
"""Instagram への接続を、何も投稿せずに確かめる。

読むだけの API を 3 つ呼び、結果をログに出す（トークンは出さない）。
  1. アカウント名（IG_USER_ID が正しいか）
  2. トークンの種類・権限・期限（debug_token）
  3. 投稿枠の残り（content_publishing_limit。投稿権限がないと失敗する）
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

GRAPH = f"https://graph.facebook.com/{os.environ.get('GRAPH_VERSION', 'v23.0')}"
TOKEN = os.environ.get("IG_ACCESS_TOKEN", "").strip()
IG_USER_ID = os.environ.get("IG_USER_ID", "").strip()
JST = timezone(timedelta(hours=9))


def clean(text):
    return str(text).replace(TOKEN, "***") if TOKEN else str(text)


def get(path, **params):
    params.setdefault("access_token", TOKEN)
    url = f"{GRAPH}/{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r), None
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error", {})
            return None, f"HTTP {e.code}: {err.get('message', '')} (code {err.get('code')})"
        except Exception:
            return None, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__


def when(ts):
    if not ts:
        return "期限なし"
    return datetime.fromtimestamp(ts, JST).strftime("%Y-%m-%d %H:%M JST")


def main():
    ok = True
    if not TOKEN or not IG_USER_ID:
        print(f"NG  Secrets: IG_ACCESS_TOKEN={'あり' if TOKEN else 'なし'} / IG_USER_ID={'あり' if IG_USER_ID else 'なし'}")
        return 1
    print("OK  Secrets: IG_ACCESS_TOKEN と IG_USER_ID が設定されています")

    data, err = get(IG_USER_ID, fields="username,name")
    if err:
        ok = False
        print(clean(f"NG  アカウント: {err}"))
    else:
        print(f"OK  アカウント: @{data.get('username')} ({data.get('name', '')})")

    data, err = get("debug_token", input_token=TOKEN)
    if err:
        ok = False
        print(clean(f"NG  トークン情報: {err}"))
    else:
        d = data.get("data", {})
        scopes = d.get("scopes", [])
        print(f"{'OK' if d.get('is_valid') else 'NG'}  トークン: 有効={d.get('is_valid')} 種類={d.get('type')}")
        print(f"    期限: {when(d.get('expires_at'))} / データアクセス期限: {when(d.get('data_access_expires_at'))}")
        print(f"    権限: {', '.join(scopes)}")
        need = ["instagram_basic", "instagram_content_publish", "pages_read_engagement"]
        missing = [s for s in need if s not in scopes]
        if missing:
            ok = False
            print(f"NG  足りない権限: {', '.join(missing)}")
        if not d.get("is_valid"):
            ok = False

    data, err = get(f"{IG_USER_ID}/content_publishing_limit", fields="quota_usage,config")
    if err:
        ok = False
        print(clean(f"NG  投稿枠: {err}"))
    else:
        row = (data.get("data") or [{}])[0]
        total = (row.get("config") or {}).get("quota_total")
        print(f"OK  投稿枠: 直近24時間の投稿 {row.get('quota_usage')} / {total}")

    print("結果: すべてOK" if ok else "結果: NGあり")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
