# 陽だまりcafe Instagram 自動投稿

台帳（Google スプレッドシート）に入った投稿を、Claude が毎日デザインして Discord に送り、✅ が押されたものだけを GitHub Actions が時刻どおりに Instagram へ投稿する仕組みです。素材が足りない投稿は Discord に入力フォームのリンクが届きます。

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
2. Claude（毎日 7:47 と 16:47、手順は `TASK.md`）: 台帳を整え、足りない素材を Discord に通知し、そろった投稿をデザインして、暗号化した下書きを `drafts/` に置く
3. GitHub Actions（`autopost.yml`）: 下書きを Discord に送り、1分ごとに ✅ と返信を確かめる
4. 確認担当: Discord で ✅ を押す。直したいときはスレッドに返信すると、Claude（`REPLY_TASK.md`）が直して修正版が届く。修正版にはもう一度 ✅ が必要
5. 素材集め: `collect/<ID>.enc` を置くと、Discord にラインナップと素材のお願いが届く。スレッドに写真や文章を送ると、Claude が台帳に入れて、そろった投稿の下書きを作る
6. GitHub Actions: ✅ のある投稿を予定時刻に Instagram へ投稿する
7. シフトと営業カレンダー（手順は `SHIFT_TASK.md`、見張りは `shift.yml`）: 1日に 13Labo の予約状況から営業候補日を出し、人事の ✅ で Google フォームの受付を始める。10日に締め切ってシフト案を出し、人事の ✅ で確定して、20日に営業カレンダーを投稿する。未回答の人へのメンションも自動
8. 新しく Discord に入った人に、メンバー登録フォーム（名前・Discord のID・担当）を案内する（`scripts/members.py`、1時間おき）

テスト: `pip install pynacl pillow pillow-heif && python3 -m unittest discover tests`（外部にはつながない）

## フォルダ
| 場所 | 中身 |
| --- | --- |
| `drafts/` | 承認前の下書き（暗号化）と、暗号化用の公開鍵 |
| `collect/` | 素材のお願いと、Discord に届いた写真・動画（どちらも暗号化） |
| `shift/` | シフトの受付の状態と、案内・シフト案・設定（暗号化） |
| `members/` | 新しく入った人を、いつの分まで案内したかの記録 |
| `review/` | 確認と投稿の状態。二重投稿を防ぐ記録なので消さない |
| `posted/` `failed/` | 投稿の結果 |
| `images/` | 投稿画像（公開URLとして Instagram が読み込む） |
| `notify/pending/` | Discord に送るメッセージ |
| `design/` | デザインのルール・レイアウト・書き出しスクリプト |
| `gas/create_forms.gs` | 投稿依頼フォーム（Google フォーム）を作るスクリプト（1回だけ実行） |
| `gas/create_shift_form.gs` | シフト希望とメンバー登録のフォームを作り、毎月の候補日に入れ替えるスクリプト（1回だけ実行） |

## GitHub Secrets
| 名前 | 中身 |
| --- | --- |
| `IG_USER_ID` | Instagram ビジネスアカウントのユーザーID |
| `IG_ACCESS_TOKEN` | Facebook ログインで取得した、期限のないページアクセストークン |
| `DISCORD_BOT_TOKEN` | 確認を送り、✅ と返信を読む Bot のトークン（変えたら下書きは作り直し） |
| `CLAUDE_FIRE_TOKEN` | 返信が付いたときに Claude のタスクを呼び出すトークン |
| `DISCORD_WEBHOOK_URL` | 通知先チャンネルの Webhook URL |

## 手動で動かす
GitHub の Actions タブ › 「承認と自動投稿」› Run workflow。
