/**
 * 「陽だまりcafe 投稿依頼フォーム」を作り、投稿管理表（台帳）につなぐスクリプト。
 *
 * 1つのフォームで次の2つを受け取る。
 *   - 新しく投稿を依頼する（種類・形式・希望日 → 素材）
 *   - Discord で届いた投稿IDに、足りない素材を追加する（投稿IDは事前入力される）
 *
 * 使い方（1回だけ）: 関数 createForm を選んで「実行」し、権限を許可する。
 * 終わると台帳の「設定」タブにフォームのURLが入る。
 * 写真のアップロード欄だけは Apps Script で作れないので、最後に手で1つ追加する:
 *   フォームの編集画面のいちばん下に「ファイルのアップロード」の質問を足す。
 *   タイトル「写真・動画」、種類は「画像」と「動画」、最大10ファイル、最大1GB。
 */
const LEDGER_ID = '1V8l-zHzc_3wMtOsx5_bTrIzqT_dyfzg4vXbH0gntayM';
const RESPONSE_SHEET = '投稿依頼の回答';
const NEW_REQUEST = '新しく投稿を依頼する';
const ADD_MATERIAL = 'Discordで届いた投稿に素材を追加する';

function createForm() {
  const ss = SpreadsheetApp.openById(LEDGER_ID);
  const setting = ss.getSheetByName('設定');
  if (setting.getRange('B3').getValue()) {
    throw new Error('フォームはもう作られています（設定タブのB3）。作り直すときは、設定タブのB2とB3を空にしてから実行してください。');
  }
  const types = columnValues_(ss.getSheetByName('リスト'), 'テンプレート種別');
  const formats = columnValues_(ss.getSheetByName('リスト'), '投稿形式');

  const form = FormApp.create('陽だまりcafe 投稿依頼フォーム');
  form.setDescription('インスタに載せたいことを送るフォームです。分かる項目だけでOK。文章とデザインはAIが整えます。\n足りない素材は、あとからDiscordでお知らせします。');
  form.setConfirmationMessage('ありがとうございます。次の自動チェック（毎日7:47と16:47ごろ）で投稿予定に入ります。');

  // 1ページ目
  form.addTextItem().setTitle('依頼した人').setRequired(true);
  const purpose = form.addMultipleChoiceItem().setTitle('ご用件').setRequired(true);

  // 新しい依頼
  const newPage = form.addPageBreakItem().setTitle('投稿の種類と希望日');
  form.addListItem().setTitle('投稿の種類').setChoiceValues(types).setRequired(true);
  form.addMultipleChoiceItem().setTitle('投稿形式').setChoiceValues(formats).setRequired(true)
    .setHelpText('迷ったらフィード。ストーリーは24時間で消えます。リールは縦向きの動画が必要です');
  form.addDateItem().setTitle('投稿したい日').setHelpText('空欄なら、空いている日に入れます');
  form.addTimeItem().setTitle('投稿したい時刻').setHelpText('空欄なら、いつもの時刻にします');

  // 素材の追加
  const idPage = form.addPageBreakItem().setTitle('素材を追加する投稿');
  const idItem = form.addTextItem().setTitle('投稿ID').setRequired(true)
    .setHelpText('Discordのリンクから開くと自動で入っています。変更しないでください');

  // 共通の素材ページ
  const materialPage = form.addPageBreakItem().setTitle('投稿の素材')
    .setHelpText('分かる項目だけ入れてください。素材の追加では、空欄の項目は前の内容のまま残ります。');
  form.addTextItem().setTitle('画像に入れる見出し').setHelpText('メニュー名やイベント名など。20文字以内が目安');
  form.addTextItem().setTitle('価格（税込・数字だけ）')
    .setValidation(FormApp.createTextValidation().setHelpText('数字だけで入れてください（例: 850）').requireNumber().build());
  form.addParagraphTextItem().setTitle('伝えたいこと')
    .setHelpText('日時・味・おすすめポイントなど。メモ書きでOK。ここに書いていない事実はAIが足しません');
  form.addTextItem().setTitle('追加ハッシュタグ').setHelpText('任意。ハッシュタグは定番と合わせて1投稿3個までです');

  // 行き先。setGoToPage は「この改ページの直前のページ」を終えたあとの行き先を決める
  purpose.setChoices([
    purpose.createChoice(NEW_REQUEST, newPage),
    purpose.createChoice(ADD_MATERIAL, idPage),
  ]);
  idPage.setGoToPage(materialPage);

  form.setDestination(FormApp.DestinationType.SPREADSHEET, LEDGER_ID);
  form.setPublished(true);

  // 台帳の「設定」にURLを書く（{ID} は毎日のタスクが投稿IDに置き換える）
  const prefilled = form.createResponse()
    .withItemResponse(purpose.createResponse(ADD_MATERIAL))
    .withItemResponse(idItem.createResponse('{ID}'))
    .toPrefilledUrl()
    .replace('%7BID%7D', '{ID}');
  setting.getRange('A2:C3').setValues([
    ['素材追加用のURL（投稿ID入り）', prefilled, '投稿依頼フォームを、投稿IDが入った状態で開くURL。{ID} の部分に投稿IDが入ります'],
    ['投稿依頼フォームURL', form.getPublishedUrl(), 'スタッフに配るURL'],
  ]);

  SpreadsheetApp.flush();
  Utilities.sleep(3000);
  renameResponseSheet_(form.getId());

  Logger.log('できました。次に、この編集画面のいちばん下に「ファイルのアップロード」の質問を足してください:');
  Logger.log(form.getEditUrl());
}

function columnValues_(sheet, header) {
  const [headers, ...rows] = sheet.getDataRange().getValues();
  const col = headers.indexOf(header);
  if (col < 0) throw new Error('「リスト」タブに見出しが見つかりません: ' + header);
  return rows.map(r => r[col]).filter(String);
}

function renameResponseSheet_(formId) {
  // 「反映済み」のチェック列は、写真の質問を足した後に毎日のタスクが右端に追加する
  const sheet = SpreadsheetApp.openById(LEDGER_ID).getSheets()
    .find(s => (s.getFormUrl() || '').includes(formId));
  if (!sheet) {
    Logger.log('回答タブが見つかりません。台帳に増えた「フォームの回答」タブの名前を「' + RESPONSE_SHEET + '」に変えてください');
    return;
  }
  sheet.setName(RESPONSE_SHEET);
}
