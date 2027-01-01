"""シフト希望の仕組みのテスト。実行: python3 -m unittest discover tests"""
import datetime as dt
import json
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "design"))
from test_bot import KEY, T0, TOKEN, Base, FakeDiscord  # noqa: E402
import assign  # noqa: E402
import draftbox  # noqa: E402
import members  # noqa: E402
import month_calendar  # noqa: E402
import sheets  # noqa: E402
import shift  # noqa: E402
from discord import DiscordError  # noqa: E402

SID = "shift-2027-02"
URL = "https://forms.test/himitsu-form"
SHEET = "himitsu-sheet-id-0123456789"
HR, AOI, NEWBIE = "111111111111111111", "222222222222222222", "333333333333333333"


class ShiftTest(Base):
    def setUp(self):
        super().setUp()
        (self.claude / "shift/answers").mkdir(parents=True)
        (self.claude / "members").mkdir()
        (self.claude / "members/.gitkeep").touch()
        self.seal("shift/settings.enc", {"sheet": SHEET, "channel": "all"})
        self.time = T0.replace(day=1)
        self.bot = shift.ShiftBot(TOKEN, "chan")
        self.d = self.bot.discord = FakeDiscord(lambda: self.time)
        self.d.call = self.discord_call
        self.guild = [{"joined_at": "2026-01-01T00:00:00+00:00", "user": {"id": HR, "username": "himitsu_hr"}},
                      {"joined_at": "2026-01-01T00:00:00+00:00", "user": {"id": AOI, "username": "aoi"}}]
        self.live = True
        self.tabs = {sheets.ROLES: [["", "経理", "ほか"], ["", "人事", "ひみつ人事"]],
                     sheets.ENTRY: [["対象月", ""], ["メンバー登録フォーム（自動）", "https://forms.test/join?entry.1=DISCORD_ID"]],
                     sheets.MEMBERS: [list(members.HEADER) + ["担当"], ["1", "ひみつ人事", "@Himitsu_HR", ""], ["1", "ひみつ葵", AOI, ""]],
                     sheets.ANSWERS: [list(shift.ANSWER_HEADER)]}
        for p in (mock.patch.object(sheets, "rows", lambda sid, tab: self.tabs[tab]),
                  mock.patch.object(sheets, "form_open", lambda url, month: self.live)):
            p.start()
            self.addCleanup(p.stop)

    def discord_call(self, method, path, payload=None):
        if "/members/search" in path:
            return [m for m in self.guild if m["user"]["username"] in path]
        if "/members?" in path:
            if self.guild is None:
                raise DiscordError(403)
            return self.guild
        return {"guild_id": "9", "system_channel_id": "sys"}

    def seal(self, path, data):
        (self.claude / path).write_bytes(draftbox.seal_text(json.dumps(data), KEY))
        self.push()

    def tick(self, minutes=1):
        self.time += dt.timedelta(minutes=minutes)
        return self.bot.tick(self.time + dt.timedelta(hours=5))

    @property
    def st(self):
        return self.bot.load(SID, "shift")

    def sent(self, channel):
        return [m for m in self.d.msgs.values() if m["channel_id"] == channel]

    def request(self):
        data = {"id": SID, "title": "2月の営業とシフト", "proposal": "2/6(土) 空き"}
        shift.validate_request(data)
        self.seal(f"shift/{SID}.enc", data)

    def reply(self, step, **kw):
        data = {"id": SID, "step": step, "handled_upto": self.st["handled"], **kw}
        shift.validate_answer(data)
        self.seal(f"shift/answers/{SID}.enc", data)
        self.tick()

    def check(self, who=HR):
        self.d.checks[self.st["proposal"]["message"]] = {who}
        return self.tick()

    def open_form(self):
        self.request()
        self.tick()
        self.check()
        self.reply("settle", answer="候補日を決めました", form={
            "text": "2月の希望をお願いします " + URL, "url": URL, "until": "2027-01-10T21:00:00+09:00",
            "remind_at": ["2027-01-09T18:00:00+09:00", "2027-01-07T18:00:00+09:00"], "members": ["ひみつ人事", "ひみつ葵", "ひみつ未登録"]})
        self.tick(13)

    def to_proposal(self):
        self.open_form()
        self.time = T0.replace(hour=21, minute=15)
        self.tick()
        self.reply("collect", proposal="2/6 K:ひみつ葵")

    def test_round_trip(self):
        self.request()
        self.assertTrue(self.tick())
        first = self.d.msgs[self.st["proposal"]["message"]]
        self.assertIn("2月の営業候補日", first["content"])
        self.assertEqual((first["channel_id"], first["mentions"]), ("chan", [HR]))
        r = self.d.new(self.st["thread"], "13日は休みで", "himitsu")
        self.tick()
        self.assertEqual((self.fires[-1]["kind"], self.fires[-1]["step"], self.fires[-1]["handled_upto"]), ("shift", "days", r["id"]))
        self.reply("days", proposal="2/6だけ", answer="直しました", handled_upto=r["id"])
        self.assertNotEqual(self.st["proposal"]["message"], first["id"])
        self.check(AOI)
        self.tick()
        self.assertEqual((self.st["status"], self.said().count("人事の人が押すと")), ("days", 1))  # 人事以外の ✅ では進まない
        self.check()
        self.assertEqual((self.st["status"], self.fires[-1]["step"]), ("opening", "settle"))
        self.assertEqual(self.sent("all"), [])
        self.live = False
        self.reply("settle", answer="候補日を決めました", form={
            "text": "2月の希望をお願いします " + URL, "url": URL, "until": "2027-01-10T21:00:00+09:00",
            "remind_at": ["2027-01-09T18:00:00+09:00"], "members": ["ひみつ人事", "ひみつ葵", "ひみつ未登録"]})
        self.assertTrue(self.tick(20))
        self.assertEqual(self.sent("all"), [])                 # フォームが切り替わるまで案内しない
        self.live = True
        self.assertFalse(self.tick())                          # 受付中は見張り続けない
        note, = self.sent("all")
        self.assertIn("まだの人は、こちらも1回だけお願いします（ひみつ未登録）", note["content"])
        self.assertIn("<https://forms.test/join?entry.1=>", note["content"])

        self.tabs[sheets.ANSWERS] += [["x", "2027-02", "ひみつ人事"], ["x", "2027-01", "ひみつ葵"]]
        self.time = T0.replace(day=9, hour=18)
        self.tick()
        self.tick()
        _, late = self.sent("all")
        self.assertEqual(late["mentions"], [AOI])              # 答えていない人だけに、1回だけ
        self.assertIn("ひみつ未登録さん", late["content"])
        self.assertNotIn("ひみつ人事", late["content"])

        self.time = T0.replace(hour=20, minute=59)
        self.assertTrue(self.tick())
        before = len(self.fires)
        self.tick(5)
        self.assertEqual(len(self.fires), before)              # フォームが締まるのを待つ
        self.tick(8)
        self.assertEqual(self.fires[-1]["step"], "collect")
        self.reply("collect", proposal="2/6 K:ひみつ葵")
        self.assertEqual(self.st["proposal"]["channel"], self.st["thread"])
        self.check()
        self.assertEqual((self.st["status"], self.fires[-1]["step"]), ("confirming", "confirm"))
        self.reply("confirm", answer="カレンダーの下書きを送りました", done=True)
        self.assertFalse(self.tick())
        self.assertEqual((self.st["status"], self.ig), ("done", []))
        log = subprocess.run(["git", "log", "-p", "--all"], cwd=self.remote, capture_output=True).stdout.decode(errors="replace")
        for secret in ("himitsu", "ひみつ", "休みで", "希望をお願い", "forms.test", HR, AOI):
            self.assertNotIn(secret, log)                      # 公開リポジトリに名前と希望を残さない

    def test_thread_failure_leaves_nothing_and_retries(self):
        self.request()
        self.d.fail_thread = 500
        self.tick()
        self.assertEqual((self.d.msgs, self.st), ({}, None))
        self.d.fail_thread = None
        self.tick()
        self.assertEqual(self.st["status"], "days")

    def test_past_month_is_not_sent(self):
        self.request()
        self.time = T0.replace(month=2, day=1)
        self.tick()
        self.assertEqual((self.st["status"], self.d.msgs), ("closed", {}))

    def test_no_answer_retries_once(self):
        self.open_form()
        self.time = T0.replace(hour=21, minute=15)
        before = len(self.fires)
        for _ in range(4):
            busy = self.tick(30)
        self.assertEqual((busy, len(self.fires) - before, self.said().count("自動の処理が止まりました")), (False, 2, 1))

    def test_late_answer_of_earlier_step_is_ignored(self):
        self.to_proposal()
        self.check()
        self.reply("revise", proposal="遅れて届いた案")
        self.assertEqual(self.st["status"], "confirming")
        self.assertNotIn("遅れて届いた案", self.said())

    def test_days_taken_before_opening_goes_back(self):
        self.request()
        self.tick()
        self.check()
        self.reply("settle", proposal="2/6 に予約が入りました")
        self.assertEqual(self.st["status"], "days")
        self.tick()
        self.assertEqual(self.st["status"], "days")            # 前の ✅ は効かない

    def test_nudges_hr_but_not_forever(self):
        self.request()
        self.tick()
        for day in range(3, 20):
            self.time = T0.replace(day=day, hour=12)
            self.tick()
        self.assertEqual(self.said().count("確認をお願いします"), 3)

    def test_greets_only_new_people(self):
        self.tick()
        self.bot.greet()
        self.assertEqual(self.d.msgs, {})
        self.guild.append({"joined_at": "2027-01-02T00:00:00+00:00", "user": {"id": NEWBIE, "username": "newbie"}})
        self.time = T0.replace(day=3)
        self.bot.greet()
        self.bot.greet()
        hello, = self.sent("all")
        self.assertEqual(hello["mentions"], [NEWBIE])
        self.assertIn("entry.1=" + NEWBIE, hello["content"])
        self.time = T0.replace(day=6)
        self.bot.greet()
        self.bot.greet()
        self.assertEqual(len(self.sent("all")), 2)             # 3日たっても登録がなければ、1回だけ
        self.assertNotIn(NEWBIE, (self.root / "members/state.json").read_text())

    def test_greets_from_join_message_without_permission(self):
        self.tick()
        self.bot.greet()
        self.time = T0.replace(day=3)
        m = self.d.new("sys", "", "newbie", type=7)
        m["author"]["id"] = NEWBIE
        self.guild = None
        self.tabs[sheets.MEMBERS].append(["2", "新人", "newbie"])
        self.bot.greet()
        self.assertEqual(self.sent("all"), [])                 # もう登録した人には送らない
        self.tabs[sheets.MEMBERS].pop()
        self.time += dt.timedelta(minutes=1)
        m = self.d.new("sys", "", "newbie2", type=7)
        m["author"]["id"] = NEWBIE
        self.bot.greet()
        self.assertEqual(len(self.sent("all")), 1)


class SheetsTest(unittest.TestCase):
    def test_header_blanked_by_date_columns(self):
        with mock.patch.object(sheets, "rows", lambda s, t: [["", "", "名前", ""], ["2027-02-03 1:00:00", "2027-02", "A", "x"]]):
            self.assertEqual(sheets.table("x", "t", shift.ANSWER_HEADER)[0][2], "A")
        with mock.patch.object(sheets, "rows", lambda s, t: [["ほか", "", "名前"]]), self.assertRaises(ValueError):
            sheets.table("x", "t", shift.ANSWER_HEADER)

    def test_month(self):
        self.assertEqual([sheets.month_of(x) for x in ("2027-02", "2027/02/01", "2027/2/1", "2027-12-01")],
                         ["2027-02", "2027-02", "2027-02", "2027-12"])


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

    def test_score_decides_who_takes_a_role(self):
        people = [{"name": "a", "ok": ["1"], "roles": {"K": 9, "D": 1}, "score": {"K": 2, "D": 5}},
                  {"name": "b", "ok": ["1"], "roles": {"K": 1, "D": 9}, "score": {"K": 5, "D": 2, "H": 0}}]
        self.assertEqual(assign.solve({"days": ["1"], "people": people})["shift"]["1"], {"K": "b", "D": "a"})

    def test_weak_kitchen_needs_strong_hall(self):
        def solve(hall, **kw):
            people = [{"name": "k", "ok": ["1"], "score": {"K": 2, "H": 0, "D": 0}}, {"name": "h", "ok": ["1"], "score": {"K": 0, "H": hall, "D": 0}},
                      {"name": "d", "ok": ["1"], "score": {"K": 0, "H": 0, "D": 5}, "leader": True}]
            return assign.solve({"days": ["1"], "people": people, **kw})
        self.assertEqual(solve(5)["shift"]["1"], {"K": "k", "D": "d", "H": "h"})
        self.assertEqual(solve(5)["leaders"], {"1": ["d"]})
        r = solve(4)
        self.assertEqual(r["shift"]["1"], {"D": "d", "H": "h"})          # 守れないなら、K を空けて知らせる
        self.assertIn("1: K がいない", r["warnings"])
        r = solve(4, fixed={"1": {"K": "k", "H": "h"}})
        self.assertEqual(len(r["shift"]["1"]), 3)
        self.assertEqual(len(r["warnings"]), 1)
        self.assertEqual(solve(4, fixed={"1": {"K": "k"}})["shift"]["1"]["K"], "k")

    def test_zero_is_never_assigned_and_leader_is_preferred(self):
        people = [{"name": "a", "ok": ["1"], "roles": {"K": 9}, "score": {"K": 0}}, {"name": "b", "ok": ["1"], "score": {"K": 5}},
                  {"name": "c", "maybe": ["1"], "score": {"K": 3}, "leader": True}]
        self.assertEqual(assign.solve({"days": ["1"], "people": people})["shift"]["1"], {"K": "c"})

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
