#!/usr/bin/env python3
"""営業候補日の相談 → シフト希望の受付 → シフト案 → 確定を、Discord で進める。

GitHub Actions（shift.yml）が動かす。投稿の見張り（bot.py）とは別の実行で、投稿には触らない。
  days       毎月1日。Claude が 13Labo の予約を見て作った候補日を、人事に見せる。スレッドの返信は Claude が反映する
  opening    人事の ✅ が付いた。Claude がシフト表の受付タブに候補日を書く
  ready      フォームが新しい月に切り替わるのを待ち、メンバーのチャンネルに案内を出す
  open       受付中。決めた時刻に、まだ答えていない人だけにメンションする
  asking     締め切り。Claude がシフト案を作る
  waiting    人事がスレッドで案を確かめる。返信は Claude が反映する
  confirming 人事の ✅ が付いた。Claude がシフト表を確定にし、営業カレンダーの下書きを作る → done
     （カレンダーの投稿には、これまでどおり別の ✅ が要る）
新しく Discord に入った人への登録の案内（members.py）も、同じ実行で行う。

メンバーの名前・希望・シフトは、このリポジトリにもログにも出さない（どちらも誰でも見られる）。
shift/<ID>.json に書くのは、メッセージのIDと状態と日時だけ。

Claude が使うコマンド:
  python3 scripts/shift.py request <request.json>     shift/<ID>.enc を作る
  python3 scripts/shift.py answer <answer.json>       shift/answers/<ID>.enc を作る
  python3 scripts/shift.py settings <settings.json>   shift/settings.enc を作る（sheet: シフト表のID, channel: メンバー全員が見るチャンネルのID）
request.json: id（shift-YYYY-MM）, title(スレッド名), proposal(候補日の全文)
answer.json: id, step, handled_upto（step と handled_upto は受け取った値のまま）, 次のどれか
  proposal  候補日かシフト案の全文（出し直しのときも全文）。answer を付けると、先に返事として出る
  answer だけ   質問への答え。案は変わらず、付いている ✅ も有効
  form と answer   step が settle のとき。form は {text(案内の全文), url(フォーム), until(締め切り), remind_at([知らせる日時]),
                   members([答えてほしい人の名前。シフト表のとおり])}。日時は +09:00 付き
  done: true と answer   step が confirm のとき。確定の処理が終わった
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

from nacl.exceptions import CryptoError

import bot
import draftbox
import sheets
from bot import SetupError, WEEK, git, message_time
from discord import DiscordError
from members import PLACEHOLDER, Members

STEP = {"days": "days", "opening": "settle", "asking": "collect", "waiting": "revise", "confirming": "confirm"}
OPEN = (*STEP, "ready", "open")
GRACE = dt.timedelta(minutes=12)  # フォームは10分おきに切り替わるので、それを待つ
SLOW = dt.timedelta(minutes=40)
NUDGE, NUDGES = dt.timedelta(days=2), 3
ID_RE = re.compile(r"shift-20\d\d-(0[1-9]|1[0-2])")
ASK = {"days": "これでよければ、人事の人が ✅ を押してください。すぐにシフト希望の受付を始めます。"
               "変えたいときは、スレッドに「14日は休み」のように書いてください。",
       "waiting": "これでよければ、人事の人が ✅ を押すと確定です。直したいところは、このスレッドに書いてください。"}
HEAD = {"days": "営業候補日", "waiting": "シフト案"}
GO = {"opening": "✅ を確認しました。フォームを用意して、メンバーに案内します（15分ほどかかります）。",
      "confirming": "✅ を確認しました。シフト表を確定にして、営業カレンダーの下書きを作ります。"}
ANSWER_HEADER = ("送信日時", "対象月", "名前")


def when(text):
    t = dt.datetime.fromisoformat(text)
    if not t.tzinfo:
        raise ValueError("日時に +09:00 を付けてください")
    return t


def validate_request(data):
    if not ID_RE.fullmatch(str(data.get("id", ""))):
        raise ValueError("id は shift-YYYY-MM にしてください")
    if not data.get("title") or not 0 < len(data.get("proposal") or "") <= 1600:
        raise ValueError("title と、1,600文字までの proposal を入れてください")


def validate_answer(data):
    if not ID_RE.fullmatch(str(data.get("id", ""))) or not str(data.get("handled_upto", "")).isdigit():
        raise ValueError("id と handled_upto を入れてください")
    step, form = data.get("step"), data.get("form")
    if step not in STEP.values():
        raise ValueError("step を、受け取った値のまま入れてください")
    if not data.get("proposal") and not data.get("answer"):
        raise ValueError("proposal か answer を入れてください")
    if len(data.get("proposal") or "") > 1600 or len(data.get("answer") or "") > 1800:
        raise ValueError("proposal は1,600文字、answer は1,800文字までです")
    if bool(data.get("proposal")) + bool(form) + bool(data.get("done")) > 1:
        raise ValueError("proposal, form, done は1つだけにしてください")
    if bool(data.get("done")) != (step == "confirm") or (form and step != "settle"):
        raise ValueError("step と中身が合っていません")
    if step == "settle" and not form and not data.get("proposal"):
        raise ValueError("form か、候補日を出し直す proposal を入れてください")
    if form:
        if not str(form.get("url", "")).startswith("https://") or form["url"] not in (form.get("text") or ""):
            raise ValueError("form の url にフォームのURLを入れ、text にも書いてください")
        if len(form["text"]) > 1500 or not form.get("members"):
            raise ValueError("form の text は1,500文字まで、members は1人以上にしてください")
        until = when(form["until"])
        if any(when(t) >= until for t in form.get("remind_at") or []):
            raise ValueError("remind_at は締め切りより前にしてください")


def validate_settings(data):
    if not re.fullmatch(r"[\w-]{20,}", data.get("sheet") or "") or not re.fullmatch(r"\d{15,21}|", data.get("channel") or ""):
        raise ValueError("sheet と channel を入れてください")


class ShiftBot(bot.Bot):
    _members = None

    def unseal(self, path):
        blob = (bot.ROOT / path).read_bytes()
        return hashlib.sha256(blob).hexdigest(), json.loads(draftbox.unseal_text(blob, self.token))

    def month(self, st):
        return int(st["id"][-2:])

    # ---- 人 ----

    @property
    def members(self):
        sha, data = self.unseal("shift/settings.enc")
        if not self._members or self._members[0] != sha:
            self._members = sha, Members(self.discord, data.get("channel") or self.channel, data["sheet"])
        return self._members[1]

    def to_hr(self):
        """人事へのあいさつと、通知する相手。分からなくても、案を出すのは止めない。"""
        try:
            found = self.members.ids(self.members.hr_names())
        except (DiscordError, OSError, ValueError, KeyError) as e:
            print(f"人事の人を調べられません ({type(e).__name__})", file=sys.stderr)
            found = {}
        names = [f"<@{i}>" if i else f"{n}さん" for n, i in found.items()]
        return " ".join(names) or "人事のみなさん", [i for i in found.values() if i]

    def approved_by_hr(self, st):
        people = self.discord.checkers(**st["proposal"])
        if not people:
            return False
        hr = {i for i in self.members.ids(self.members.hr_names()).values() if i}
        allowed = self.approvers | hr
        if not hr or people & allowed:  # 人事の人がまだ登録していない間は、だれの ✅ でもよい
            return bool(people & self.approvers) if self.approvers and not hr else True
        if st.get("told") != st["proposal"]["message"]:
            st["told"] = st["proposal"]["message"]
            self.save(st)
            self.say(st, "✅ は、人事の人が押すと確定します。")
        return False

    def tell_members(self, st, text, mentions=()):
        try:
            return self.discord.send(self.members.channel, text, mentions=mentions)
        except DiscordError as e:
            if e.status not in (403, 404) or self.members.channel == self.channel:
                raise
            self.say(st, "⚠️ メンバーのチャンネルに書けなかったので、こちらのチャンネルに出しました。Bot の権限を確かめてください。")
            return self.discord.send(self.channel, text, mentions=mentions)

    # ---- 候補日と案を出す ----

    def take_request(self, sid):
        if self.load(sid, "shift"):  # 出したあとの変更は、スレッドの返信で行う
            return
        sha, data = self.unseal(f"shift/{sid}.enc")
        validate_request(data)
        if data["id"] != sid:
            raise ValueError("ID がファイル名と違います")
        st = {"id": sid, "folder": "shift", "sha": sha}
        if bot.now() >= when(f"{sid[6:]}-01T00:00:00+09:00"):  # もう始まっている月
            return self.save({**st, "status": "closed"})
        self.propose(st, "days", data["proposal"], data["title"])
        self.save(st)

    def propose(self, st, status, text, title=None):
        """案を出す。最初の1つはチャンネルに出してスレッドを作り、そのあとは全部そのスレッドに出す。"""
        hello, ids = self.to_hr()
        n = st["version"] = st.get("version", 0) + 1 if st.get("status") == status else 1
        head = f"📅 **{self.month(st)}月の{HEAD[status]}**" + (f"（{n}回目の案）" if n > 1 else "")
        msg = self.discord.send(st.get("thread") or self.channel, f"{hello}\n{head}\n{text}\n\n{ASK[status]}", mentions=ids)
        where = {"channel": msg["channel_id"], "message": msg["id"]}
        try:
            thread = st.get("thread") or self.discord.start_thread(self.channel, msg["id"], title)
            self.discord.add_check(**where)
        except DiscordError:
            self.discord.delete(**where)  # 次の周で出し直すので、途中のものを残さない
            raise
        if not st.get("thread"):
            st.update(thread=thread, handled=msg["id"], messages=[])
        old = st.get("proposal")
        st["messages"].append(msg["id"])
        st.update(status=status, proposal=where, nudged_at=bot.now().isoformat(), nudges=0)
        if old:
            self.retire(old, "⚠️ これは前の案です。新しい案を見てください。")

    def nudge(self, st):
        """案が2日そのままなら、人事に知らせる（3回まで、昼の間だけ）。"""
        if st["nudges"] >= NUDGES or bot.now() - when(st["nudged_at"]) < NUDGE or not 9 <= bot.now().hour < 21:
            return
        st.update(nudged_at=bot.now().isoformat(), nudges=st["nudges"] + 1)
        self.save(st)
        hello, ids = self.to_hr()
        self.discord.send(st["thread"], f"⏰ {hello} {self.month(st)}月の{HEAD[st['status']]}の確認をお願いします。よければ、いちばん新しい案に ✅ を押してください。",
                          mentions=ids)

    # ---- Claude を呼ぶ ----

    def comments(self, messages):
        return [{"at": message_time(m["id"]).isoformat(timespec="minutes"),
                 "from": m["author"].get("global_name") or m["author"].get("username"),
                 "username": m["author"].get("username"), "text": (m.get("content") or "")[:1000]} for m in messages]

    def ask(self, st, replies):
        body = {"kind": "shift", "step": STEP[st["status"]], "id": st["id"],
                "handled_upto": replies[-1]["id"] if replies else st["handled"], "comments": self.comments(replies[-60:])}
        return self.fire(st, json.dumps(body, ensure_ascii=False))

    def ask_once(self, st, replies, told):
        """Claude を呼び、答えを待つ。答えがなければもう1回だけ呼び、それでもだめなら人に知らせる。"""
        step = STEP[st["status"]]
        p = st.get("pending")
        if p and p.get("step") == step:
            if p["failed"] or bot.now() - dt.datetime.fromisoformat(p["at"]) < bot.CLAUDE_TIMEOUT:
                return
        tries = p["tries"] + 1 if p and p.get("step") == step else 1
        ok = tries <= 2 and self.ask(st, replies)
        st["pending"] = {"step": step, "upto": replies[-1]["id"] if replies else st["handled"], "at": bot.now().isoformat(),
                         "tries": tries, "failed": not ok}
        self.save(st)
        if not ok:
            self.say(st, "⚠️ 自動の処理が止まりました。Claude のプロジェクトで知らせてください。")
        elif tries == 1:
            self.say(st, told)

    def take_reply(self, st):
        path = bot.ROOT / "shift" / "answers" / f"{st['id']}.enc"
        if not path.exists():
            return
        sha, data = self.unseal(f"shift/answers/{st['id']}.enc")
        if sha == st.get("answer_sha"):
            return
        st["answer_sha"] = sha
        validate_answer(data)
        if data["id"] != st["id"] or data["step"] != STEP.get(st["status"]):  # 遅れて届いた、前の段階の答え
            return self.save(st)
        st["handled"] = str(max(int(st["handled"]), int(data["handled_upto"])))
        st["pending"] = None
        if data.get("done"):
            st["status"] = "done"
        elif data.get("form"):
            self.start_form(st, data["form"])
        elif data.get("proposal"):
            if data.get("answer"):
                self.say(st, data["answer"])
            self.propose(st, "days" if st["status"] in ("days", "opening") else "waiting", data["proposal"])
            return self.save(st)
        elif st["status"] == "asking":  # 案がないまま呼び直すと、くり返しになる
            st["pending"] = {"step": "collect", "upto": st["handled"], "at": bot.now().isoformat(), "tries": 2, "failed": True}
        self.save(st)
        self.say(st, data["answer"] if data.get("answer") else GO["opening"])

    # ---- フォームの受付 ----

    def start_form(self, st, form):
        """案内の文章と名前は、暗号化して残す。"""
        key = draftbox.public_key_hex(self.token)
        (bot.ROOT / "shift" / f"form-{st['id']}.enc").write_bytes(draftbox.seal_text(json.dumps(form, ensure_ascii=False), key))
        st.update(status="ready", until=form["until"], remind_at=sorted(form.get("remind_at") or [], key=when),
                  ready_at=bot.now().isoformat())

    def form(self, st):
        return self.unseal(f"shift/form-{st['id']}.enc")[1]

    def announce(self, st):
        waited = bot.now() - when(st["ready_at"])
        if waited < GRACE:
            return
        form = self.form(st)
        try:
            live = sheets.form_open(form["url"], self.month(st))
        except (OSError, ValueError):
            live = False
        if not live:
            if waited > SLOW and not st.get("slow"):
                st["slow"] = True
                self.save(st)
                self.say(st, "⚠️ シフト希望フォームが切り替わりません。切り替わりしだい、メンバーに案内します。"
                             "続くときは Claude のプロジェクトで知らせてください。")
            return
        text = form["text"]
        try:
            unknown = [n for n, i in self.members.ids(form["members"]).items() if not i]
            url = self.members.form_url()
            if unknown and url:
                text += f"\n\n📝 メンバー登録がまだの人は、こちらも1回だけお願いします（{'、'.join(unknown)}）。\n<{url.replace(PLACEHOLDER, '')}>"
        except (DiscordError, OSError, ValueError) as e:
            print(f"登録を読めません ({type(e).__name__})", file=sys.stderr)
        self.tell_members(st, text[:2000])
        st["status"] = "open"
        self.save(st)

    def unanswered(self, st):
        """まだ答えていない人。名前 → Discord のID（登録がなければ None）。"""
        done = {re.sub(r"（新しい人）$", "", r[2]) for r in sheets.table(self.members.sheet, sheets.ANSWERS, ANSWER_HEADER)
                if sheets.month_of(r[1]) == st["id"][6:]}
        names = [n for n in self.form(st)["members"] if n not in done]
        try:
            return self.members.ids(names)
        except ValueError:  # 登録のタブがまだない
            return dict.fromkeys(names)

    def remind(self, st):
        due = [t for t in st["remind_at"] if when(t) <= bot.now()]
        if not due:
            return
        late = self.unanswered(st)
        st["remind_at"] = [t for t in st["remind_at"] if t not in due]
        self.save(st)
        if late:
            who = " ".join(f"<@{i}>" if i else f"{n}さん" for n, i in late.items())
            end = when(st["until"])
            self.tell_members(st, f"⏰ {who}\n{self.month(st)}月のシフト希望がまだです。締め切りは "
                                  f"{end:%-m/%-d}({WEEK[end.weekday()]}) {end:%H:%M} です。\n<{self.form(st)['url']}>",
                              [i for i in late.values() if i])

    # ---- 1周 ----

    def review_shift(self, st):
        self.take_reply(st)
        if st["status"] == "ready":
            self.announce(st)
        if st["status"] == "open" and bot.now() < when(st["until"]) + GRACE:
            if bot.now() < when(st["until"]):
                self.remind(st)
            return
        if st["status"] not in OPEN or st["status"] == "ready":
            return
        if st["status"] == "open":
            st["status"] = "asking"
            self.save(st)
        found = self.replies(st, self.discord.messages_after(self.channel, st["handled"]))
        if st["status"] == "asking":
            return self.ask_once(st, found, "⌛ 締め切りました。シフト案を作っています。")
        if st["status"] in GO:
            return self.ask_once(st, [], GO[st["status"]])
        if self.handle_replies(st, found, self.ask, hold="このままでは確定しません。"):
            return
        if self.approved_by_hr(st):
            st.update(status="opening" if st["status"] == "days" else "confirming", pending=None)
            self.save(st)
            return self.ask_once(st, [], GO[st["status"]])
        self.nudge(st)

    def safely(self, sid, fn, *args):
        try:
            fn(*args)
        except (DiscordError, OSError, CryptoError, ValueError, KeyError) as e:
            code = e.status if isinstance(e, DiscordError) else None
            if code in (401, 403):
                raise SetupError("Bot のトークンか権限が足りません") from None
            if code == 404 and sid and (st := self.load(sid, "shift")):
                st["status"] = "closed"  # 案かスレッドが消された
                self.save(st)
                return self.discord.send(self.channel, f"🚫 `{sid}` のメッセージが消されたので、シフトの受付を終わりました。")
            print(f"{sid}: {type(e).__name__} {e if isinstance(e, DiscordError) else ''}", file=sys.stderr)

    def soon(self, st, end):
        """この実行の間にすることがあるか。受付中は、次の用事が近いときだけ見張る。"""
        if st["status"] == "open":
            return min(when(t) for t in [st["until"], *st["remind_at"]]) <= end
        if st["status"] in ("opening", "asking", "confirming"):
            return not (st.get("pending") or {}).get("failed")
        return st["status"] in OPEN

    def greet(self):
        if (bot.ROOT / "shift" / "settings.enc").exists():
            self.safely(None, self.members.greet, self)

    def tick(self, end):
        if not self.sync():
            return True
        for f in sorted((bot.ROOT / "shift").glob("*.enc")):
            if ID_RE.fullmatch(f.stem):
                self.safely(f.stem, self.take_request, f.stem)
        for st in self.states("shift"):
            if st["status"] in OPEN:
                self.safely(st["id"], self.review_shift, st)
        return any(self.soon(s, end) for s in self.states("shift"))


CHECKS = {"request": validate_request, "answer": validate_answer, "settings": validate_settings}


def seal(kind, src):
    data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    try:
        CHECKS[kind](data)
    except (ValueError, KeyError) as e:
        sys.exit(f"作れません: {e}")
    name = {"request": f"{data.get('id')}.enc", "answer": f"answers/{data.get('id')}.enc", "settings": "settings.enc"}[kind]
    out = bot.ROOT / "shift" / name
    out.write_bytes(draftbox.seal_text(json.dumps(data, ensure_ascii=False), (bot.ROOT / "drafts" / "public_key.txt").read_text()))
    print(f"wrote {out.relative_to(bot.ROOT)}")


def main():
    git("config", "user.name", "hidamari-bot")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    end = bot.now() + bot.BUDGET
    shift = ShiftBot(os.environ["DISCORD_BOT_TOKEN"].strip(), bot.channel_id())
    laps = 0
    while True:
        busy = shift.tick(end)
        if laps % 10 == 0:
            shift.greet()
        laps += 1
        if not busy:
            return print("いまは見張るものがありません。終了します")
        if bot.now() > end or shift.code_version() != shift.code:
            subprocess.run(["gh", "workflow", "run", "shift.yml", "--ref", "main",
                            "--repo", os.environ["GITHUB_REPOSITORY"]], check=True)
            return print("次の実行に引き継ぎます")
        time.sleep(bot.TICK)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in CHECKS:
        seal(*sys.argv[1:])
    elif len(sys.argv) == 1:
        try:
            main()
        except SetupError as e:
            sys.exit(f"設定を確認してください: {e}")
    else:
        sys.exit(__doc__)
