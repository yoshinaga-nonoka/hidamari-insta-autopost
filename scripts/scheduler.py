#!/usr/bin/env python3
"""予約投稿の時刻に合わせて「Instagram投稿とDiscord通知」ワークフローを起動する。

GitHub の定期実行（cron）は混雑すると数時間に1回しか動かないことがあるため、
このスクリプトが queue/ の publish_at まで待ってから publish.yml を起動する。

- 1回の実行で待つのは最大 BUDGET_MINUTES 分（GitHub の1ジョブ6時間の上限より短く）。
- 時間切れのときに未来の予約が残っていれば、自分（scheduler.yml）をもう一度起動して待ち続ける。
- 待っている間も5分ごとに最新の queue を読み直すので、取り消し・追加・日時変更に追従する。

必要な環境変数: GH_TOKEN（Actions の GITHUB_TOKEN）、GITHUB_REPOSITORY
"""
import datetime as dt
import json
import os
import pathlib
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
QUEUE = ROOT / "queue"
JST = dt.timezone(dt.timedelta(hours=9))
BUDGET = dt.timedelta(minutes=float(os.environ.get("BUDGET_MINUTES", "330")))
POLL = 300            # 待っている間に queue を読み直す間隔（秒）
REDISPATCH = dt.timedelta(minutes=20)  # 起動したのに残っている予約を再起動するまでの間隔
HANDOFF_WITHIN = dt.timedelta(days=4)  # 次の予約がこれより先なら引き継がずに終わる


def now():
    return dt.datetime.now(JST)


def refresh():
    subprocess.run(["git", "pull", "--quiet", "--ff-only"], cwd=ROOT, check=False)


def due_times():
    items = {}
    for f in QUEUE.glob("*.json"):
        try:
            when = dt.datetime.fromisoformat(json.loads(f.read_text(encoding="utf-8"))["publish_at"])
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        items[f.stem] = when if when.tzinfo else when.replace(tzinfo=JST)
    return items


def dispatch(workflow):
    print(f"{now():%m/%d %H:%M} dispatch {workflow}", flush=True)
    subprocess.run(["gh", "workflow", "run", workflow, "--ref", "main",
                    "--repo", os.environ["GITHUB_REPOSITORY"]], check=True)


def main():
    deadline = now() + BUDGET
    dispatched = {}
    while True:
        refresh()
        items = due_times()
        t = now()
        due = [k for k, w in items.items() if w <= t and t - dispatched.get(k, t - REDISPATCH * 2) >= REDISPATCH]
        if due:
            dispatch("publish.yml")
            for k in due:
                dispatched[k] = t
        future = sorted(w for k, w in items.items() if w > t)
        if not future and not due:
            print("予約はありません。終了します")
            return
        nxt = future[0] if future else t + REDISPATCH
        if nxt > deadline:
            if future and future[0] - deadline < HANDOFF_WITHIN:
                print(f"次の予約 {future[0]:%m/%d %H:%M} は今回の待ち時間を超えるので、待機を引き継ぎます")
                dispatch("scheduler.yml")
            else:
                print("次の予約はまだ先なので終了します（3時間ごとの定期実行と、予約の追加時に再開）")
            return
        time.sleep(max(15, min(POLL, (nxt - now()).total_seconds())))


if __name__ == "__main__":
    main()
