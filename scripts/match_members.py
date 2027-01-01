#!/usr/bin/env python3
"""いまいるメンバーのうち、シフト表の名前と Discord の名前が一致する人を、メンバー登録フォームから登録する。

名前のリストは登録フォームの選択肢から読む。Discord の表示名・グローバル名・ユーザー名のどれかが、
絵文字や記号・ひらがなとカタカナ・大文字小文字の違いを除いて同じで、名前と人が1対1のときだけ登録する。
もう登録のある名前と人は飛ばす。名前もIDも、ログには出さない（誰でも見られる）。
"""
import collections
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request

import bot
import draftbox
import sheets
from discord import Discord
from members import Members


def key(text):
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)
    return "".join(c for c in text if unicodedata.category(c)[0] in "LN" or c == "ー")


def keys(member):
    """その人の名前として比べるもの。「みお / Mio」「みお（ホール）」のような名前は、区切った部分も見る。"""
    found = set()
    for name in (member.get("nick"), member["user"].get("global_name"), member["user"]["username"]):
        found |= {key(p) for p in [name or "", *re.split(r"[\s/／|｜()（）@＠_・,、\-]+", name or "")]}
    return found - {""}


def match(names, people):
    """名前 → 人。どちらかが2つ以上に当てはまるときは入れない。"""
    hits = {n: [m for m in people if key(n) in keys(m)] for n in names}
    used = collections.Counter(m["user"]["id"] for found in hits.values() for m in found)
    return {n: found[0] for n, found in hits.items() if len(found) == 1 and used[found[0]["user"]["id"]] == 1}


def read_form(page):
    """(名前の欄, 選択肢, Discord の欄)"""
    data = json.loads(re.search(r"FB_PUBLIC_LOAD_DATA_ = (.*?);\s*</script>", page, re.S)[1])
    items = {i[1]: i[4][0] for i in data[1][1] if i[4]}
    names = [o[0] for o in items["名前"][1] if not o[0].startswith("リストにない")]
    return items["名前"][0], names, items["Discord"][0]


def main():
    token = os.environ["DISCORD_BOT_TOKEN"].strip()
    sheet = json.loads(draftbox.unseal_text((bot.ROOT / "shift/settings.enc").read_bytes(), token))["sheet"]
    m = Members(Discord(token), bot.channel_id(), sheet)
    url = m.form_url().split("?")[0]
    name_id, names, discord_id = read_form(sheets._get(url)[1])
    known = m.registry()
    people = [p for p in m.discord.call("GET", f"/guilds/{m.guild}/members?limit=1000") if not p["user"].get("bot")]
    done = set(known.values())
    people = [p for p in people if p["user"]["id"] not in done and p["user"]["username"].lower() not in done]
    found = match([n for n in names if n not in known], people)
    print(f"リストの名前 {len(names)}、登録済み {len(known)}、Discord の未登録の人 {len(people)}、一致 {len(found)}")
    if "--dry-run" in sys.argv:
        return
    for name, person in found.items():
        body = urllib.parse.urlencode({f"entry.{name_id}": name, f"entry.{discord_id}": person["user"]["id"]}).encode()
        req = urllib.request.Request(url.replace("/viewform", "/formResponse"), data=body, headers=sheets.UA)
        with urllib.request.urlopen(req, timeout=60) as r:
            print("送信", r.status, "登録しました" in r.read().decode("utf-8", "replace"))


if __name__ == "__main__":
    main()
