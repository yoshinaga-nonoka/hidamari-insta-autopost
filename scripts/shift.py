#!/usr/bin/env python3
"""シフト希望（Google フォーム）の締め切りを見張り、シフト案の ✅ をもらう。

GitHub Actions（shift.yml）が動かす。投稿の見張り（bot.py）とは別の実行で、投稿には触らない。
  1. shift/<ID>.enc（Claude が毎月作る）があれば、フォームの案内を Discord に出し、スレッドを作る
  2. 締め切りの前に1回だけ知らせる。締め切りが来たら Claude を呼ぶ（希望は Claude がシフト表の回答タブから読む）
  3. Claude がシフト表に書いた案を Discord に出す。スレッドの返信は Claude に渡し、直した案を出し直す
  4. ✅ が付いたら Claude に渡す。Claude がシフト表を確定にし、営業カレンダーの下書きを作る
     （カレンダーの投稿には、これまでどおり別の ✅ が要る）

メンバーの名前・希望・シフトは、このリポジトリにもログにも出さない（どちらも誰でも見られる）。
shift/<ID>.json に書くのは、メッセージのIDと状態だけ。

Claude が使うコマンド:
  python3 scripts/shift.py request <request.json>   shift/<ID>.enc を作る
  python3 scripts/shift.py answer <answer.json>     shift/answers/<ID>.enc を作る
request.json: id（shift-YYYY-MM）, title(スレッド名), text(お願いの文章), until(締め切り。+09:00 付き),
  remind_at(知らせる日時。省略可), url(フォームのURL)
answer.json: id, handled_upto（受け取った値のまま）, 次のどれか
  proposal  シフト案の全文（出し直しのときも全文）。answer を付けると、先に返事として出る
  answer だけ   質問への答え。案は変わらず、付いている ✅ も有効
  done: true と answer   確定の処理が終わった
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
from bot import SetupError, WEEK, git, message_time
from discord import DiscordError

OPEN = ("open", "asking", "waiting", "confirming")
GRACE = dt.timedelta(minutes=12)  # フォームは10分おきに締まるので、それを待ってから読む
ID_RE = re.compile(r"shift-20\d\d-(0[1-9]|1[0-2])")
ASK = "シフトを決める人が ✅ を押すと確定です。直したいところは、上のお願いのスレッドに書いてください。"


def validate_request(data):
    if not ID_RE.fullmatch(str(data.get("id", ""))):
        raise ValueError("id は shift-YYYY-MM にしてください")
    if not data.get("title") or not 0 < len(data.get("text") or "") <= 1900:
        raise ValueError("title と、1,900文字までの text を入れてください")
    for k in ("until", "remind_at"):
        if (k == "until" or data.get(k)) and not dt.datetime.fromisoformat(data[k]).tzinfo:
            raise ValueError(f"{k} に +09:00 を付けてください")
    if not str(data.get("url", "")).startswith("https://") or data["url"] not in data["text"]:
        raise ValueError("url にフォームのURLを入れ、text にも書いてください")


def validate_answer(data):
    if not ID_RE.fullmatch(str(data.get("id", ""))) or not str(data.get("handled_upto", "")).isdigit():
        raise ValueError("id と handled_upto を入れてください")
    if not data.get("proposal") and not data.get("answer"):
        raise ValueError("proposal か answer を入れてください")
    if len(data.get("proposal") or "") > 1700 or len(data.get("answer") or "") > 1800:
        raise ValueError("proposal は1,700文字、answer は1,800文字までです")
    if data.get("proposal") and data.get("done"):
        raise ValueError("proposal と done は一緒に使えません")


class ShiftBot(bot.Bot):
    def unseal(self, path):
        blob = (bot.ROOT / path).read_bytes()
        return hashlib.sha256(blob).hexdigest(), json.loads(draftbox.unseal_text(blob, self.token))

    def until(self, st, key="until"):
        return dt.datetime.fromisoformat(st[key])

    # ---- 1. 案内を出す ----

    def take_request(self, sid):
        st = self.load(sid, "shift")
        sha, data = self.unseal(f"shift/{sid}.enc")
        if st and (st.get("sha") == sha or st["status"] != "open"):
            return
        validate_request(data)
        if data["id"] != sid:
            raise ValueError("ID がファイル名と違います")
        if st:  # 出したあとは、同じメッセージを直す
            self.discord.edit(self.channel, st["current"]["message"], data["text"])
            st.update(sha=sha, until=data["until"], remind_at=data.get("remind_at"))
            return self.save(st)
        if dt.datetime.fromisoformat(data["until"]) <= bot.now():
            st = {"id": sid, "folder": "shift", "status": "closed", "sha": sha}
            return self.save(st)
        msg = self.discord.send(self.channel, data["text"])
        try:
            thread = self.discord.start_thread(self.channel, msg["id"], data["title"])
        except DiscordError:
            self.discord.delete(self.channel, msg["id"])  # 次の周で出し直すので、途中のものを残さない
            raise
        first = msg["id"]
        self.save({"id": sid, "folder": "shift", "status": "open", "sha": sha, "until": data["until"],
                   "remind_at": data.get("remind_at"), "thread": thread, "handled": first,
                   "messages": [first], "current": {"channel": self.channel, "message": first}})

    # ---- 2. 締め切り ----

    def comments(self, messages):
        return [{"at": message_time(m["id"]).isoformat(timespec="minutes"),
                 "from": m["author"].get("global_name") or m["author"].get("username"),
                 "username": m["author"].get("username"), "text": (m.get("content") or "")[:1000]} for m in messages]

    def ask(self, st, step, replies):
        body = {"kind": "shift", "step": step, "id": st["id"], "handled_upto": replies[-1]["id"] if replies else st["handled"],
                "comments": self.comments(replies[-60:])}
        return self.fire(st, json.dumps(body, ensure_ascii=False))

    def ask_once(self, st, step, replies, told):
        """Claude を呼び、答えを待つ。答えがなければもう1回だけ呼び、それでもだめなら人に知らせる。"""
        p = st.get("pending")
        if p and p["step"] == step:
            if p["failed"] or bot.now() - dt.datetime.fromisoformat(p["at"]) < bot.CLAUDE_TIMEOUT:
                return
        tries = p["tries"] + 1 if p and p["step"] == step else 1
        ok = tries <= 2 and self.ask(st, step, replies)
        st["pending"] = {"step": step, "upto": replies[-1]["id"] if replies else st["handled"], "at": bot.now().isoformat(),
                         "tries": tries, "failed": not ok}
        self.save(st)
        if not ok:
            self.say(st, "⚠️ 自動の処理が止まりました。Claude のプロジェクトで知らせてください。")
        elif tries == 1:
            self.say(st, told)

    # ---- 3. シフト案 ----

    def take_reply(self, st):
        path = bot.ROOT / "shift" / "answers" / f"{st['id']}.enc"
        if not path.exists():
            return
        sha, data = self.unseal(f"shift/answers/{st['id']}.enc")
        if sha == st.get("answer_sha"):
            return
        st["answer_sha"] = sha
        validate_answer(data)
        # 確定の処理中に届いた「案」や、案を待つ間の「完了」は、古い呼び出しの答えなので使わない
        if data["id"] != st["id"] or bool(data.get("done")) != (st["status"] == "confirming"):
            return self.save(st)
        st["handled"] = str(max(int(st["handled"]), int(data["handled_upto"])))
        st["pending"] = None
        if data.get("done"):
            st["status"] = "done"
            self.save(st)
            return self.say(st, data["answer"])
        if data.get("answer"):
            self.say(st, data["answer"])
        if st["status"] == "asking" and not data.get("proposal"):  # 案がないまま呼び直すと、くり返しになる
            st["pending"] = {"step": "collect", "upto": st["handled"], "at": bot.now().isoformat(), "tries": 2, "failed": True}
        if data.get("proposal"):
            old = st.get("proposal")
            n = st["version"] = st.get("version", 0) + 1
            head = f"📅 **{int(st['id'][-2:])}月のシフト案**" + (f"（{n}回目の案）" if n > 1 else "")
            msg = self.discord.send(self.channel, f"{head}\n{data['proposal']}\n\n{ASK}")
            try:
                self.discord.add_check(self.channel, msg["id"])
            except DiscordError:
                self.discord.delete(self.channel, msg["id"])
                raise
            st.update(status="waiting", proposal=msg["id"])
            st["messages"].append(msg["id"])
            if old:
                self.retire({"channel": self.channel, "message": old}, "⚠️ これは前のシフト案です。新しい案を見てください。")
        self.save(st)

    def review_shift(self, st):
        self.take_reply(st)
        if st["status"] not in OPEN:
            return
        if st["status"] == "open":
            if bot.now() < self.until(st):
                if st.get("remind_at") and not st.get("reminded") and bot.now() >= self.until(st, "remind_at"):
                    st["reminded"] = True
                    self.save(st)
                    end = self.until(st)
                    self.discord.send(self.channel, f"⏰ シフト希望の締め切りは {end:%-m/%-d}({WEEK[end.weekday()]}) {end:%H:%M} です。"
                                                    f"まだの人はフォームからお願いします。\n{self.unseal('shift/' + st['id'] + '.enc')[1]['url']}")
                return
            if bot.now() < self.until(st) + GRACE:
                return
            st["status"] = "asking"
            self.save(st)
        found = self.replies(st, self.discord.messages_after(self.channel, st["handled"]))
        if st["status"] == "asking":
            return self.ask_once(st, "collect", found, "⌛ 締め切りました。シフト案を作っています。")
        if st["status"] == "confirming":
            return self.ask_once(st, "confirm", [], "✅ を確認しました。シフト表を確定にして、営業カレンダーの下書きを作ります。")
        if self.handle_replies(st, found, lambda s, r: self.ask(s, "revise", r), hold="このままでは確定しません。"):
            return
        people = self.discord.checkers(self.channel, st["proposal"])
        if people & self.approvers if self.approvers else people:
            st.update(status="confirming", pending=None)
            self.save(st)
            self.ask_once(st, "confirm", [], "✅ を確認しました。シフト表を確定にして、営業カレンダーの下書きを作ります。")

    # ---- くり返し ----

    def safely(self, sid, fn, *args):
        try:
            fn(*args)
        except (DiscordError, OSError, CryptoError, ValueError, KeyError) as e:
            code = getattr(e, "status", None)
            if code in (401, 403):
                raise SetupError("Bot のトークンか権限が足りません") from None
            if code == 404 and (st := self.load(sid, "shift")):
                st["status"] = "closed"  # 案内かスレッドが消された
                self.save(st)
                return self.discord.send(self.channel, f"🚫 `{sid}` のメッセージが消されたので、シフトの受付を終わりました。")
            print(f"{sid}: {type(e).__name__} {e if isinstance(e, DiscordError) else ''}", file=sys.stderr)

    def soon(self, st, end):
        """この実行の間にすることがあるか。受付中は、次の用事が近いときだけ見張る。"""
        if st["status"] != "open":
            return st["status"] in OPEN and not (st["status"] != "waiting" and (st.get("pending") or {}).get("failed"))
        times = [self.until(st)]
        if st.get("remind_at") and not st.get("reminded"):
            times.append(self.until(st, "remind_at"))
        return min(times) <= end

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


def seal(kind, src):
    data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    try:
        (validate_request if kind == "request" else validate_answer)(data)
    except (ValueError, KeyError) as e:
        sys.exit(f"作れません: {e}")
    out = bot.ROOT / "shift" / ("" if kind == "request" else "answers") / f"{data['id']}.enc"
    key = (bot.ROOT / "drafts" / "public_key.txt").read_text()
    out.write_bytes(draftbox.seal_text(json.dumps(data, ensure_ascii=False), key))
    print(f"wrote {out.relative_to(bot.ROOT)}")


def main():
    git("config", "user.name", "hidamari-bot")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    end = bot.now() + bot.BUDGET
    shift = ShiftBot(os.environ["DISCORD_BOT_TOKEN"].strip(), bot.channel_id())
    while shift.tick(end):
        if bot.now() > end:
            subprocess.run(["gh", "workflow", "run", "shift.yml", "--ref", "main",
                            "--repo", os.environ["GITHUB_REPOSITORY"]], check=True)
            return print("時間なので、次の実行に引き継ぎます")
        time.sleep(bot.TICK)
    print("いまは見張るものがありません。終了します")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("request", "answer"):
        seal(*sys.argv[1:])
    elif len(sys.argv) == 1:
        try:
            main()
        except SetupError as e:
            sys.exit(f"設定を確認してください: {e}")
    else:
        sys.exit(__doc__)
