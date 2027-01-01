import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import match_members as mm  # noqa: E402


def person(i, username, nick=None, name=None):
    return {"nick": nick, "user": {"id": str(i), "username": username, "global_name": name}}


class MatchTest(unittest.TestCase):
    def test_only_one_to_one(self):
        people = [person(1, "a1", "みお🌻"), person(2, "b1", None, "リン / Rin"), person(3, "c1", "そら"), person(4, "d1", "そら"),
                  person(5, "e1", "山田はな"), person(6, "f1", "ゆい ゆず")]
        found = mm.match(["ミオ", "りん", "そら", "はな", "ゆい", "ゆず"], people)
        self.assertEqual({n: p["user"]["id"] for n, p in found.items()}, {"ミオ": "1", "りん": "2"})

    def test_reads_form(self):
        data = [None, [None, [[9, "名前", None, 3, [[11, [["A"], ["リストにない（x）"]], 1]]], [8, "Discord", "x", 0, [[22, None, 1]]]]]]
        self.assertEqual(mm.read_form(f"<script>var FB_PUBLIC_LOAD_DATA_ = {json.dumps(data)};</script>"), (11, ["A"], 22))


if __name__ == "__main__":
    unittest.main()
