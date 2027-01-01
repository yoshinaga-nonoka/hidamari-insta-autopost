#!/usr/bin/env python3
"""シフト希望からシフト案を組む（Claude が使う）。

使い方: python3 scripts/assign.py <input.json>      結果を JSON で表示する

input.json（名前が入るので design/work/ に置き、コミットしない）:
  {"days": ["2/6", "2/7"],
   "people": [{"name": "A", "ok": ["2/6"], "maybe": ["2/7"],
               "roles": {"K": 5, "D": 0, "H": 3},      これまでに担当した回数。0 か書いていない役は割り当てない
               "score": {"K": 4, "D": 2},              役ごとの評価（0〜5）。ある役は、回数より優先して使う。0 は割り当てない
               "leader": true,                         シフトリーダーができる人
               "max": 4}],                             入る回数の上限（希望があるときだけ）
   "fixed": {"2/7": {"D": "A"}}}                       人が決めた担当。希望より優先する

1日に K・D・H を1人ずつ。必ず守ること: 評価 0 の役に入れない。K の評価が 1 か 2 の人が入る日は、H に評価 5 の人を入れる
（できなければ役を空ける）。優先する順番は、(1) 空きを作らない (2) リーダーができる人を1人以上入れる
(3) △ の日に入れない (4) 回数を公平にする (5) 評価の高い役、慣れた役に入れる。同じ入力からは、いつも同じ案ができる。
fixed だけは、決まりに合わなくてもそのまま入れて、warnings で知らせる。
"""
import itertools
import json
import pathlib
import sys

ROLES = ("K", "D", "H")
GAP, LEAD, MAYBE, FAIR, SKILL = 1000, 200, 30, 6, 4


def load(data):
    days, people = data["days"], {p["name"]: p for p in data["people"]}
    if len(people) != len(data["people"]):
        raise ValueError("同じ名前の人がいます")
    for p in people.values():
        if not all(0 <= v <= 5 for v in (p.get("score") or {}).values()):
            raise ValueError("score は 0〜5 にしてください")
        unknown = (set(p.get("ok") or []) | set(p.get("maybe") or [])) - set(days)
        if unknown:
            raise ValueError(f"days にない日付があります: {sorted(unknown)}")
    for day, roles in (data.get("fixed") or {}).items():
        if day not in days or not set(roles) <= set(ROLES) or not set(roles.values()) <= set(people):
            raise ValueError(f"fixed が正しくありません: {day}")
        if len(set(roles.values())) != len(roles):
            raise ValueError(f"fixed で同じ人が2つの役に入っています: {day}")
    return days, people, data.get("fixed") or {}


def skill(person, role):
    """0〜1。評価があればそれ、なければこれまでの回数から決める。0 は割り当てない。"""
    score, roles = (person.get("score") or {}).get(role), person.get("roles") or {}
    if score is not None:
        return score / 5
    return roles.get(role, 0) / max(roles.values()) if roles.get(role) else 0


def unsupported(combo, people):
    """K が評価 1・2 の人なのに、H が評価 5 の人ではない。"""
    k, h = combo[ROLES.index("K")], combo[ROLES.index("H")]
    score = lambda n, role: ((people[n].get("score") or {}) if n else {}).get(role)  # noqa: E731
    return score(k, "K") in (1, 2) and score(h, "H") != 5


def options(day, people, fixed):
    """その日にありうる組み合わせと、日ごとの費用。"""
    pick = {}
    for r in ROLES:
        if r in fixed:
            pick[r] = [fixed[r]]
            continue
        pick[r] = [None] + [n for n, p in people.items() if n not in fixed.values()
                            and day in set(p.get("ok") or []) | set(p.get("maybe") or []) and skill(p, r) > 0]
    out = []
    combos = [c for c in itertools.product(*(pick[r] for r in ROLES)) if len({n for n in c if n}) == sum(map(bool, c))]
    for combo in combos:
        names = [n for n in combo if n]
        if unsupported(combo, people) and not {"K", "H"} <= set(fixed):
            if "K" not in fixed or any(c[ROLES.index("H")] and not unsupported(c, people) for c in combos):
                continue
        cost = GAP * combo.count(None) + LEAD * (not any(people[n].get("leader") for n in names))
        for r, n in zip(ROLES, combo):
            if n and r not in fixed:
                cost += MAYBE * (day not in (people[n].get("ok") or [])) + SKILL * (1 - skill(people[n], r))
        out.append((cost, combo))
    return sorted(out, key=lambda x: (x[0], [n or "" for n in x[1]]))


def solve(data):
    days, people, fixed = load(data)
    opts = [options(d, people, fixed.get(d, {})) for d in days]
    offered = {n: max(1, len(set(p.get("ok") or []) | set(p.get("maybe") or []))) for n, p in people.items()}

    def total(plan):
        count = dict.fromkeys(people, 0)
        for _, combo in plan:
            for n in combo:
                if n:
                    count[n] += 1
        over = sum(max(0, c - people[n]["max"]) for n, c in count.items() if people[n].get("max") is not None)
        # 回数の2乗。希望日が少ない人の1回を、少しだけ重く見る
        return sum(c for c, _ in plan) + 2 * GAP * over + sum(FAIR * c * c * (1 + 1 / offered[n]) / 2 for n, c in count.items())

    best = None
    for start in range(4):  # 初めの案を変えて何度か試し、いちばん良いものを使う
        plan = [o[min(start * (i % 3), len(o) - 1)] for i, o in enumerate(opts)]
        score, improved = total(plan), True
        while improved:
            improved = False
            for i, j in itertools.combinations_with_replacement(range(len(days)), 2):
                for a in opts[i][:60]:
                    for b in opts[j][:60] if j != i else [None]:
                        trial = list(plan)
                        trial[i] = a
                        if b:
                            trial[j] = b
                        s = total(trial)
                        if s < score - 1e-9:
                            plan, score, improved = trial, s, True
        if best is None or score < best[0] - 1e-9:
            best = (score, plan)
    shift, count, warn = {}, dict.fromkeys(people, 0), []
    for d, (_, combo) in zip(days, best[1]):
        shift[d] = {r: n for r, n in zip(ROLES, combo) if n}
        gaps = [r for r, n in zip(ROLES, combo) if not n]
        if gaps:
            warn.append(f"{d}: {'・'.join(gaps)} がいない")
        if any(people[n].get("leader") for n in people) and not any(people[n].get("leader") for n in combo if n):
            warn.append(f"{d}: リーダーができる人がいない")
        if unsupported(combo, people):
            warn.append(f"{d}: K が評価 1・2 の人なのに、H が評価 5 の人ではない")
        for r, n in shift[d].items():
            count[n] += 1
            if (people[n].get("score") or {}).get(r) == 0:
                warn.append(f"{d}: {r} {n}（評価 0）")
            if d not in (people[n].get("ok") or []):
                mark = "△" if d in (people[n].get("maybe") or []) else "希望なし"
                warn.append(f"{d}: {r} {n}（{mark}）")
    free = {d: [n for n, p in people.items() if d in (p.get("ok") or []) and n not in shift[d].values()] for d in days}
    lead = {d: [n for n in shift[d].values() if people[n].get("leader")] for d in days}
    return {"shift": shift, "leaders": lead, "count": count, "warnings": warn, "also_free": free}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        result = solve(json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")))
    except (ValueError, KeyError) as e:
        sys.exit(f"シフト案を作れません: {e}")
    print(json.dumps(result, ensure_ascii=False, indent=1))
