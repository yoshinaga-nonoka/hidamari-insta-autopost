# 陽だまりcafe 投稿デザインのルール

Canva のテンプレート「A（生成り）」（イベント告知・お知らせ）と「写真に白文字の雑誌風」（営業報告）を踏襲する。
Canva で作っても、この HTML で自動生成しても同じ見た目になるよう、色・フォント・ヘッダー・フッターは `base.css` で固定し、変えない。

## サイズと形式
- 1080×1350px（縦4:5）、JPEG。Instagram の API が受け付ける縦長の上限が 4:5 のため（[Meta公式](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media)）、Canva 元テンプレートの 3:4（1080×1440）は使わない。
- Canva 側の 4:5 版: イベント告知 DAHdef0YuD0 / 営業報告 DAHdeSi1o4M / お知らせ DAHdeUOflis
- 書き出しは `python3 design/render.py <html> <jpg>`。

## 種別とレイアウト
| 種別 | レイアウト | TAG | 大きな英字（EN1 / EN2） | META 行 |
| --- | --- | --- | --- | --- |
| お知らせ | `notice` | NEWS | なし（KICKER は INFORMATION、BIG は「お知らせ」） | なし（NOTE に一言） |
| イベント | `event` | EVENT | なし（DATE `12.20`、DOW `SAT`、TIME `8:00–12:00`） | なし（SUB にコラボ先や場所） |
| 営業報告 | `magazine` | REPORT | GOOD / MORNING | `vol.N ｜ 2026.12.06 SAT` |
| 新メニュー | `magazine` | NEW MENU | NEW / MENU | `680円（税込）` |
| 季節限定 | `magazine` | SEASONAL | WINTER / SPECIAL（季節に合わせて SPRING / SUMMER / AUTUMN） | `680円（税込）` |
| 日常・スタッフ | `magazine` | DIARY | GOOD / MORNING | `2026.12.06 SAT` |

- イベントの DATE・DOW・TIME はイベント当日の値で、投稿日ではない。本文素材に日時がなければ予約せず、台帳の不足情報に「イベントの日時」と書く。
- イベントで写真がないときは `{{PHOTO}}` に `../../assets/shadow.jpg`（Canva と同じ光と影の写真）を入れる。
- 営業報告の vol は、これまでに投稿した営業報告の数＋1。
- 写真が必須の種別（magazine を使うもの）で写真がなければ作らない。

## 作り方
1. `design/layouts/<レイアウト>.html` を `design/work/<投稿ID>/post.html` にコピーし、`href="../base.css"` を `href="../../base.css"` に直す。
2. `{{...}}` をすべて埋める。使わない行（例: META が空）は要素ごと消す。
3. 書き出した JPEG を必ず目で見て、文字のはみ出し・重なり、写真の主役（料理）が文字や英字で隠れていないかを確かめる。写真の位置は `.photo` の `background-position` で調整する。

## 文字
- 見出し（TITLE）は 14 文字以内が目安。長いときは意味を変えずに短くするか、本文に回す。
- SUB / NOTE は 1 行（28 文字以内）。
- 改行は文節改行（`.jp`）に任せ、不自然なら `<br>` を入れる。

## 変えてよいところ
- 写真の切り抜き位置、見出しの文字サイズ（±15% まで）、magazine の英字 2 語（上の表の範囲で）。

## 変えないところ
- 色（生成り #F5F0E8、焦げ茶 #473825、金 #C89C3A、金の細線 #CDB98F）、フォント（日本語は Shippori Mincho、英字は Jost）、左上の HIDAMARI CAFE、右上の枠つき TAG、フッターの「陽だまりcafe ｜ @hidamaricafe_morning」。

## キャプション
- 本文素材の事実（メニュー名・価格・期間・日時）は変えない。足さない。
- お店の口調はやわらかい「です・ます」。絵文字は1投稿に2〜3個まで。
- 形: 1行目に見出し → 空行 → 本文2〜4文 → 価格（あれば）→ 空行 → 定番ハッシュタグ＋追加ハッシュタグ。
- ハッシュタグは定番タグ（H列）と追加タグ（G列）を合わせて 3 個まで。超えるときは定番タグを優先し、追加タグを減らす。
- キャプション全体で 2,200 文字以内。
