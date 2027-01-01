/**
 * 「陽だまりcafe シフト希望」フォームを作り、毎月の候補日に自動で作り変えるスクリプト。
 *
 * 使い方（1回だけ）: script.new に貼り、関数 setup を選んで「実行」し、権限を許可する。
 * カフェのアカウントでも個人のアカウントでもよい（シフト表を編集できるアカウントなら動く）。
 * 終わるとシフト表の「シフト希望の受付」タブの B4 にフォームのURLが入る。URLは毎月同じ。
 *
 * そのあとは10分ごとに自動で動き、
 *   - 「シフト希望の受付」タブの対象月・締め切り・候補日が変わると、フォームの質問を入れ替えて受付を始める
 *   - 締め切りが来ると受付を止める
 *   - 回答が届くと「シフト希望の回答」タブに1行で書く（同じ人が出し直したら、新しい行が有効）
 */
// シフト表はリンクを知っていれば誰でも編集できるので、IDをこの公開リポジトリに書かない。実行するときに入れる
const SHIFT_ID = 'ここにシフト表のID';
const ENTRY = 'シフト希望の受付';
const ANSWERS = 'シフト希望の回答';
const HEADERS = ['送信日時', '対象月', '名前', '◯ 入れる日', '△ 調整すれば入れる日', '入りたい回数', 'コメント'];
const NEW_NAME = 'リストにない（下の欄に名前を書く）';
const MARKS = ['◯', '△', '×'];

function setup() {
  const props = PropertiesService.getScriptProperties();
  const book = SpreadsheetApp.openById(SHIFT_ID);
  if (!props.getProperty('FORM_ID')) {
    if (book.getSheetByName(ENTRY).getRange('B4').getDisplayValue()) {
      throw new Error('フォームはもう作られています（「' + ENTRY + '」タブのB4）。作り直すときは、B4を空にしてから実行してください。');
    }
    const form = FormApp.create('陽だまりcafe シフト希望');
    const ids = {
      name: form.addListItem().setTitle('名前').setChoiceValues([NEW_NAME]).setRequired(true).getId(),
      other: form.addTextItem().setTitle('名前がリストにない人は、ここに書いてください').getId(),
      days: form.addGridItem().setTitle('入れる日').setHelpText('◯ 入れる　△ 調整すれば入れる　× 入れない').setRows(['-']).setColumns(MARKS).setRequired(true).getId(),
      max: form.addListItem().setTitle('入りたい回数').setHelpText('決まっていれば選んでください。空欄なら、おまかせです').setChoiceValues(['1', '2', '3', '4', '5', '6', '7', '8']).getId(),
      comment: form.addParagraphTextItem().setTitle('コメント').setHelpText('時間の都合など。メンバー全員が見られます').getId(),
    };
    form.setConfirmationMessage('ありがとうございます。変更したいときは、締め切りまでにもう一度送ってください。新しいほうが有効になります。');
    form.setPublished(true);
    props.setProperties({ FORM_ID: form.getId(), ITEMS: JSON.stringify(ids) });
  }
  if (!book.getSheetByName(ANSWERS)) {
    const sheet = book.insertSheet(ANSWERS, book.getNumSheets());
    sheet.getRange('A:G').setNumberFormat('@');
    sheet.getRange(1, 1, 1, HEADERS.length).setValues([HEADERS]).setFontWeight('bold');
    sheet.setFrozenRows(1);
  }
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  const form = FormApp.openById(props.getProperty('FORM_ID'));
  ScriptApp.newTrigger('onAnswer').forForm(form).onFormSubmit().create();
  ScriptApp.newTrigger('sync').timeBased().everyMinutes(10).create();
  props.deleteProperty('KEY');
  sync();
  Logger.log('できました。フォームのURL（メンバーに配るもの）: ' + form.getPublishedUrl());
}

/** 「シフト希望の受付」タブの内容をフォームに反映する。10分ごとに動く。 */
function sync() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) return;
  try {
    const props = PropertiesService.getScriptProperties();
    const book = SpreadsheetApp.openById(SHIFT_ID);
    const sheet = book.getSheetByName(ENTRY);
    const form = FormApp.openById(props.getProperty('FORM_ID'));
    const want = readEntry_(sheet.getDataRange().getDisplayValues());
    const names = memberNames_(book);
    const open = !!want && new Date() < want.until;
    if (open) {
      const key = JSON.stringify([want.month, want.untilText, want.days, names]);
      if (key !== props.getProperty('KEY')) {
        const ids = JSON.parse(props.getProperty('ITEMS'));
        const m = Number(want.month.slice(5));
        form.setTitle('陽だまりcafe ' + m + '月のシフト希望');
        form.setDescription('締め切り: ' + want.untilText + '\n' + want.days.filter(d => d.memo).map(d => d.label + ' ' + d.memo).join('\n'));
        form.getItemById(ids.name).asListItem().setChoiceValues(names.concat(NEW_NAME));
        form.getItemById(ids.days).asGridItem().setTitle(m + '月の入れる日').setRows(want.days.map(d => d.label));
        props.setProperties({ KEY: key, MONTH: want.month });
      }
    }
    if (form.isAcceptingResponses() !== open) form.setAcceptingResponses(open);
    const state = !want ? '記入待ち' : open ? '受付中' : '締め切り';
    const now = sheet.getRange('B3:B4').getDisplayValues();
    if (now[0][0] !== state || !now[1][0]) sheet.getRange('B3:B4').setValues([[state], [form.getPublishedUrl()]]);
  } finally {
    lock.releaseLock();
  }
}

/** 回答を「シフト希望の回答」タブに書く。 */
function onAnswer(e) {
  const props = PropertiesService.getScriptProperties();
  const ids = JSON.parse(props.getProperty('ITEMS'));
  const got = {};
  e.response.getItemResponses().forEach(r => { got[r.getItem().getId()] = r; });
  const text = id => (got[id] ? String(got[id].getResponse()).trim() : '');
  const marks = { '◯': [], '△': [] };
  const grid = got[ids.days];
  grid.getResponse().forEach((mark, i) => { if (marks[mark]) marks[mark].push(grid.getItem().asGridItem().getRows()[i]); });
  const name = text(ids.name) === NEW_NAME ? text(ids.other) + '（新しい人）' : text(ids.name);
  const row = [Utilities.formatDate(e.response.getTimestamp(), 'Asia/Tokyo', 'yyyy-MM-dd HH:mm:ss'), props.getProperty('MONTH'),
    name, marks['◯'].join('、'), marks['△'].join('、'), text(ids.max), text(ids.comment)];
  const lock = LockService.getScriptLock();
  lock.waitLock(60000);
  try {
    SpreadsheetApp.openById(SHIFT_ID).getSheetByName(ANSWERS).appendRow(row.map(plain_));
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }
}

/** 受付タブの表を読む。必要な項目がそろっていなければ null。 */
function readEntry_(rows) {
  const month = (rows[0] || [])[1] || '';
  const m = /^(20\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d)$/.exec((rows[1] || [])[1] || '');
  const days = rows.slice(6).filter(r => r[0]).map(r => ({ label: r[0].trim(), memo: (r[1] || '').trim() }));
  if (!/^20\d\d-(0[1-9]|1[0-2])$/.test(month) || !m || !days.length) return null;
  const until = new Date(m[1] + '-' + m[2] + '-' + m[3] + 'T' + m[4] + ':' + m[5] + ':00+09:00');
  const w = '日月火水木金土'[new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).getUTCDay()];
  return { month, until, untilText: Number(m[2]) + '/' + Number(m[3]) + '(' + w + ') ' + m[4] + ':' + m[5], days };
}

/** いちばん新しい月のシフト表から、メンバーの名前を読む。 */
function memberNames_(book) {
  const tabs = book.getSheets().filter(s => /^20\d\d_\d{1,2}$/.test(s.getName()));
  const order = s => { const [y, m] = s.getName().split('_').map(Number); return y * 12 + m; };
  const latest = tabs.sort((a, b) => order(b) - order(a))[0];
  const names = [];
  for (const [name] of latest.getRange('B5:B60').getDisplayValues()) {
    if (!name.trim() || name.trim() === '備考') break;
    names.push(name.trim());
  }
  return names;
}

/** 数式として動かないように、そのままの文字にする。 */
function plain_(value) {
  return /^[=+\-@]/.test(value) ? "'" + value : value;
}
