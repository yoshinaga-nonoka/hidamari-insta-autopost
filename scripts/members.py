"""メンバー登録（名前と Discord のID）を読み、新しく入った人に登録フォームを案内する。shift.py から使う。

登録はシフト表の「メンバー登録」タブにたまる（gas/create_shift_form.gs が書く）。
members/state.json に残すのは「いつまでに入った人を案内したか」の時刻だけ。だれが入ったかは書かない。
"""
import datetime as dt
import re
import sys
import urllib.parse

import bot
import draftbox
import sheets
from discord import DiscordError

HEADER = ("登録日時", "名前", "Discord")
REMIND = dt.timedelta(days=3)
PLACEHOLDER = "DISCORD_ID"  # 登録フォームのURLの、この部分を本人のIDに置き換える


def clean(text):
    return text.strip().lstrip("@").lower()


class Members:
    def __init__(self, discord, channel, sheet):
        self.discord, self.channel, self.sheet = discord, channel, sheet
        self._guild, self._ids = None, {}

    @property
    def guild(self):
        self._guild = self._guild or self.discord.call("GET", f"/channels/{self.channel}")["guild_id"]
        return self._guild

    def registry(self):
        """名前 → Discord のIDかユーザー名。登録し直したら、新しいほうを使う。"""
        return {r[1]: clean(r[2]) for r in sheets.table(self.sheet, sheets.MEMBERS, HEADER) if r[1] and r[2]}

    def discord_id(self, text):
        if re.fullmatch(r"\d{15,21}", text):
            return text
        if text not in self._ids:
            query = urllib.parse.urlencode({"query": text, "limit": 20})
            try:
                found = self.discord.call("GET", f"/guilds/{self.guild}/members/search?{query}") or []
            except DiscordError as e:
                if e.status != 403:
                    raise
                found = []  # 探せなければ、名前だけで呼びかける
            self._ids[text] = next((m["user"]["id"] for m in found if m["user"]["username"].lower() == text), None)
        return self._ids[text]

    def ids(self, names):
        known = self.registry()
        return {n: self.discord_id(known[n]) if n in known else None for n in names}

    def hr_names(self):
        """「役職」タブで、人事の右に書かれた人。"""
        for r in sheets.rows(self.sheet, sheets.ROLES):
            if "人事" in r[:-1]:
                return [n for n in re.split(r"[、,・/\s]+", r[r.index("人事") + 1]) if n]
        return []

    def form_url(self):
        for r in sheets.rows(self.sheet, sheets.ENTRY):
            if r[0].startswith("メンバー登録フォーム") and len(r) > 1 and r[1].startswith("https://"):
                return r[1]
        return None

    def joined(self, since):
        """(入った時刻, ID, ユーザー名)。一覧を読む権限がなければ、参加のお知らせのメッセージから読む。"""
        try:
            found, after = [], "0"
            while True:
                page = self.discord.call("GET", f"/guilds/{self.guild}/members?limit=1000&after={after}") or []
                found += [(dt.datetime.fromisoformat(m["joined_at"]), m["user"]["id"], m["user"]["username"])
                          for m in page if not m["user"].get("bot")]
                if len(page) < 1000:
                    return sorted(found)
                after = max((m["user"]["id"] for m in page), key=int)
        except DiscordError as e:
            if e.status != 403:
                raise
        channel = self.discord.call("GET", f"/guilds/{self.guild}").get("system_channel_id")
        if not channel:
            print("参加した人を調べられません（Server Members Intent がオフで、参加のお知らせもありません）", file=sys.stderr)
            return []
        return [(bot.message_time(m["id"]), m["author"]["id"], m["author"]["username"])
                for m in self.discord.messages_after(channel, draftbox.snowflake(since))
                if m.get("type") == 7 and not m["author"].get("bot")]

    def greet(self, owner):
        """新しく入った人に登録をお願いし、3日たっても登録がなければ1回だけ知らせる。"""
        form = self.form_url()
        if not form:
            return
        st = owner.load("state", "members")
        if not st:  # 仕組みを入れる前からいる人には送らない
            start = bot.now().isoformat()
            return owner.save({"id": "state", "folder": "members", "since": start, "remind": start})
        since, remind = (dt.datetime.fromisoformat(st[k]) for k in ("since", "remind"))
        people = self.joined(min(since, remind))
        for key, todo, text in (
                ("since", [p for p in people if p[0] > since],
                 "👋 <@{id}> さん、ようこそ！\nはじめに、メンバー登録をお願いします（1分で終わります）。\n<{url}>"),
                ("remind", [p for p in people if remind < p[0] <= bot.now() - REMIND],
                 "⏰ <@{id}> さん、メンバー登録がまだのようです。シフトの連絡に使うので、お願いします。\n<{url}>")):
            done = set(self.registry().values()) if todo else ()
            for at, uid, name in todo:
                if uid not in done and name.lower() not in done:
                    self.discord.send(self.channel, text.format(id=uid, url=form.replace(PLACEHOLDER, uid)), mentions=[uid])
                st[key] = at.isoformat()
                owner.save(st)
