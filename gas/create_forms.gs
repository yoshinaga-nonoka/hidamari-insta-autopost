/**
 * 陽だまりcafe インスタ投稿管理表 に、2つの Google フォームを作ってつなぐスクリプト。
 *
 * 使い方（1回だけ）:
 *   1. 投稿管理表を開き、メニューの「拡張機能 › Apps Script」を開く
 *   2. 最初からあるコードを全部消して、このファイルの中身を貼り付けて保存する
 *   3. 上の関数の選択欄で createForms を選び「実行」。権限の確認が出たら許可する
 *   4. 終わると「設定」タブに2つのフォームのURLが入る
 *   5. 写真のアップロード欄だけは Apps Script で作れないので、各フォームの編集画面で
 *      「ファイルのアップロード」質問を手で1つ追加する（手順書を参照）。
 *      リール用に動画も受け取れるよう、ファイルの種類は「画像」と「動画」を許可し、
 *      最大ファイル数は10、最大サイズは1GBにする
 */
function createForms() {
  const ss = SpreadsheetApp.getActive();
  const types = ss.getSheetByName('リスト').getRange('A2:A10').getValues().flat().filter(String);
  const setting = ss.getSheetByName('設定');

  // ① 素材入力フォーム（Discord の通知から開く。投稿IDは事前入力される）
  const f1 = FormApp.create('陽だまりcafe 投稿の素材入力');
  f1.setDescription('Discordで届いたリンクから開くと、投稿IDが入った状態になります。分かる項目だけ入れて送信してください。後から同じリンクで送り直すと、新しい内容で上書きされます。');
  const idItem = f1.addTextItem().setTitle('投稿ID').setHelpText('自動で入っています。変更しないでください').setRequired(true);
  f1.addTextItem().setTitle('入力した人').setRequired(true);
  f1.addTextItem().setTitle('画像に入れる見出し（メニュー名など）').setHelpText('20文字以内が目安');
  f1.addTextItem().setTitle('価格（税込・数字だけ）')
    .setValidation(FormApp.createTextValidation().requireNumber().build());
  f1.addParagraphTextItem().setTitle('本文素材（伝えたいこと・メモ書きでOK）')
    .setHelpText('味・おすすめポイント・期間など。文章はAIが整えます');
  f1.addTextItem().setTitle('追加ハッシュタグ（任意）').setHelpText('ハッシュタグは定番タグと合わせて1投稿3個までです');
  f1.setDestination(FormApp.DestinationType.SPREADSHEET, ss.getId());

  // 事前入力URL（{ID} の部分に投稿IDが入る）
  const pre = f1.createResponse().withItemResponse(idItem.asTextItem().createResponse('{ID}')).toPrefilledUrl();
  setting.getRange('B2').setValue(pre.replace('%7BID%7D', '{ID}'));

  // ② ラインナップ提案フォーム（スタッフが投稿ネタを出す）
  const f2 = FormApp.create('陽だまりcafe 投稿ネタの提案');
  f2.setDescription('「こんな投稿をしたい」を気軽に送ってください。採用されたら投稿予定に入り、必要な素材はDiscordでお知らせします。');
  f2.addTextItem().setTitle('提案した人').setRequired(true);
  f2.addListItem().setTitle('投稿の種類').setChoiceValues(types).setRequired(true);
  f2.addMultipleChoiceItem().setTitle('投稿形式')
    .setChoiceValues(['フィード', 'ストーリー', 'リール'])
    .setHelpText('リールは縦向きの動画が必要です。迷ったらフィード');
  f2.addDateItem().setTitle('投稿したい日（任意）');
  f2.addTextItem().setTitle('テーマ・見出し').setRequired(true);
  f2.addParagraphTextItem().setTitle('内容・伝えたいこと');
  f2.setDestination(FormApp.DestinationType.SPREADSHEET, ss.getId());
  setting.getRange('B3').setValue(f2.getPublishedUrl());

  SpreadsheetApp.flush();
  Utilities.sleep(3000);
  renameResponseSheet_(ss, f1, '素材入力の回答');
  renameResponseSheet_(ss, f2, 'ネタ提案の回答');

  Logger.log('素材入力フォーム（編集）: ' + f1.getEditUrl());
  Logger.log('ネタ提案フォーム（編集）: ' + f2.getEditUrl());
}

function renameResponseSheet_(ss, form, name) {
  // 「反映済み」「採用」のチェック列は、写真の質問を足した後に Claude の毎日のタスクが右端に追加する
  const id = form.getId();
  const sheet = ss.getSheets().find(s => {
    const url = s.getFormUrl();
    return url && url.indexOf(id) !== -1;
  });
  if (!sheet) { Logger.log('回答シートが見つかりません: ' + name); return; }
  sheet.setName(name);
  sheet.setFrozenRows(1);
}
