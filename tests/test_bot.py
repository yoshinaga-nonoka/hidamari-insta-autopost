"""承認の仕組みのテスト。偽の Discord・Instagram・Claude と、手元の git リポジトリだけを使う。

実行: python3 -m unittest discover tests
"""
import datetime as dt
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import bot  # noqa: E402
import discord  # noqa: E402
import draftbox  # noqa: E402
import intake  # noqa: E402
import publish  # noqa: E402

TOKEN = "test-bot-token"
KEY = draftbox.public_key_hex(TOKEN)
JST = draftbox.JST
T0 = dt.datetime(2027, 1, 10, 9, 0, tzinfo=JST)
JPG = b"\xff\xd8\xff" + b"0" * 50


class FakeDiscord:
    def __init__(self, clock):
        self.clock, self.msgs, self.checks, self.seq = clock, {}, {}, 0
        self.fail_thread = None

    def new(self, channel, text, who, **kw):
        self.seq += 1
        ms = int(self.clock().timestamp() * 1000) - 1420070400000
        m = {"id": str((ms << 22) + self.seq), "channel_id": channel, "content": text, "type": 0,
             "author": {"username": who, "bot": who == "BOT"}, **kw}
        self.msgs[m["id"]] = m
        return m

    def send(self, channel, text, embed=None, files=None, mentions=()):
        return self.new(channel, text, "BOT", embed=embed, files=files, mentions=list(mentions))

    def edit(self, channel, message, text):
        self.msgs[message]["content"] = text

    def delete(self, channel, message):
        del self.msgs[message]

    def start_thread(self, channel, message, name):
        if self.fail_thread:
            raise discord.DiscordError(self.fail_thread)
        return message

    def add_check(self, channel, message):
        pass

    def remove_check(self, channel, message):
        pass

    def checkers(self, channel, message):
        if message not in self.msgs:
            raise discord.DiscordError(404)
        return set(self.checks.get(message, ()))

    def messages_after(self, channel, after):
        return [m for i, m in sorted(self.msgs.items(), key=lambda x: int(x[0]))
                if m["channel_id"] == channel and int(i) > int(after)]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        self.remote, self.root, self.claude = base / "remote.git", base / "actions", base / "claude"
        self.sh(base, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.sh(base, "clone", "-q", str(self.remote), str(self.claude))
        self.sh(self.claude, "checkout", "-q", "-B", "main")
        for d in ("drafts", "review", "posted", "failed", "images", "notify", "collect"):
            (self.claude / d).mkdir()
            (self.claude / d / ".gitkeep").touch()
        self.push()
        self.sh(base, "clone", "-q", str(self.remote), str(self.root))
        self.time = T0
        self.ig, self.fires = [], []
        self.publish_error = None
        for p in (mock.patch.object(bot, "ROOT", self.root), mock.patch.object(bot, "now", lambda: self.time),
                  mock.patch.object(publish, "build_container", self.build),
                  mock.patch.object(publish, "publish_container", self.publish_container),
                  mock.patch.object(publish, "permalink", lambda m: "https://instagram.test/p/1"),
                  mock.patch.object(bot.time, "sleep", lambda s: None),
                  mock.patch.object(bot.sys, "stderr", io.StringIO()),
                  mock.patch("builtins.print"),
                  mock.patch.dict(bot.os.environ, {"CLAUDE_FIRE_TOKEN": "x", "DISCORD_APPROVER_IDS": ""}),
                  mock.patch.object(bot.urllib.request, "urlopen", self.fire)):
            p.start()
            self.addCleanup(p.stop)
        self.bot = bot.Bot(TOKEN, "chan")
        self.d = self.bot.discord = FakeDiscord(lambda: self.time)

    # --- 道具 ---
    def sh(self, cwd, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)
        if args[0] == "clone":
            for k, v in (("user.name", "t"), ("user.email", "t@t")):
                subprocess.run(["git", "config", k, v], cwd=args[-1], check=True)

    def push(self):
        self.sh(self.claude, "add", "-A")
        self.sh(self.claude, "commit", "-q", "-m", "c")
        if subprocess.run(["git", "rev-parse", "origin/main"], cwd=self.claude, capture_output=True).returncode == 0:
            self.sh(self.claude, "pull", "-q", "--rebase", "origin", "main")
        self.sh(self.claude, "push", "-q", "origin", "HEAD:main")

    def draft(self, **kw):
        meta = {"id": "p1", "format": "feed", "type": "お知らせ", "title": "秘密の見出し",
                "publish_at": "2027-01-10T12:00:00+09:00", "caption": "秘密の本文 #a", "images": ["1.jpg"],
                "sources": ["post.html"], **kw}
        blob = draftbox.seal(meta, {"1.jpg": JPG, "post.html": b"<p>x</p>"}, KEY)
        (self.claude / "drafts" / "p1.enc").write_bytes(blob)
        self.push()

    def answer(self, **kw):
        blob = draftbox.seal_text(json.dumps({"id": "p1", **kw}), KEY)
        (self.claude / "drafts/answers").mkdir(exist_ok=True)
        (self.claude / "drafts/answers/p1.enc").write_bytes(blob)
        self.push()

    def build(self, item):
        self.assertTrue(all((self.root / i).exists() for i in item["images"]))
        return "c1"

    def publish_container(self, container):
        # 公開の前に「投稿中」が main に記録されていること
        out = subprocess.run(["git", "show", "main:review/p1.json"], cwd=self.remote, capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)["status"], "posting")
        self.ig.append(container)
        if self.publish_error:
            raise self.publish_error
        return "m1"

    def fire(self, req, timeout=0):
        self.fires.append(json.loads(json.loads(req.data)["text"]))
        return io.BytesIO(b"{}")

    def tick(self, minutes=1):
        self.time += dt.timedelta(minutes=minutes)
        return self.bot.tick()

    @property
    def st(self):
        return self.bot.load("p1")

    def check(self, message=None):
        self.d.checks[message or self.st["current"]["message"]] = {"nonoka"}

    def said(self):
        return "\n".join(m["content"] for m in self.d.msgs.values())


class BotTest(Base):
    def test_posts_once_after_check(self):
        self.draft()
        self.tick()
        self.check()
        self.tick()
        self.assertEqual(self.st["status"], "approved")
        self.assertEqual(self.ig, [])           # 予定時刻より前には出さない
        self.time = T0.replace(hour=12)
        self.assertFalse(self.tick())
        for _ in range(3):
            self.tick()
        self.assertEqual(self.ig, ["c1"])
        self.assertTrue((self.root / "posted/p1.json").exists())
        self.draft(caption="もう一度")          # 同じIDは作り直しても出さない
        self.tick()
        self.check()
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_approved_in_claude_posts_without_discord(self):
        self.draft(approved_in="claude", format="story", caption=None, publish_at="2027-01-11T18:00:00+09:00")
        self.assertFalse(self.tick())           # まだ先なので、動き続けない
        self.assertEqual(self.st["status"], "approved")
        self.time = T0 + dt.timedelta(days=1)   # 9:00。12時間前を切ったら見張る
        self.assertTrue(self.tick())
        self.assertEqual(self.ig, [])
        self.time = self.time.replace(hour=18)
        self.tick()
        self.tick()
        self.assertEqual(self.ig, ["c1"])
        self.assertEqual(self.st["status"], "posted")
        self.assertEqual(self.d.msgs, {})

    def test_approved_in_claude_cancel_and_failure(self):
        self.draft(approved_in="claude")
        self.tick()
        (self.claude / "drafts/p1.enc").unlink()
        self.push()
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual((self.ig, self.st["status"], self.d.msgs), ([], "cancelled", {}))

    def test_approved_in_claude_tells_failure(self):
        self.publish_error = publish.Rejected("x")
        self.draft(approved_in="claude")
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual(self.st["status"], "failed")
        self.assertIn("失敗", self.said())

    def test_never_posts_without_check(self):
        self.draft()
        for _ in range(12):
            self.tick(60)
        self.assertEqual(self.ig, [])
        self.assertEqual(self.st["status"], "expired")

    def test_late_check_posts(self):
        self.draft()
        self.tick()
        self.time = T0.replace(hour=13)
        self.tick()
        self.assertEqual(self.ig, [])
        self.check()
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_valid_hours_keeps_waiting(self):
        self.draft(valid_hours=168)
        self.tick()
        self.time = T0.replace(day=13)
        self.tick()
        self.check()
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_check_removed_stops(self):
        self.draft()
        self.tick()
        self.check()
        self.tick()
        self.d.checks.clear()
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual(self.ig, [])

    def test_change_needs_new_check(self):
        self.draft()
        self.tick()
        first = self.st["current"]["message"]
        self.check()
        self.tick()
        self.draft(caption="直した本文")
        self.time = T0.replace(hour=12)
        self.tick()                             # 前の案の ✅ は残っているが、効かない
        self.assertNotEqual(self.st["current"]["message"], first)
        self.assertIn("前の案", self.d.msgs[first]["content"])
        self.assertEqual(self.ig, [])
        self.check()
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_time_change_needs_new_check(self):
        self.draft()
        self.tick()
        self.check()
        self.draft(publish_at="2027-01-10T09:03:00+09:00")
        self.tick(5)
        self.assertEqual(self.ig, [])

    def test_reply_round_trip(self):
        self.draft()
        self.tick()
        self.check()
        self.tick()
        r = self.d.new(self.st["thread"], "日付を直して", "nonoka")
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual(len(self.fires), 1)
        self.assertEqual(self.fires[0]["replies"][0]["text"], "日付を直して")
        self.assertEqual(self.fires[0]["sources"], {"post.html": "<p>x</p>"})
        self.tick()
        self.assertEqual((len(self.fires), self.ig), (1, []))  # ✅ があっても、返信に答えるまで出さない
        self.draft(caption="直した", answer="直しました", handled_upto=r["id"], base=self.fires[0]["base"])
        self.tick()
        self.assertIn("直しました", self.said())
        self.assertEqual(self.ig, [])
        self.check()
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_answer_without_change_keeps_check(self):
        self.draft()
        self.tick()
        self.check()
        self.tick()
        r = self.d.new("chan", "ありがとう", "nonoka", message_reference={"message_id": self.st["current"]["message"]})
        self.tick()
        self.answer(answer="どういたしまして", handled_upto=r["id"])
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual(self.ig, ["c1"])

    def test_claude_down_holds(self):
        self.draft()
        self.tick()
        self.check()
        self.d.new(self.st["thread"], "直して", "nonoka")
        with mock.patch.object(bot.urllib.request, "urlopen", side_effect=OSError):
            self.tick(5)
        self.assertIn("反映できませんでした", self.said())
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual((self.ig, self.fires), ([], []))
        self.d.new(self.st["thread"], "もう一度", "nonoka")
        self.tick(2)
        self.tick(2)
        self.assertEqual([r["text"] for r in self.fires[0]["replies"]], ["直して", "もう一度"])

    def test_cancel(self):
        self.draft()
        self.tick()
        self.check()
        (self.claude / "drafts/p1.enc").unlink()
        self.push()
        self.time = T0.replace(hour=12)
        self.assertFalse(self.tick())
        self.assertEqual((self.ig, self.st["status"]), ([], "cancelled"))

    def test_cancel_by_reply(self):
        self.draft()
        self.tick()
        self.check()
        r = self.d.new(self.st["thread"], "やっぱりやめる", "nonoka")
        self.tick(2)
        self.answer(answer="取りやめました", handled_upto=r["id"], cancel=True)
        self.time = T0.replace(hour=12)
        self.assertFalse(self.tick())
        self.assertEqual((self.ig, self.st["status"]), ([], "cancelled"))

    def test_deleted_message_stops(self):
        self.draft()
        self.tick()
        self.d.msgs.clear()
        self.assertFalse(self.tick())
        self.assertEqual(self.st["status"], "cancelled")

    def test_unknown_result_is_not_retried(self):
        self.draft()
        self.tick()
        self.check()
        self.publish_error = TimeoutError()
        self.time = T0.replace(hour=12)
        self.tick()
        self.tick()
        self.assertEqual((len(self.ig), self.st["status"]), (1, "unknown"))

    def test_crash_while_posting_is_not_retried(self):
        self.draft()
        self.tick()
        self.check()
        self.publish_error = KeyboardInterrupt()
        self.time = T0.replace(hour=12)
        with self.assertRaises(KeyboardInterrupt):
            self.tick()
        self.bot.recover()                      # 次の実行の始まり
        self.tick()
        self.assertEqual((len(self.ig), self.st["status"]), (1, "unknown"))

    def test_does_not_post_if_claim_cannot_be_recorded(self):
        self.draft()
        self.tick()
        self.check()
        self.tick()
        real = bot.git

        def racing(*args, **kw):
            if args[0] == "push" and not getattr(self, "raced", False):
                self.raced = True
                self.draft(caption="直前に入った変更")
            return real(*args, **kw)
        self.time = T0.replace(hour=12)
        with mock.patch.object(bot, "git", racing):
            self.tick()
        self.assertTrue(self.raced)
        self.assertEqual(self.ig, [])
        self.tick()                             # 変更後の案が送られ、新しい ✅ を待つ
        self.tick()
        self.assertEqual((self.ig, self.st["status"]), ([], "waiting"))

    def test_rejected_can_be_retried_with_new_check(self):
        self.draft()
        self.tick()
        self.check()
        self.publish_error = publish.Rejected("Graph API 400")
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual(self.st["status"], "failed")
        self.assertEqual(list((self.root / "images").glob("*.jpg")), [])
        self.publish_error = None
        self.draft()
        self.tick()
        self.assertEqual((len(self.ig), self.st["status"]), (1, "waiting"))

    def test_dry_run(self):
        self.draft(test=True)
        self.tick()
        self.check()
        self.time = T0.replace(hour=12)
        self.tick()
        self.assertEqual((self.ig, self.st["status"]), ([], "tested"))

    def test_nothing_secret_in_public_repo(self):
        self.draft()
        self.tick()
        self.d.new(self.st["thread"], "ないしょの返信", "nonoka")
        self.tick(2)
        dump = subprocess.run(["git", "log", "-p", "--text", "main"], cwd=self.remote, capture_output=True).stdout
        for word in ("秘密の見出し", "秘密の本文", "ないしょの返信", "nonoka", TOKEN):
            self.assertNotIn(word.encode(), dump)
            self.assertNotIn(json.dumps(word)[1:-1].encode(), dump)

    def test_missing_permission_stops_without_spam(self):
        self.draft()
        self.d.fail_thread = 403
        with self.assertRaises(bot.SetupError):
            self.tick()
        self.assertEqual(self.d.msgs, {})

    def test_approver_list(self):
        self.bot.approvers = {"owner"}
        self.draft()
        self.tick()
        self.check()
        self.tick()
        self.assertEqual(self.st["status"], "waiting")

    def test_old_base_is_shown_with_warning(self):
        self.draft()
        self.tick()
        self.draft(caption="古い案から直した", base="zzz", answer="直しました")
        self.tick()
        self.assertIn("別の変更と重なりました", self.said())

    def test_validation(self):
        for bad in ({"caption": "#a #b #c #d"}, {"images": []}, {"caption": ""}, {"images": ["post.html"]}):
            with self.assertRaises(ValueError):
                self.draft(**bad)


class CollectTest(Base):
    """素材集め。"""
    CID = "collect-1"

    def ask(self, **kw):
        data = {"id": self.CID, "title": "素材", "text": "秘密のラインナップ", "until": "2027-01-12T18:00:00+09:00",
                "items": [{"id": "p1", "label": "秘密の見出し"}], **kw}
        draftbox.validate_collect(data)
        (self.claude / "collect" / f"{self.CID}.enc").write_bytes(draftbox.seal_text(json.dumps(data), KEY))
        self.push()

    @property
    def cst(self):
        return self.bot.load(self.CID, "collect")

    def photo(self):
        from PIL import Image
        out = io.BytesIO()
        exif = Image.Exif()
        exif[0x010E] = "SECRET-PLACE"
        Image.new("RGB", (3000, 1000), "red").save(out, "JPEG", exif=exif)
        return out.getvalue()

    def send(self, text, **kw):
        return self.d.new(self.cst["thread"], text, "nonoka", **kw)

    def reply_answer(self, **kw):
        blob = draftbox.seal_text(json.dumps({"id": self.CID, **kw}), KEY)
        (self.claude / "drafts/answers").mkdir(exist_ok=True)
        (self.claude / f"drafts/answers/{self.CID}.enc").write_bytes(blob)
        self.push()

    def test_collect_round_trip(self):
        self.ask()
        self.assertTrue(self.tick())
        self.tick()
        self.assertEqual(self.said().count("秘密のラインナップ"), 1)
        files = [{"url": "https://cdn.discordapp.com/a"}, {"url": "https://evil.test/b"}]
        r = self.send("ないしょの返信", attachments=files)
        with mock.patch.object(intake.urllib.request, "urlopen", lambda q, timeout=0: io.BytesIO(self.photo())
                               if "discordapp" in q.full_url else self.fire(q)):
            self.tick(1)
            self.assertEqual(self.fires, [])    # 続きの写真を少し待つ
            self.tick(1)
            self.tick(1)
        self.assertEqual(len(self.fires), 1)
        got = self.fires[0]
        self.assertEqual((got["kind"], got["handled_upto"], got["earlier_files"]), ("collect", r["id"], []))
        self.assertEqual(got["replies"][0]["unreadable_files"], 1)
        ref, = got["replies"][0]["files"]
        self.sh(self.claude, "pull", "-q", "origin", "main")   # 呼び出した時点で Claude が読める
        jpg = draftbox.unseal_photo(ref, self.claude)
        self.assertNotIn(b"SECRET-PLACE", jpg)
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(jpg)).size, (2160, 720))
        late = self.send("あとから届いた分")
        self.reply_answer(answer="受け取りました", text="そろった一覧", handled_upto=r["id"], done=True)
        self.assertTrue(self.tick(2))           # 待つ間に届いた返信があるので、まだ閉じない
        self.assertEqual(self.fires[1]["replies"][0]["text"], "あとから届いた分")
        self.assertEqual(self.fires[1]["earlier_files"], [ref])
        self.assertIn("そろった一覧", self.said())
        self.reply_answer(answer="全部そろいました", handled_upto=late["id"], done=True)
        self.assertFalse(self.tick())
        self.assertEqual(self.cst["status"], "done")
        dump = subprocess.run(["git", "log", "-p", "--text", "main"], cwd=self.remote, capture_output=True).stdout
        for word in ("秘密のラインナップ", "ないしょの返信", "nonoka", ref.split("#")[1]):
            self.assertNotIn(word.encode(), dump)
            self.assertNotIn(json.dumps(word)[1:-1].encode(), dump)

    def test_import_month_from_channel(self):
        real, self.time = self.time, dt.datetime(2026, 11, 30, 23, 0, tzinfo=JST)
        a = [{"url": "https://cdn.discordapp.com/a"}]
        self.d.new("src", "11月のセット", "nonoka", attachments=a)
        self.time = dt.datetime(2026, 12, 5, tzinfo=JST)
        self.d.new("123", "焼き鮭セット", "nonoka", attachments=a)
        self.time = dt.datetime(2027, 1, 1, tzinfo=JST)
        self.d.new("123", "1月のセット", "nonoka", attachments=a)
        self.time = real
        src = {"channel": "123", "from": "2026-12-01T00:00:00+09:00", "to": "2027-01-01T00:00:00+09:00"}
        self.ask(items=[{"id": "p1", "label": "まとめ", "source": src}])
        with mock.patch.object(intake.urllib.request, "urlopen", lambda q, timeout=0: io.BytesIO(self.photo())
                               if "discordapp" in q.full_url else self.fire(q)):
            for _ in range(4):
                self.tick()
            post, = self.fires[0]["channel_posts"]["p1"]
            self.assertEqual((len(self.fires), post["text"], len(post["files"])), (1, "焼き鮭セット", 1))
            r = self.send("返信")
            self.tick(2)
            self.assertEqual(len(self.fires), 1)    # 取り込みの答えが先
            self.reply_answer(answer="1枚選びました", handled_upto=self.fires[0]["handled_upto"])
            self.tick(2)
            self.tick()
        self.assertEqual([f["handled_upto"] for f in self.fires][1:], [r["id"]])
        self.assertEqual(self.fires[1]["channel_posts"], {})

    def test_import_unreadable_channel_does_not_stop_posts(self):
        src = {"channel": "123", "from": "2026-12-01T00:00:00+09:00", "to": "2027-01-01T00:00:00+09:00"}
        self.ask(items=[{"id": "p1", "label": "まとめ", "source": src}])
        real = self.d.messages_after

        def denied(channel, after):
            if channel == "123":
                raise discord.DiscordError(403)
            return real(channel, after)
        self.d.messages_after = denied
        self.tick()
        self.tick()
        self.assertEqual(self.said().count("取り込めませんでした"), 1)
        self.send("代わりの写真")
        self.tick(2)
        self.assertEqual(self.fires[0]["replies"][0]["text"], "代わりの写真")

    def test_new_code_hands_over_before_processing(self):
        self.tick()
        (self.claude / "scripts").mkdir()
        (self.claude / "scripts/x.py").write_text("1")
        self.ask()
        self.assertTrue(self.tick())
        self.assertTrue(self.bot.outdated)
        self.assertEqual(self.d.msgs, {})

    def test_collect_closes_at_deadline(self):
        self.ask()
        self.tick()
        self.time = T0 + dt.timedelta(days=4)
        self.assertFalse(self.tick())
        self.assertEqual(self.cst["status"], "closed")

    def test_collect_deleted_thread_does_not_stop_posts(self):
        self.ask()
        self.draft()
        self.tick()
        self.check()
        thread, real = self.cst["thread"], self.d.messages_after

        def gone(channel, after):
            if channel == thread:
                raise discord.DiscordError(404)
            return real(channel, after)
        self.d.messages_after = gone
        self.time = T0.replace(hour=12)
        self.assertFalse(self.tick())
        self.assertEqual((self.ig, self.cst["status"]), (["c1"], "closed"))

    def test_collect_claude_down_then_retry(self):
        self.ask()
        self.tick()
        self.send("写真です")
        with mock.patch.object(bot.urllib.request, "urlopen", side_effect=OSError):
            self.tick(5)
        self.assertIn("反映できませんでした", self.said())
        self.send("もう一度")
        self.tick(2)
        self.assertEqual(len(self.fires[0]["replies"]), 2)


class NoticeTest(unittest.TestCase):
    def test_sealed_notice(self):
        blob = draftbox.seal_text("まとめ", KEY)
        self.assertNotIn("まとめ".encode(), blob)
        self.assertEqual(draftbox.unseal_text(blob, TOKEN), "まとめ")


class MultipartTest(unittest.TestCase):
    def test_upload_body(self):
        body, ctype = discord._multipart({"content": "あ"}, [("1.jpg", JPG)])
        import email
        m = email.message_from_bytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + body)
        a, b = m.get_payload()
        self.assertEqual(json.loads(a.get_payload(decode=True)), {"content": "あ"})
        self.assertEqual((b.get_filename(), b.get_payload(decode=True)), ("1.jpg", JPG))


if __name__ == "__main__":
    unittest.main()


class FooterTest(unittest.TestCase):
    def test_footer_goes_between_body_and_tags(self):
        text = draftbox.footer()
        self.assertIn("北大生が営む", text)
        got = draftbox.with_footer("見出し\n\n本文です。\n\n#a #b #c")
        self.assertEqual(got, f"見出し\n\n本文です。\n\n{text}\n\n#a #b #c")
        self.assertEqual(draftbox.with_footer(got), got)          # 二重に入れない
        self.assertEqual(draftbox.with_footer("本文"), f"本文\n\n{text}")
        self.assertEqual(draftbox.with_footer("", "story"), "")
        self.assertEqual(draftbox.with_footer("x", "story"), "x")
