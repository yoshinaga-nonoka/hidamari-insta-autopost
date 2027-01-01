"""シフト希望の仕組みのテスト。実行: python3 -m unittest discover tests"""
import datetime as dt
import json
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "design"))
from test_bot import KEY, T0, TOKEN, Base, FakeDiscord  # noqa: E402
import assign  # noqa: E402
import draftbox  # noqa: E402
import month_calendar  # noqa: E402
import shift  # noqa: E402

SID = "shift-2027-02"
URL = "https://forms.test/himitsu-form"


class ShiftTest(Base):
    def setUp(self):
        super().setUp()
        (self.claude / "shift/answers").mkdir(parents=True)
        self.bot = shift.ShiftBot(TOKEN, "chan")
        self.d = self.bot.discord = FakeDiscord(lambda: self.time)

    def tick(self, minutes=1):
        self.time += dt.timedelta(minutes=minutes)
        return self.bot.tick(self.time + dt.timedelta(hours=5))

    @property
    def st(self):
        return self.bot.load(SID, "shift")

    def request(self, **kw):
        data = {"id": SID, "title": "2月のシフト希望", "text": "2月の希望をお願いします " + URL, "url": URL,
                "until": "2027-01-17T21:00:00+09:00", "remind_at": "2027-01-15T18:00:00+09:00", **kw}
        shift.validate_request(data)
        (self.claude / f"shift/{SID}.enc").write_bytes(draftbox.seal_text(json.dumps(data), KEY))
        self.push()

    def reply(self, **kw):
        data = {"id": SID, **kw}
        shift.validate_answer(data)
        (self.claude / f"shift/answers/{SID}.enc").write_bytes(draftbox.seal_text(json.dumps(data), KEY))
        self.push()

    def to_proposal(self):
        self.request()
        self.tick()
        self.time = T0.replace(day=17, hour=21, minute=15)
        self.tick()
        self.reply(proposal="2/6 K:ひみつさん", handled_upto=self.fires[-1]["handled_upto"])
        self.tick()

    def test_round_trip(self):
        self.request()
        self.assertFalse(self.tick())                     # 受付中は見張り続けない
        self.assertFalse(self.tick())
        note = self.d.new(self.st["thread"], "13日は午後だけ", "himitsu")
        self.time = T0.replace(day=15, hour=18)
        self.tick()
        self.tick()
        self.assertEqual(self.said().count("⏰"), 1)
        self.time = T0.replace(day=17, hour=21)
        self.assertTrue(self.tick())
        self.assertEqual(self.fires, [])                  # フォームが締まるのを待つ
        self.assertTrue(self.tick(12))
        self.assertTrue(self.tick())
        got, = self.fires
        self.assertEqual((got["kind"], got["step"], got["handled_upto"]), ("shift", "collect", note["id"]))
        self.assertEqual(got["comments"][0]["text"], "13日は午後だけ")

        self.reply(proposal="2/6 K:ひみつさん", handled_upto=note["id"])
        self.tick()
        first = self.st["proposal"]
        self.assertIn("2月のシフト案", self.d.msgs[first]["content"])
        r = self.d.new(self.st["thread"], "6日は代わって", "abc")
        self.d.checks[first] = {"nonoka"}
        self.tick()
        self.tick()
        self.assertEqual((self.st["status"], self.fires[-1]["step"]), ("waiting", "revise"))  # 返信があるうちは確定しない
        self.reply(proposal="2/6 K:べつの人", answer="直しました", handled_upto=r["id"])
        self.tick()
        self.assertEqual(self.st["status"], "waiting")    # 前の案の ✅ は効かない
        self.assertNotEqual(self.st["proposal"], first)
        self.d.checks[self.st["proposal"]] = {"nonoka"}
        self.assertTrue(self.tick())
        self.assertEqual((self.st["status"], self.fires[-1]["step"], len(self.fires)), ("confirming", "confirm", 3))
        self.reply(answer="カレンダーの下書きを送りました", done=True, handled_upto=r["id"])
        self.assertFalse(self.tick())
        self.assertEqual(self.st["status"], "done")
        self.assertEqual(self.ig, [])
        log = subprocess.run(["git", "log", "-p", "--all"], cwd=self.remote, capture_output=True).stdout.decode(errors="replace")
        for secret in ("himitsu", "ひみつ", "午後だけ", "希望をお願い", "forms.test"):
            self.assertNotIn(secret, log)                 # 公開リポジトリに名前と希望を残さない

    def test_thread_failure_leaves_nothing_and_retries(self):
        self.request()
        self.d.fail_thread = 500
        self.tick()
        self.assertEqual((self.d.msgs, self.st), ({}, None))
        self.d.fail_thread = None
        self.tick()
        self.assertEqual(self.st["status"], "open")

    def test_late_request_is_not_sent(self):
        self.request()
        self.time = T0.replace(day=17, hour=21)
        self.tick()                                       # 締め切り後に初めて見つけたお願いは出さない
        self.assertEqual((self.st["status"], self.d.msgs), ("closed", {}))

    def test_no_answer_retries_once(self):
        self.request()
        self.tick()
        self.time = T0.replace(day=17, hour=21, minute=15)
        self.tick()
        self.tick(30)
        self.assertEqual(len(self.fires), 2)
        self.assertFalse(self.tick(30))
        self.assertFalse(self.tick(30))
        self.assertEqual((len(self.fires), self.said().count("自動の処理が止まりました")), (2, 1))

    def test_answer_only_keeps_check(self):
        self.to_proposal()
        r = self.d.new(self.st["thread"], "なぜ？", "abc")
        self.d.checks[self.st["proposal"]] = {"nonoka"}
        self.tick()
        self.tick()
        self.reply(answer="希望が1人だけだったためです", handled_upto=r["id"])
        self.tick()
        self.assertEqual(self.st["status"], "confirming")

    def test_old_proposal_ignored_while_confirming(self):
        self.to_proposal()
        self.d.checks[self.st["proposal"]] = {"nonoka"}
        self.tick()
        self.reply(proposal="遅れて届いた案", handled_upto=self.st["handled"])
        self.tick()
        self.assertEqual(self.st["status"], "confirming")
        self.assertNotIn("遅れて届いた案", self.said())

    def test_request_needs_form_url(self):
        with self.assertRaises(ValueError):
            self.request(text="URLを書き忘れた")


class AssignTest(unittest.TestCase):
    def test_fills_every_role_with_willing_people(self):
        people = [{"name": "a", "ok": ["1", "2"], "roles": {"K": 3}}, {"name": "b", "ok": ["1", "2"], "roles": {"D": 3, "K": 1}},
                  {"name": "c", "ok": ["1"], "maybe": ["2"], "roles": {"H": 2}}, {"name": "d", "ok": ["2"], "roles": {"H": 1}}]
        r = assign.solve({"days": ["1", "2"], "people": people})
        self.assertEqual(r["shift"], {"1": {"K": "a", "D": "b", "H": "c"}, "2": {"K": "a", "D": "b", "H": "d"}})
        self.assertEqual(r["warnings"], [])

    def test_gap_is_reported_not_invented(self):
        r = assign.solve({"days": ["1"], "people": [{"name": "a", "ok": ["1"], "roles": {"K": 1, "H": 1}}, {"name": "b", "roles": {"D": 1}}]})
        self.assertEqual(len(r["shift"]["1"]), 1)
        self.assertEqual(len(r["warnings"]), 1)

    def test_fixed_and_max(self):
        people = [{"name": "a", "ok": ["1", "2"], "roles": {"K": 9}, "max": 1}, {"name": "b", "maybe": ["1", "2"], "roles": {"K": 1}}]
        r = assign.solve({"days": ["1", "2"], "people": people, "fixed": {"2": {"K": "a"}}})
        self.assertEqual((r["shift"]["1"]["K"], r["shift"]["2"]["K"]), ("b", "a"))


class CalendarTest(unittest.TestCase):
    def test_marks_days(self):
        h = month_calendar.build({"year": 2027, "month": 2, "open": [6, 7], "close": [13], "holidays": [11],
                                  "events": {"7": {"name": "夜喫茶", "time": "17:00-21:00"}}}, "x")
        self.assertEqual((h.count('class="logo"'), h.count('class="close"'), h.count('class="c"') + h.count('class="c ev"')), (2, 1, 28))
        self.assertIn("2/7（日） 夜喫茶", h)

    def test_rejects_conflicts(self):
        for bad in ({"open": []}, {"open": [30]}, {"open": [6], "close": [6]}, {"open": [6], "events": {"7": {"name": "x"}}}):
            with self.assertRaises(ValueError):
                month_calendar.build({"year": 2027, "month": 2, **bad}, "x")


if __name__ == "__main__":
    unittest.main()
