#!/usr/bin/env python3
"""notify/pending/ のメッセージを Discord の Webhook に送り、送れたものを notify/sent/ に移す。

必要な環境変数（GitHub Secrets）: DISCORD_WEBHOOK_URL
メッセージの形式: {"content": "本文"} の .json か、scripts/draft.py notice で暗号化した .enc
（公開リポジトリに残るので、投稿前の内容や担当者名を含むものは .enc にする）。2000文字を超える分は分割して送る。
"""
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PENDING = ROOT / "notify" / "pending"
SENT = ROOT / "notify" / "sent"


def chunks(text, size=1900):
    while text:
        if len(text) <= size:
            yield text
            return
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > 0 else size
        yield text[:cut]
        text = text[cut:].lstrip("\n")


def send(url, content):
    for part in chunks(content):
        body = json.dumps({"content": part, "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "hidamari-insta-autopost"})
        try:
            urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as e:
            if e.code == 429:  # レート制限: 少し待って1回だけやり直す
                time.sleep(float(json.loads(e.read() or b"{}").get("retry_after", 2)))
                urllib.request.urlopen(req, timeout=30).read()
            else:
                raise
        time.sleep(1)


def main():
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        print("DISCORD_WEBHOOK_URL が未設定のため送信をスキップします", file=sys.stderr)
        return
    SENT.mkdir(parents=True, exist_ok=True)
    for f in sorted([*PENDING.glob("*.json"), *PENDING.glob("*.enc")]):
        if f.suffix == ".enc":
            token = os.environ.get("DISCORD_BOT_TOKEN")
            if not token:
                continue
            import draftbox
            content = draftbox.unseal_text(f.read_bytes(), token.strip())
        else:
            content = json.loads(f.read_text(encoding="utf-8"))["content"]
        send(url, content)
        f.rename(SENT / f.name)
        print(f"sent {f.name}")


if __name__ == "__main__":
    main()
