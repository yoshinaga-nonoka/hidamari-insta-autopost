#!/usr/bin/env python3
"""Discord の Bot と Claude の呼び出しの設定を、何も送らずに確かめる。

ログは誰でも見られるので、サーバー名・チャンネル名・トークンは出さない。
"""
import datetime as dt
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

import config
import draftbox
from discord import Discord, DiscordError

NEED = {"チャンネルを見る": 10, "メッセージを送る": 11, "埋め込みリンク": 14, "ファイルを添付": 15,
        "メッセージ履歴を読む": 16, "リアクションの追加": 6, "公開スレッドの作成": 35, "スレッドでメッセージを送る": 38}
ADMIN = 1 << 3


def channel_permissions(member, roles, channel, guild_id):
    """Discord の決まりどおりに、サーバーのロールとチャンネルの上書きを順に重ねる。"""
    mine = set(member["roles"])
    perms = 0
    for r in roles:
        if r["id"] == guild_id or r["id"] in mine:
            perms |= int(r["permissions"])
    if perms & ADMIN:
        return ~0
    over = {o["id"]: o for o in channel.get("permission_overwrites") or []}
    if guild_id in over:
        perms = perms & ~int(over[guild_id]["deny"]) | int(over[guild_id]["allow"])
    deny = allow = 0
    for i in mine & over.keys():
        deny |= int(over[i]["deny"])
        allow |= int(over[i]["allow"])
    perms = perms & ~deny | allow
    me = over.get(member["user"]["id"])
    return perms & ~int(me["deny"]) | int(me["allow"]) if me else perms


def check_discord():
    token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    if not token:
        return ["DISCORD_BOT_TOKEN が登録されていません"]
    d = Discord(token)
    try:
        me = d.call("GET", "/users/@me")
    except DiscordError as e:
        return [f"DISCORD_BOT_TOKEN が使えません ({e})"]
    print("OK  Bot のトークン")
    bad = []
    flags = d.call("GET", "/applications/@me").get("flags", 0)
    print("INFO  Server Members Intent（新しく入った人を調べる）: " + ("オン" if flags & (1 << 14 | 1 << 15) else "オフ"))
    if not flags & (1 << 18 | 1 << 19):
        bad.append("Message Content Intent がオフです")
    channel_id = (os.environ.get("DISCORD_CHANNEL_ID") or "").strip()
    if not channel_id:
        req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"].strip(), headers={"User-Agent": "hidamari-insta-autopost"})
        with urllib.request.urlopen(req, timeout=30) as r:
            channel_id = json.load(r)["channel_id"]
    try:
        channel = d.call("GET", f"/channels/{channel_id}")
        guild = channel["guild_id"]
        member = d.call("GET", f"/guilds/{guild}/members/{me['id']}")
        print("INFO  参加のお知らせのチャンネル: " + ("あり" if d.call("GET", f"/guilds/{guild}").get("system_channel_id") else "なし"))
        perms = channel_permissions(member, d.call("GET", f"/guilds/{guild}/roles"), channel, guild)
    except DiscordError as e:
        return bad + [f"Bot が通知のチャンネルを見られません ({e})。サーバーへの追加か、非公開チャンネルのメンバー追加が必要です"]
    return bad + [f"Bot の権限が足りません: {name}" for name, bit in NEED.items() if not perms >> bit & 1]


def check_sources():
    """素材を取り込むチャンネル（collect/<ID>.enc の source）を Bot が読めるか。中身は出さず、数だけ出す。"""
    token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    bad, d = [], Discord(token)
    for f in sorted((pathlib.Path(__file__).resolve().parent.parent / "collect").glob("*.enc")):
        for item in json.loads(draftbox.unseal_text(f.read_bytes(), token))["items"]:
            src = item.get("source")
            if not src:
                continue
            try:
                kind = d.call("GET", f"/channels/{src['channel']}")["type"]
                start, end = (draftbox.snowflake(dt.datetime.fromisoformat(src[k])) for k in ("from", "to"))
                msgs = [m for m in d.messages_after(src["channel"], start) if int(m["id"]) < end]
                print(f"OK  {f.stem}: チャンネルの種類 {kind}、メッセージ {len(msgs)} 件、"
                      f"添付 {sum(len(m.get('attachments') or []) for m in msgs)} 件、"
                      f"スレッド {sum('thread' in m for m in msgs)} 件、"
                      f"文章あり {sum(bool(m.get('content')) for m in msgs)} 件")
            except DiscordError as e:
                bad.append(f"{f.stem}: 取り込むチャンネルを Bot が読めません ({e})")
    return bad


def check_claude():
    token = (os.environ.get("CLAUDE_FIRE_TOKEN") or "").strip()
    if not token:
        return ["CLAUDE_FIRE_TOKEN が登録されていません"]
    # 上限を超える長さの文章を送る。トークンが正しければ 400 で断られ、タスクは始まらない
    req = urllib.request.Request(config.CLAUDE_FIRE_URL, method="POST", data=json.dumps({"text": "x" * 70000}).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "anthropic-version": "2023-06-01"})
    try:
        urllib.request.urlopen(req, timeout=60).read()
    except urllib.error.HTTPError as e:
        if e.code == 400:
            return []
        return [f"CLAUDE_FIRE_TOKEN が使えません (HTTP {e.code})"]
    return []


def main():
    bad = []
    for name, fn in (("Discord", check_discord), ("素材の取り込み元", check_sources), ("Claude の呼び出し", check_claude)):
        found = fn()
        print("\n".join(f"NG  {b}" for b in found) or f"OK  {name}")
        bad += found
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
