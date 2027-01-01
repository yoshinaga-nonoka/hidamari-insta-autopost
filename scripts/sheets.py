"""リンクで見られる Google スプレッドシートと Google フォームを、鍵なしで読む（GitHub Actions が使う）。

シフト表のIDは shift/settings.enc（暗号化）にある。ログにもリポジトリにも出さない。
"""
import csv
import io
import re
import urllib.error
import urllib.parse
import urllib.request

ENTRY, ANSWERS, MEMBERS, ROLES = "シフト希望の受付", "シフト希望の回答", "メンバー登録", "役職"
UA = {"User-Agent": "hidamari-insta-autopost"}


def _get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            return r.geturl(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:  # Discord の 403/404 と取り違えないように、別のエラーにする
        raise ValueError(f"Google を読めません (HTTP {e.code})") from None


def rows(sheet_id, tab):
    query = urllib.parse.urlencode({"tqx": "out:csv", "headers": 0, "sheet": tab})
    _, text = _get(f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?{query}")
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text))]


def table(sheet_id, tab, header):
    """見出しの行より下。タブがないと Google は別のタブを返すので、見出しで確かめる。"""
    found = rows(sheet_id, tab)
    for i, r in enumerate(found):
        # 日付と見なされた列では、Google が見出しを空にして返す。「名前」は必ず文字の列なので、そこで見分ける
        if len(r) >= len(header) and "名前" in r and all(c in (h, "") for c, h in zip(r, header)):
            return found[i + 1:]
    raise ValueError(f"「{tab}」タブがありません")


def month_of(text):
    """「2027-02」。シートで日付に変わって「2027/02/01」などになっていても、同じ形にそろえる。"""
    m = re.match(r"(20\d\d)[-/年](\d{1,2})(?!\d)", text)
    return f"{m[1]}-{int(m[2]):02d}" if m else text


def form_open(url, month):
    """フォームが、その月の受付を始めているか。"""
    final, text = _get(url)
    return "closedform" not in final and f"{month}月のシフト希望" in text
