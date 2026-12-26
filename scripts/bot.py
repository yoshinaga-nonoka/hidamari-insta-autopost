#!/usr/bin/env python3
"""下書きを Discord に送り、✅ のある投稿だけを予定時刻に Instagram へ出す。

GitHub Actions（autopost.yml）が1つだけ動かす。承認待ちの下書きがある間、1分ごとに次をくり返す。
  1. drafts/<ID>.enc に新しい下書きがあれば Discord に送る（2回目以降は同じスレッドに修正版として送る）
  2. スレッドの返信を集めて Claude に渡す（Claude が直した下書きが 1 に戻ってくる）
  3. ✅ を確かめ、予定時刻が来たものを投稿する

守ること:
  - ✅ は「最新の下書きのメッセージ」に付いたものだけ数える。内容が変われば新しいメッセージになるので、
    前の ✅ は効かない。投稿の直前にもう一度 Discord で ✅ を確かめる。
  - 対応していない返信が残っている間は投稿しない。
  - 投稿の前に「投稿中」と main に記録し、記録できなければ投稿しない。途中で止まって結果が
    分からないときは、やり直さずに人に知らせる。二重に投稿するより、出ないほうを選ぶ。
  - 下書きの内容と返信は、投稿するまでリポジトリにもログにも出さない（どちらも誰でも見られる）。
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
import urllib.request

from nacl.exceptions import CryptoError

import config
import draftbox
import notify
import publish
from discord import Discord, DiscordError

ROOT = pathlib.Path(__file__).resolve().parent.parent
JST = draftbox.JST
ACTIVE = ("waiting", "approved")
FINAL = ("posting", "posted", "tested", "unknown")  # 投稿済みか、その可能性がある。同じIDは二度と出さない
TICK = 60
BUDGET = dt.timedelta(minutes=float(os.environ.get("BUDGET_MINUTES") or 320))
STALE = dt.timedelta(hours=float(os.environ.get("STALE_HOURS") or 6))
REPLY_SETTLE = dt.timedelta(seconds=40)      # 続けて書いている途中かもしれないので少し待つ
CLAUDE_TIMEOUT = dt.timedelta(minutes=25)
WEEK = "月火水木金土日"
ASK = "✅ を押すと、この日時に自動で投稿します。直したいところはスレッドに返信してください。"


def now():
    return dt.datetime.now(JST)


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True)


def message_time(message_id):
    return dt.datetime.fromtimestamp(((int(message_id) >> 22) + 1420070400000) / 1000, JST)


def plain(text):
    """Discord の装飾記号として読まれないようにする。"""
    return re.sub(r"([\\*_~`|>])", r"\\\1", text)


class SetupError(RuntimeError):
    """人が設定を直すまで、やり直しても同じ失敗になるもの。"""


class Bot:
    def __init__(self, token, channel):
        self.token = token
        self.channel = channel
        self.discord = Discord(token)
        self.sync_failures = 0
        self.approvers = set(re.findall(r"\d+", os.environ.get("DISCORD_APPROVER_IDS") or ""))

    # ---- 記録（review/<ID>.json。公開されるので、メッセージのIDや状態だけを書く） ----

    def path(self, pid):
        return ROOT / "review" / f"{pid}.json"

    def load(self, pid):
        p = self.path(pid)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def write(self, st):
        self.path(st["id"]).write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

    def commit(self, *paths):
        git("add", "-A", "--", *paths)
        if git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return False
        git("commit", "-m", "承認と投稿の状態を記録 [skip ci]")
        return True

    def save(self, st, *paths):
        self.write(st)
        if self.commit("review", *paths):
            self.push()

    def push(self):
        for i in range(5):
            if git("push", "origin", "HEAD:main", check=False).returncode == 0:
                return
            time.sleep(2 * i)
            if git("pull", "--rebase", "origin", "main", check=False).returncode != 0:
                git("rebase", "--abort", check=False)
        raise RuntimeError("main に記録できませんでした")

    def sync(self):
        """最新の main に合わせる。通信の失敗が続いたら、あきらめて実行ごと失敗にする。"""
        if git("pull", "--rebase", "origin", "main", check=False).returncode == 0:
            self.sync_failures = 0
            return True
        git("rebase", "--abort", check=False)
        self.sync_failures += 1
        if self.sync_failures >= 10:
            raise RuntimeError("main を読めません")
        return False

    # ---- 下書きを Discord に送る ----

    def open_draft(self, pid):
        blob = (ROOT / "drafts" / f"{pid}.enc").read_bytes()
        meta, files = draftbox.unseal(blob, self.token)
        if meta["id"] != pid:
            raise ValueError("投稿ID がファイル名と違います")
        return hashlib.sha256(blob).hexdigest(), meta, files

    def say(self, st, text):
        self.discord.send(st.get("thread") or self.channel, text)

    def post_version(self, st, meta, files, answer):
        when = draftbox.publish_time(meta)
        fmt = publish.FORMAT_NAMES[meta["format"]]
        st["version"] = st.get("version", 0) + 1
        head = "📝 **投稿の確認**" if st["version"] == 1 else f"📝 **修正版（{st['version']}回目の案）**"
        lines = [head, f"🗓 {when:%-m/%-d}({WEEK[when.weekday()]}) {when:%H:%M} ／ {fmt} ／ "
                       f"{plain(meta.get('type') or '')}「{plain(meta['title'][:200])}」"]
        if meta.get("test"):
            lines.append("🧪 これはテストです。✅ を押しても Instagram には投稿しません。")
        lines.append(ASK)
        if answer:
            lines.insert(0, answer[:1000] + "\n")
        embed = {"title": "キャプション", "description": plain(meta["caption"])[:4096]} if meta.get("caption") else None
        names = list(meta.get("images") or []) + [meta[k] for k in ("cover", "preview") if meta.get(k)]
        msg = self.discord.send(st.get("thread") or self.channel, "\n".join(lines), embed,
                                [(n, files[n]) for n in names])
        try:
            if not st.get("thread"):
                st["thread"] = self.discord.start_thread(self.channel, msg["id"], f"{when:%-m/%-d} {meta['title']}")
            self.discord.add_check(msg["channel_id"], msg["id"])
        except DiscordError:
            self.discord.delete(msg["channel_id"], msg["id"])  # 次の周で送り直すので、二重に残さない
            raise
        old = st.get("current")
        st["current"] = {"channel": msg["channel_id"], "message": msg["id"]}
        st.setdefault("messages", []).append(msg["id"])
        if old:
            self.retire(old, "⚠️ これは前の案です。スレッドのいちばん新しい案に ✅ を押してください。")

    def retire(self, where, text):
        try:
            self.discord.edit(where["channel"], where["message"], text)
            self.discord.remove_check(where["channel"], where["message"])
        except DiscordError:
            pass  # 消されていてもかまわない

    def take_draft(self, pid):
        st = self.load(pid)
        sha = hashlib.sha256((ROOT / "drafts" / f"{pid}.enc").read_bytes()).hexdigest()
        if st and (st.get("sha") == sha or st["status"] in FINAL):
            return
        st = st or {"id": pid, "status": "new", "handled": "0"}
        try:
            sha, meta, files = self.open_draft(pid)
        except Exception as e:  # noqa: BLE001
            print(f"{pid}: 下書きを開けません ({type(e).__name__})", file=sys.stderr)
            # 前の案が承認済みでも、直そうとした内容が分からないまま前の案を出さない
            st.update(sha=sha, status="invalid")
            self.say(st, f"⚠️ `{pid}` の下書きを開けませんでした。作り直すまで投稿しません。")
            return self.save(st)

        pending = st.get("pending")
        answer = meta.get("answer") or ""
        digest = draftbox.content_hash(meta, files)
        live = st["status"] in ACTIVE
        if meta.get("base") and st.get("content") and meta["base"] != st["content"]:
            answer += "\n⚠️ 別の変更と重なりました。日時・画像・文章をもう一度全部確かめてください。"
        if pending and (meta.get("handled_upto") or pending.get("failed")):
            st["handled"] = str(max(int(st["handled"]), int(meta.get("handled_upto") or pending["upto"])))
            st["pending"] = None

        st["ledger"] = draftbox.ledger_hash(meta.get("ledger") or {})
        if live and digest == st.get("content"):
            if answer:
                self.say(st, answer + self.still_valid(st))
            st["sha"] = sha
        else:
            self.post_version(st, meta, files, answer)
            if st["handled"] == "0":
                st["handled"] = st["current"]["message"]
            st.update(sha=sha, content=digest, status="waiting", publish_at=meta["publish_at"], late_notice=False)
        self.save(st)

    def still_valid(self, st):
        return "\n投稿の内容は変えていないので、✅ はそのまま有効です。" if st["status"] == "approved" else ""

    def take_answer(self, st):
        """返信への答えだけ（内容は変えない）か、取りやめを受け取る。"""
        p = ROOT / "drafts" / "answers" / f"{st['id']}.enc"
        if not p.exists():
            return
        blob = p.read_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha == st.get("answer_sha"):
            return
        data = json.loads(draftbox.unseal_text(blob, self.token))
        st["answer_sha"] = sha
        if data["id"] != st["id"]:
            return self.save(st)
        st["handled"] = str(max(int(st["handled"]), int(data["handled_upto"])))
        st["pending"] = None
        if data.get("cancel"):
            st["status"] = "cancelled"
        self.save(st)
        if data.get("cancel"):
            self.retire(st["current"], "🚫 この投稿は取りやめました。")
            return self.say(st, data["answer"][:1900])
        self.say(st, data["answer"][:1800] + self.still_valid(st))

    # ---- 返信を Claude に渡す ----

    def replies(self, st, channel_messages):
        in_thread = self.discord.messages_after(st["thread"], st["handled"])
        direct = [m for m in channel_messages if int(m["id"]) > int(st["handled"])
                  and (m.get("message_reference") or {}).get("message_id") in st["messages"]]
        found = {m["id"]: m for m in in_thread + direct
                 if not m["author"].get("bot") and m.get("type", 0) in (0, 19)}
        return [found[k] for k in sorted(found, key=int)]

    def handle_replies(self, st, replies):
        """対応していない返信があれば True（その間は投稿しない）。"""
        if not replies:
            return False
        newest = replies[-1]["id"]
        p = st.get("pending")
        if p and not p.get("failed") and now() - dt.datetime.fromisoformat(p["at"]) < CLAUDE_TIMEOUT:
            return True
        if p and p.get("failed") and int(newest) <= int(p["upto"]):
            return True
        if now() - message_time(newest) < REPLY_SETTLE:
            return True
        tries = p["tries"] + 1 if p and not p.get("failed") else 1
        ok = tries <= 2 and self.ask_claude(st, replies)
        st["pending"] = {"upto": newest, "at": now().isoformat(), "tries": tries, "failed": not ok}
        self.save(st)
        if not ok:
            self.say(st, "⚠️ 返信を反映できませんでした。このままでは投稿しません。もう一度返信するか、"
                         "Claude のプロジェクトで直してください。")
        elif tries == 1:
            self.say(st, "✍️ 確認しています。できたらこのスレッドに返します。")
        return True

    def ask_claude(self, st, replies):
        token = os.environ.get("CLAUDE_FIRE_TOKEN")
        if not token:
            print("CLAUDE_FIRE_TOKEN が未設定です", file=sys.stderr)
            return False
        _, meta, files = self.open_draft(st["id"])
        body = {
            "draft": {k: meta.get(k) for k in draftbox.CONTENT_KEYS + ("images", "video", "cover", "preview", "sources")},
            "base": st["content"],
            "handled_upto": replies[-1]["id"],
            "replies": [{"at": message_time(m["id"]).isoformat(timespec="minutes"),
                         "from": m["author"].get("global_name") or m["author"].get("username"),
                         "text": (m.get("content") or "")[:2000],
                         "attachments": len(m.get("attachments") or [])} for m in replies[-20:]],
            "sources": {n: files[n].decode("utf-8", "replace") for n in meta.get("sources") or []},
        }
        text = json.dumps(body, ensure_ascii=False)
        if len(text) > 65000:
            body["sources"] = {}
            text = json.dumps(body, ensure_ascii=False)
        req = urllib.request.Request(config.CLAUDE_FIRE_URL, method="POST", data=json.dumps({"text": text}).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                              "anthropic-version": "2023-06-01"})
        try:
            urllib.request.urlopen(req, timeout=60).read()
            return True
        except Exception as e:  # noqa: BLE001
            print(f"{st['id']}: Claude を呼べません ({type(e).__name__} {getattr(e, 'code', '')})", file=sys.stderr)
            return False

    # ---- ✅ と投稿 ----

    def approved(self, st):
        people = self.discord.checkers(st["current"]["channel"], st["current"]["message"])
        return bool(people & self.approvers if self.approvers else people)

    def review(self, st, channel_messages):
        if not (ROOT / "drafts" / f"{st['id']}.enc").exists():
            self.say(st, "この投稿は台帳で取り消されたので、投稿しません。")
            self.retire(st["current"], "🚫 この投稿は取りやめました。")
            st["status"] = "cancelled"
            return self.save(st)
        self.take_answer(st)
        if st["status"] not in ACTIVE:
            return
        when = draftbox.publish_time(st)
        busy = self.handle_replies(st, self.replies(st, channel_messages))
        ok = self.approved(st)
        due = when <= now()
        if ok != (st["status"] == "approved"):
            st["status"] = "approved" if ok else "waiting"
            self.save(st)
            if not ok:
                self.say(st, "✅ が外れたので、投稿を止めました。")
            elif not busy:
                self.say(st, "✅ を確認しました。" + ("まもなく投稿します。" if due else
                         f"{when:%-m/%-d}({WEEK[when.weekday()]}) {when:%H:%M} に投稿します。"))
        if not due:
            return
        if now() - when > STALE:
            st["status"] = "expired"
            self.save(st)
            return self.say(st, "⌛ 予定時刻から時間がたったので、この投稿は見送りました。出したいときは台帳の日時を直してください。")
        if ok and not busy:
            return self.publish(st)
        if not st.get("late_notice"):
            st["late_notice"] = True
            self.save(st)
            why = "返信への対応が終わっていない" if busy else "✅ がない"
            self.say(st, f"⏸ 予定時刻になりましたが、{why}ので投稿していません。"
                         f"{(when + STALE):%H:%M} までに ✅ がそろえば、すぐ投稿します。")

    def publish(self, st):
        pid = st["id"]
        sha, meta, files = self.open_draft(pid)
        if sha != st["sha"] or draftbox.content_hash(meta, files) != st["content"]:
            return  # 新しい下書きが来ている。次の周で Discord に送り直す
        work = ROOT / ".publish" / pid
        work.mkdir(parents=True, exist_ok=True)
        item, public = dict(meta), []

        def expose(name):
            rel = f"images/{pid}-{st['content'][:8]}-{len(public) + 1}.jpg"
            (ROOT / rel).write_bytes(files[name])
            public.append(rel)
            return rel

        if not meta.get("test"):
            item["images"] = [expose(n) for n in meta.get("images") or []]
            if meta.get("cover"):
                item["cover"] = expose(meta["cover"])
        if meta.get("video"):
            (work / "video.mp4").write_bytes(files[meta["video"]])
            item["video"] = str(work / "video.mp4")

        # 投稿する権利を main に記録する。ほかの変更が先に入っていたら、読み直してからやり直す
        st["status"] = "posting"
        self.write(st)
        self.commit("review", *public)
        if git("push", "origin", "HEAD:main", check=False).returncode != 0:
            git("fetch", "origin", "main")
            git("reset", "--hard", "origin/main")
            return
        publish.PUBLIC_REF = git("rev-parse", "HEAD").stdout.strip()

        if meta.get("test"):
            st["status"] = "tested"
            self.save(st)
            return self.say(st, "🧪 テスト完了です。本番ならここで Instagram に投稿します（投稿はしていません）。")
        try:
            container = publish.build_container(item)
        except Exception as e:  # noqa: BLE001
            return self.failed(st, public, e)
        try:
            media = publish.publish_container(container)
        except publish.Rejected as e:
            return self.failed(st, public, e)
        except Exception as e:  # noqa: BLE001
            print(f"{pid}: 投稿の結果が分かりません ({type(e).__name__})", file=sys.stderr)
            return self.unknown(st)
        link = publish.permalink(media)
        record = {k: meta.get(k) for k in ("id", "format", "type", "title", "publish_at", "caption")}
        record.update(images=public, media_id=media, permalink=link, posted_at=now().isoformat())
        (ROOT / "posted" / f"{pid}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        st["status"] = "posted"
        self.save(st, "posted")
        self.retire(st["current"], f"🎉 投稿しました。\n{link}")
        self.say(st, f"🎉 投稿しました。\n{link}")
        print(f"POSTED {pid}")

    def failed(self, st, public, error):
        print(f"FAILED {st['id']} ({type(error).__name__})", file=sys.stderr)
        for rel in public:
            (ROOT / rel).unlink(missing_ok=True)
        (ROOT / "failed" / f"{st['id']}.json").write_text(json.dumps(
            {"id": st["id"], "error": "Instagram への投稿に失敗しました。理由は Discord のスレッドにあります",
             "failed_at": now().isoformat()}, ensure_ascii=False, indent=2), encoding="utf-8")
        st["status"] = "failed"
        self.save(st, "failed", "images")
        reason = str(error).replace(os.environ.get("IG_ACCESS_TOKEN") or "\0", "***")[:1200]
        self.say(st, f"❌ 投稿に失敗しました（Instagram には出ていません）。\n```{reason}```")

    def unknown(self, st):
        st["status"] = "unknown"
        self.save(st)
        self.say(st, "⚠️ 投稿できたかどうかを確認できませんでした。二重投稿を防ぐため、自動ではやり直しません。"
                     "Instagram を見て、出ていなければ Claude のプロジェクトで知らせてください。")

    # ---- くり返し ----

    def states(self):
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "review").glob("*.json"))]

    def recover(self):
        """前の実行が投稿の途中で止まっていたら、やり直さずに知らせる。"""
        for st in self.states():
            if st["status"] == "posting":
                self.unknown(st)

    def guard(self, pid, fn, *args):
        try:
            fn(*args)
        except (DiscordError, OSError, CryptoError, ValueError, KeyError) as e:
            if getattr(e, "status", None) in (401, 403):
                raise SetupError("Bot のトークンか権限が足りません") from None
            if getattr(e, "status", None) == 404 and fn == self.review:
                st = self.load(pid)
                st["status"] = "cancelled"
                self.save(st)
                self.discord.send(self.channel, f"🚫 `{pid}` は確認用のメッセージかスレッドが消されたので、投稿しません。")
                return
            # 通信の失敗。この周は投稿せず、次の周でもう一度
            print(f"{pid}: {type(e).__name__} {e if isinstance(e, DiscordError) else ''}", file=sys.stderr)

    def tick(self):
        """1周。まだ見張るものがあれば True。"""
        if not self.sync():
            return True
        for f in sorted((ROOT / "drafts").glob("*.enc")):
            if draftbox.ID_RE.fullmatch(f.stem):
                self.guard(f.stem, self.take_draft, f.stem)
        active = [s for s in self.states() if s["status"] in ACTIVE]
        if active:
            oldest = min((s["handled"] for s in active), key=int)
            try:
                channel_messages = self.discord.messages_after(self.channel, oldest)
            except (DiscordError, OSError) as e:
                if getattr(e, "status", None) in (401, 403, 404):
                    raise SetupError("Bot がチャンネルを読めません") from None
                print(f"チャンネルを読めません: {type(e).__name__}", file=sys.stderr)
                return True
            for st in active:
                self.guard(st["id"], self.review, st, channel_messages)
        return any(s["status"] in ACTIVE for s in self.states())

    def publish_key(self):
        p = ROOT / "drafts" / "public_key.txt"
        key = draftbox.public_key_hex(self.token) + "\n"
        if not p.exists() or p.read_text() != key:
            p.write_text(key)
            if self.commit("drafts/public_key.txt"):
                self.push()


def channel_id():
    """送り先。指定がなければ、通知用 Webhook と同じチャンネルを使う。"""
    if os.environ.get("DISCORD_CHANNEL_ID"):
        return os.environ["DISCORD_CHANNEL_ID"].strip()
    req = urllib.request.Request(os.environ["DISCORD_WEBHOOK_URL"].strip(), headers={"User-Agent": "hidamari-insta-autopost"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["channel_id"]


def send_notices():
    try:
        notify.main()
    except OSError as e:
        print(f"通知を送れません: {type(e).__name__}", file=sys.stderr)
    git("add", "-A", "--", "notify")
    return git("diff", "--cached", "--quiet", check=False).returncode != 0


def main():
    git("config", "user.name", "hidamari-bot")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    deadline = now() + BUDGET
    token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    bot = Bot(token, channel_id() if token else None)
    if token:
        bot.publish_key()
        bot.recover()
    else:
        print("DISCORD_BOT_TOKEN が未設定のため、承認と投稿はしません（通知だけ送ります）", file=sys.stderr)
    while True:
        busy = bot.tick() if token else False
        if send_notices():
            git("commit", "-m", "通知の結果を記録 [skip ci]")
            bot.push()
        if not busy:
            print("見張る下書きはありません。終了します")
            return
        if now() > deadline:
            subprocess.run(["gh", "workflow", "run", "autopost.yml", "--ref", "main",
                            "--repo", os.environ["GITHUB_REPOSITORY"]], check=True)
            print("時間なので、次の実行に引き継ぎます")
            return
        time.sleep(TICK)


if __name__ == "__main__":
    try:
        main()
    except SetupError as e:
        if os.environ.get("GITHUB_OUTPUT"):  # 設定を直すまで自動で再開しない
            with open(os.environ["GITHUB_OUTPUT"], "a") as out:
                out.write("retry=no\n")
        sys.exit(f"設定を確認してください: {e}")
