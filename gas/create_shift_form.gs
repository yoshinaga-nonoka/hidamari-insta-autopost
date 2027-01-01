/**
 * 「シフト希望」と「メンバー登録」の2つのフォームを作り、シフト希望を毎月の候補日に自動で作り変えるスクリプト。
 *
 * 使い方（1回だけ）: script.new に貼り、関数 setup を選んで「実行」し、権限を許可する。
 * カフェのアカウントでも個人のアカウントでもよい（シフト表を編集できるアカウントなら動く）。
 * 終わるとシフト表の「シフト希望の受付」タブの B4 と B5 にフォームのURLが入る。URLは毎月同じ。
 *
 * そのあとは10分ごとに自動で動き、
 *   - 「シフト希望の受付」タブの対象月・締め切り・候補日が変わると、フォームの質問を入れ替えて受付を始める
 *   - 締め切りが来ると受付を止める
 *   - 回答が届くと「シフト希望の回答」タブに1行で書く（同じ人が出し直したら、新しい行が有効）
 *   - メンバー登録が届くと「メンバー登録」タブに1行で書き、次のシフト希望から名前のリストに入れる
 */
// シフト表はリンクを知っていれば誰でも編集できるので、IDをこの公開リポジトリに書かない。実行するときに入れる
const SHIFT_ID = 'ここにシフト表のID';
const ENTRY = 'シフト希望の受付';
const ANSWERS = 'シフト希望の回答';
const MEMBERS = 'メンバー登録';
const HEADERS = ['送信日時', '対象月', '名前', '◯ 入れる日', '△ 調整すれば入れる日', '入りたい回数', 'コメント'];
const MEMBER_HEADERS = ['登録日時', '名前', 'Discord', 'やったことがある担当'];
const NEW_NAME = 'リストにない（下の欄に名前を書く）';
const MARKS = ['◯', '△', '×'];
const PLACEHOLDER = 'DISCORD_ID'; // 新しく入った人に送るとき、Bot がこの部分を本人のIDに置き換える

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
  if (!props.getProperty('MEMBER_FORM_ID')) {
    const form = FormApp.create('陽だまりcafe メンバー登録');
    const ids = {
      name: form.addListItem().setTitle('名前').setChoiceValues([NEW_NAME]).setRequired(true).getId(),
      other: form.addTextItem().setTitle('名前がリストにない人は、ここに書いてください').setHelpText('シフト表に載せる呼び名').getId(),
      discord: form.addTextItem().setTitle('Discord').setHelpText('数字が入っていれば、そのままで大丈夫です。空なら、Discordのユーザー名（英数字のもの。表示名ではありません）を書いてください').setRequired(true).getId(),
      roles: form.addCheckboxItem().setTitle('やったことがある担当').setHelpText('まだなければ空欄で大丈夫です').setChoiceValues(['キッチン', 'ドリンカー', 'ホール']).getId(),
    };
    form.setDescription('シフトの連絡に使います。名前・Discord・担当は、メンバー全員が見られるシフト表に載ります。');
    form.setConfirmationMessage('ありがとうございます。登録しました。');
    form.setPublished(true);
    props.setProperties({ MEMBER_FORM_ID: form.getId(), MEMBER_ITEMS: JSON.stringify(ids) });
  }
  addTab_(book, ANSWERS, HEADERS);
  addTab_(book, MEMBERS, MEMBER_HEADERS);
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  const form = FormApp.openById(props.getProperty('FORM_ID'));
  ScriptApp.newTrigger('onAnswer').forForm(form).onFormSubmit().create();
  ScriptApp.newTrigger('onRegister').forForm(FormApp.openById(props.getProperty('MEMBER_FORM_ID'))).onFormSubmit().create();
  ScriptApp.newTrigger('sync').timeBased().everyMinutes(10).create();
  props.deleteProperty('KEY');
  sync();
  Logger.log('できました。このあとは自動で動きます。フォームは Discord から案内されるので、URLを配る必要はありません。');
}

function addTab_(book, name, headers) {
  if (book.getSheetByName(name)) return;
  const sheet = book.insertSheet(name, book.getNumSheets());
  sheet.getRange('A:G').setNumberFormat('@');
  sheet.getRange(1, 1, 1, headers.length).setValues([headers]).setFontWeight('bold');
  sheet.setFrozenRows(1);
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
    const now = sheet.getRange('B3:B5').getDisplayValues();
    if (now[0][0] !== state || !now[1][0] || !now[2][0]) {
      sheet.getRange('B3:B5').setValues([[state], [form.getPublishedUrl()], [memberUrl_(props)]]);
    }
    const list = JSON.stringify(names);
    if (list !== props.getProperty('NAMES')) {
      const ids = JSON.parse(props.getProperty('MEMBER_ITEMS'));
      FormApp.openById(props.getProperty('MEMBER_FORM_ID')).getItemById(ids.name).asListItem().setChoiceValues(names.concat(NEW_NAME));
      props.setProperty('NAMES', list);
    }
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
  append_(ANSWERS, row);
}

/** メンバー登録を「メンバー登録」タブに書く。 */
function onRegister(e) {
  const ids = JSON.parse(PropertiesService.getScriptProperties().getProperty('MEMBER_ITEMS'));
  const got = {};
  e.response.getItemResponses().forEach(r => { got[r.getItem().getId()] = r.getResponse(); });
  const text = id => String(got[id] || '').trim();
  append_(MEMBERS, [Utilities.formatDate(e.response.getTimestamp(), 'Asia/Tokyo', 'yyyy-MM-dd HH:mm:ss'),
    text(ids.name) === NEW_NAME ? text(ids.other) : text(ids.name), text(ids.discord), [].concat(got[ids.roles] || []).join('、')]);
}

function append_(tab, row) {
  const lock = LockService.getScriptLock();
  lock.waitLock(60000);
  try {
    SpreadsheetApp.openById(SHIFT_ID).getSheetByName(tab).appendRow(row.map(plain_));
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }
}

/** メンバー登録フォームのURL。Discord の欄に、置き換え用の文字が入っている。 */
function memberUrl_(props) {
  const form = FormApp.openById(props.getProperty('MEMBER_FORM_ID'));
  const item = form.getItemById(JSON.parse(props.getProperty('MEMBER_ITEMS')).discord).asTextItem();
  return form.createResponse().withItemResponse(item.createResponse(PLACEHOLDER)).toPrefilledUrl();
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

/** いちばん新しい月のシフト表と「メンバー登録」から、メンバーの名前を読む。 */
function memberNames_(book) {
  const tabs = book.getSheets().filter(s => /^20\d\d_\d{1,2}$/.test(s.getName()));
  const order = s => { const [y, m] = s.getName().split('_').map(Number); return y * 12 + m; };
  const latest = tabs.sort((a, b) => order(b) - order(a))[0];
  const names = [];
  for (const [name] of latest.getRange('B5:B60').getDisplayValues()) {
    if (!name.trim() || name.trim() === '備考') break;
    names.push(name.trim());
  }
  const added = book.getSheetByName(MEMBERS).getDataRange().getDisplayValues().slice(1).map(r => r[1].trim());
  return [...new Set(names.concat(added))].filter(n => n);
}

/** 数式として動かないように、そのままの文字にする。 */
function plain_(value) {
  return /^[=+\-@]/.test(value) ? "'" + value : value;
}
