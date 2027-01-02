#!/usr/bin/env python3
"""下書きを暗号化して drafts/<投稿ID>.enc を作る（Claude が使う）。

使い方: python3 scripts/draft.py design/work/<投稿ID>
        python3 scripts/draft.py answer <answer.json>      （返信への答えだけ。drafts/answers/<投稿ID>.enc を作る）
        python3 scripts/draft.py ledger <ledger.json>      （台帳の行の指紋を表示する。review/<投稿ID>.json の ledger と比べる）
        python3 scripts/draft.py notice <本文.txt> notify/pending/<名前>.enc   （Discord へのお知らせを暗号化する）
        python3 scripts/draft.py collect <collect.json>    （素材のお願いを暗号化して collect/<ID>.enc を作る）
        python3 scripts/draft.py photo "<collect/…enc#鍵>" <出力>   （Discord に届いた写真・動画を開く）

フォルダに draft.json と、そこに書いたファイルを置いておく。draft.json の項目:
  id, format(feed/story/reel), type(種別), title(見出し), publish_at(+09:00 付き), caption
  images   投稿する JPEG の名前（カルーセルは順番どおり）
  video / cover / share_to_feed   リール・動画ストーリーのとき
  preview  動画のとき必須。Discord で見せる 9MB 以下の mp4
  sources  あとで直すときに要る元ファイル（post.html など、写真以外）。返信が来たときに Claude に渡る
  ledger   もとになった台帳の行（{"投稿日": "…", "投稿時刻": "…", "投稿形式": "…", "種別": "…", "見出し": "…",
           "写真・動画": "…", "本文素材": "…", "追加タグ": "…", "価格": "…"}。セルの表示どおり）
  valid_hours  予定時刻を過ぎても、✅ が付けばすぐ投稿する時間（省略すると6時間）。営業カレンダーなど、遅れても出したいとき
  test     true なら ✅ のあと Instagram には投稿せず、流れだけ確かめる
  approved_in  "claude" にすると Discord に送らず、予定時刻にそのまま投稿する。ののかさんが Claude のスレッドで
           完成画像と日時を見て承認した投稿だけに使う（毎日の自動タスクや返信への対応では使わない）
返信への対応のときだけ使う項目（REPLY_TASK.md）: answer, handled_upto, base
answer.json の項目: id, answer, handled_upto、投稿を取りやめるなら cancel: true
  素材集めへの答えなら、ラインナップのメッセージを書き直す text、全部そろって受付を終えるときの done: true も使える
collect.json の項目: id（collect- で始める）, title(スレッド名), text(お願いの全文。2,000文字まで),
  until(受付の終わり。+09:00 付き), items([{"id": 投稿ID, "label": 見出しなど}])
  Discord のほかのチャンネルから写真と文章を取り込む投稿には、item に
  source({"channel": チャンネルID, "from": 始まり, "to": 終わり（この時刻は含まない）}。+09:00 付き) を足す。
  例: 12月のまとめなら from 2026-12-01T00:00:00+09:00, to 2027-01-01T00:00:00+09:00
"""
import json
import pathlib
import sys

import draftbox

ROOT = pathlib.Path(__file__).resolve().parent.parent


def public_key():
    key = ROOT / "drafts" / "public_key.txt"
    if not key.exists():
        sys.exit("drafts/public_key.txt がありません。DISCORD_BOT_TOKEN を登録して「承認と自動投稿」を一度動かしてください")
    return key.read_text()


def notice(src, dst):
    pathlib.Path(dst).write_bytes(draftbox.seal_text(pathlib.Path(src).read_text(encoding="utf-8"), public_key()))
    print(f"wrote {dst}")


def answer(src):
    data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    if not draftbox.ID_RE.fullmatch(data["id"]) or not data.get("answer") or not str(data["handled_upto"]).isdigit():
        sys.exit("id, answer, handled_upto を入れてください")
    out = ROOT / "drafts" / "answers" / f"{data['id']}.enc"
    out.write_bytes(draftbox.seal_text(json.dumps(data, ensure_ascii=False), public_key()))
    print(f"wrote {out.relative_to(ROOT)}")


def collect(src):
    data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
    try:
        draftbox.validate_collect(data)
    except (ValueError, KeyError) as e:
        sys.exit(f"素材のお願いを作れません: {e}")
    out = ROOT / "collect" / f"{data['id']}.enc"
    out.write_bytes(draftbox.seal_text(json.dumps(data, ensure_ascii=False), public_key()))
    print(f"wrote {out.relative_to(ROOT)}")


def main(folder):
    folder = pathlib.Path(folder)
    key = public_key()
    meta = json.loads((folder / "draft.json").read_text(encoding="utf-8"))
    names = draftbox.media_names(meta) + list(meta.get("sources") or [])
    if meta.get("preview"):
        names.append(meta["preview"])
    try:
        files = {n: (folder / n).read_bytes() for n in names}
        blob = draftbox.seal(meta, files, key)
    except (ValueError, OSError) as e:
        sys.exit(f"下書きを作れません: {e}")
    if len(blob) > 95_000_000:
        sys.exit("下書きが 95MB を超えています。動画を短くしてください")
    out = ROOT / "drafts" / f"{meta['id']}.enc"
    out.write_bytes(blob)
    print(f"wrote {out.relative_to(ROOT)} ({len(blob) / 1e6:.1f}MB)")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "notice":
        notice(*sys.argv[2:])
    elif len(sys.argv) == 3 and sys.argv[1] == "answer":
        answer(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "collect":
        collect(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "photo":
        pathlib.Path(sys.argv[3]).write_bytes(draftbox.unseal_photo(sys.argv[2], ROOT))
        print(f"wrote {sys.argv[3]}")
    elif len(sys.argv) == 3 and sys.argv[1] == "ledger":
        print(draftbox.ledger_hash(json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))))
    elif len(sys.argv) == 2:
        main(sys.argv[1])
    else:
        sys.exit(__doc__)
