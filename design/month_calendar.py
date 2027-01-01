#!/usr/bin/env python3
"""営業カレンダーの HTML を作る（2027年1月の Canva 版 DAHe120ZLpk を踏襲）。

使い方: python3 design/month_calendar.py <calendar.json> <post.html>
        python3 design/render.py <post.html> <1.jpg>

calendar.json の項目:
  year, month
  hours "am.8:00-12:00" / last_order "L.O.11:15 (Drink L.O. 11:30)"   省略するとこの値
  open    営業日の一覧 [6, 7, 11]
  close   Close と書く日（ふだんなら営業する日の休み） [13]
  labels  日付の下に入れる短い言葉（祝日など） {"11": "成人の日"}
  events  いつもと違う営業 {"24": {"name": "台湾カフェ", "time": "11:00-15:00", "full": "台湾コンセプトカフェ"}}
          枠には name と time、表の下に full（なければ name）と time が1行で入る。表の下は2件まで
  holidays 日付をオレンジにする祝日 [11]
"""
import calendar
import datetime as dt
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
MONTHS = ("January February March April May June July August September October November December").split()
WEEK = "月火水木金土日"

CSS = """
  :root { --num: #7D7A74; --sun: #DF9468; --close: #D9662F; --cell: #FBFAF6; }
  body { background: #F5F1E8; font-weight: 600; }
  .title { position: absolute; left: 0; right: 0; top: 101px; text-align: center; font-size: 66px; line-height: 1.4; }
  .title { text-shadow: 6px -5px 0 #fff8; }
  .m { position: absolute; left: 76px; top: 218px; font: 700 108px/1.2 var(--latin); white-space: nowrap; }
  .m.two { left: 56px; font-size: 84px; top: 236px; letter-spacing: -.04em; }
  .y { position: absolute; left: 167px; top: 222px; font: 600 33px/1.2 var(--latin); letter-spacing: .14em; }
  .mn { position: absolute; left: 163px; top: 260px; font: 700 55px/1.3 var(--latin); letter-spacing: .05em; }
  .hours { position: absolute; right: 40px; top: 226px; text-align: right; font-size: 30px; line-height: 45px; letter-spacing: .02em; }
  .dow { position: absolute; left: 39px; top: 366px; width: 1002px; display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px;
         text-align: center; font: 600 26px/1.4 var(--latin); color: #857C6C; letter-spacing: .03em; }
  .grid { position: absolute; left: 39px; top: 419px; width: 1002px; height: 757px; display: grid; grid-template-columns: repeat(7, 1fr);
          grid-auto-rows: 1fr; gap: 4px; }
  .c { background: var(--cell); position: relative; overflow: hidden; }
  .n { z-index: 1; position: absolute; left: 10px; top: 16px; font: 700 25px/1.3 var(--latin); color: var(--num); }
  .n.sun { color: var(--sun); }
  .logo { position: absolute; left: 30px; top: 29px; width: 94px; }
  .six .logo { width: 80px; left: 36px; top: 22px; }
  .c.ev .logo { left: auto; right: 2px; top: 5px; width: 66px; }
  .close { position: absolute; left: 0; right: 0; top: 50%; transform: translateY(-32%); text-align: center; color: var(--close); font: 700 29px/1.3 var(--latin); }
  .label { position: absolute; left: 0; right: 0; bottom: 3px; text-align: center; color: var(--close); font-size: 18px; font-weight: 700; line-height: 1.3; }
  .event { position: absolute; left: 3px; right: 3px; bottom: 6px; text-align: center; color: var(--close); font-weight: 700; line-height: 1.25; font-size: 22px; white-space: nowrap; }
  .event small { display: block; color: var(--ink); font-size: 19px; white-space: nowrap; }
  .notes { position: absolute; left: 0; right: 0; top: 1176px; height: 55px; display: flex; flex-direction: column; justify-content: center; text-align: center; }
  .notes p { color: var(--close); font-size: 28px; font-weight: 700; line-height: 1.5; white-space: nowrap; }
  .notes.two p { font-size: 20px; line-height: 1.3; }
  .notes span { color: var(--ink); margin-left: .5em; }
  .footer-rule { left: 62px; right: 62px; bottom: auto; top: 1231px; }
  .footer { bottom: auto; top: 1268px; font-size: 22px; letter-spacing: .05em; }
"""


def check(d):
    last = calendar.monthrange(d["year"], d["month"])[1]
    opened, closed = set(d.get("open") or []), set(d.get("close") or [])
    events = {int(k): v for k, v in (d.get("events") or {}).items()}
    labels = {int(k): v for k, v in (d.get("labels") or {}).items()}
    days = opened | closed | set(events) | set(labels) | set(d.get("holidays") or [])
    if not opened or not all(isinstance(x, int) and 1 <= x <= last for x in days):
        raise ValueError("営業日がないか、その月にない日付があります")
    if opened & closed:
        raise ValueError(f"営業日と Close が重なっています: {sorted(opened & closed)}")
    if not set(events) <= opened:
        raise ValueError("events の日は open にも入れてください")
    if any(not 1 <= len(v["name"]) <= 9 for v in events.values()):
        raise ValueError("events の name は9文字までにして、長い名前は full に入れてください")
    if len(events) > 2:
        raise ValueError("表の下に書けるのは2件までです")
    return opened, closed, events, labels


def build(d, base):
    opened, closed, events, labels = check(d)
    y, m, e = d["year"], d["month"], html.escape
    cells = []
    for week in calendar.Calendar(0).monthdayscalendar(y, m):
        for i, day in enumerate(week):
            if not day:
                cells.append('<div class="c"></div>')
                continue
            red = i == 6 or day in (d.get("holidays") or [])
            body = f'<span class="n{" sun" if red else ""}">{day}</span>'
            if day in opened:
                body += f'<img class="logo" src="{base}/assets/calendar-logo.png">'
            if day in closed:
                body += '<div class="close">Close</div>'
            if day in events:
                body += f'<div class="event" style="font-size:{min(22, 130 // len(events[day]["name"]))}px">{e(events[day]["name"])}<small>{e(events[day].get("time", ""))}</small></div>'
            elif day in labels:
                body += f'<div class="label">{e(labels[day])}</div>'
            cells.append(f'<div class="c{" ev" if day in events else ""}">{body}</div>')
    notes = "".join(
        f'<p>{m}/{k}（{WEEK[dt.date(y, m, k).weekday()]}） {e(v.get("full") or v["name"])}<span>{e(v.get("time", ""))}</span></p>'
        for k, v in sorted(events.items()))
    return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><link rel="stylesheet" href="{base}/base.css">
<style>@import url('https://fonts.googleapis.com/css2?family=Playfair+Display:wght@600;700&family=Noto+Serif+JP:wght@500;600;700&display=block');
{CSS}</style></head><body>
<h1 class="title display">営業カレンダー</h1>
<div class="m{' two' if m > 9 else ''}">{m}</div><div class="y">{y}</div><div class="mn">{MONTHS[m - 1]}</div>
<div class="hours">営業時間 : {e(d.get("hours") or "am.8:00-12:00")}<br>{e(d.get("last_order") or "L.O.11:15 (Drink L.O. 11:30)")}</div>
<div class="dow">{"".join(f"<span>{w}</span>" for w in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}</div>
<div class="grid{' six' if len(cells) > 35 else ''}">{"".join(cells)}</div>
<div class="notes{' two' if len(events) > 1 else ''}">{notes}</div>
<div class="footer-rule"></div><div class="footer">陽だまりcafe ｜ @hidamaricafe_morning</div>
</body></html>
"""


def main(src, dst):
    data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    dst = pathlib.Path(dst).resolve()
    try:
        # design/work/<ID>/ に置けば ../..、ほかの場所なら絶対パスで参照する
        base = "../.." if dst.parent.parent == ROOT / "work" else ROOT.as_uri()
        dst.write_text(build(data, base), encoding="utf-8")
    except (ValueError, KeyError) as e:
        sys.exit(f"カレンダーを作れません: {e}")
    print(f"wrote {dst}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
