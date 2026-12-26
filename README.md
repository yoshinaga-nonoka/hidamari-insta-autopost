# 陽だまりcafe Instagram 自動投稿

台帳（Google スプレッドシート）に入った投稿を、Claude が毎日デザインして予約し、GitHub Actions が時刻どおりに Instagram へ投稿する仕組みです。素材が足りない投稿は Discord に入力フォームのリンクが届きます。

メンバー向けの使い方と仕様: https://yoshinaga-nonoka.github.io/hidamari-insta-autopost/ （`docs/` から GitHub Pages で公開）

## 投稿形式
台帳の「投稿形式」列で選びます（空ならフィード）。

| 形式 | 何が投稿されるか | 必要な素材 |
| --- | --- | --- |
| フィード | デザインした画像1枚（4:5）。写真が2〜10枚ならカルーセル（1枚目がデザイン、2枚目以降は写真） | 種別ごと（台帳「必要情報」） |
| ストーリー | 9:16 の画像1枚、または60秒までの動画。キャプションなし | 見出し・本文素材（写真・動画は任意） |
| リール | スタッフが撮った縦動画＋カバー画像 | 縦向きの動画（必須）・本文素材 |

リンクやアンケートのスタンプが必要なストーリーは API で付けられないため、アプリから手動で投稿してください。

## 流れ
1. スタッフ: 投稿依頼フォームで投稿を依頼する／Discord に届いたリンクから同じフォームで素材を追加する
2. 確認担当: 台帳で内容を見て「投稿OK」にする
3. Claude（毎日 7:47 と 16:47）: 台帳を整え、足りない素材を Discord に通知し、「投稿OK」を形式ごとにデザイン・変換して `images/` `videos/` と `queue/` に置く（手順は `TASK.md`）
4. GitHub Actions（15分ごと＋push 時）: 時刻が来た `queue/` を Instagram に投稿し、`notify/pending/` を Discord に送る
5. 予約の時刻合わせ（`scheduler.yml`）: GitHub の定期実行は混雑すると数時間遅れるため、予約が入ると予約時刻まで待ち、時刻ちょうどに 4 を起動する。1回の待機は最大5時間半で、次の予約が4日以内なら待機を引き継ぐ

## フォルダ
| 場所 | 中身 |
| --- | --- |
| `queue/` | 予約中の投稿（日時・キャプション・画像のパス） |
| `posted/` `failed/` | 投稿の結果 |
| `images/` | 投稿画像（公開URLとして Instagram が読み込む） |
| `videos/` | リール・ストーリーの動画（Actions が Instagram に直接アップロードし、投稿できたら消す） |
| `notify/pending/` | Discord に送るメッセージ |
| `design/` | デザインのルール・レイアウト・書き出しスクリプト |
| `gas/create_forms.gs` | 投稿依頼フォーム（Google フォーム）を作るスクリプト（1回だけ実行） |

## GitHub Secrets
| 名前 | 中身 |
| --- | --- |
| `IG_USER_ID` | Instagram ビジネスアカウントのユーザーID |
| `IG_ACCESS_TOKEN` | Facebook ログインで取得した、期限のないページアクセストークン |
| `DISCORD_WEBHOOK_URL` | 通知先チャンネルの Webhook URL |

## 手動で動かす
GitHub の Actions タブ › 「Instagram投稿とDiscord通知」› Run workflow。
