/** @OnlyCurrentDoc  Limits the script to this one spreadsheet: it cannot open your other files. */
/**
 * Job radar -> Google Sheet. Paste into the sheet's Extensions > Apps Script, then deploy as a web app
 * (README, "Google Sheet"). Each radar run POSTs {token, companies, openings} here.
 *
 * Companies tab: rewritten every run from state/companies.json.
 * Openings tab:  one row per job, newest day first, then company, then score. Each day starts with a header row
 *                ("2026-12-15 · 11 openings") whose rows form a group you can fold with its -/+ button; the headers
 *                and groups are rebuilt every run. A job seen again updates its row. Status, Outcome and Notes
 *                (after "Job ID") are yours: the radar sets Status to "To apply" on a new row and never touches them
 *                again; they stay with their row when the tab is sorted.
 */
const COMPANY_HEADER = ['Company', 'Platform', 'Career portal', 'Feed key', 'Failed runs'];
const OPENING_HEADER = ['Date found', 'Company', 'Title', 'Location', 'Posted', 'Source', 'Score', 'Why', 'Apply link', 'Job ID'];
const TRACK_HEADER = ['Status', 'Outcome', 'Notes'];  // filled by you
const STATUS = ['To apply', 'Applied', 'Skipped'];
const OUTCOME = ['Shortlisted', 'Rejected', 'No reply', 'Offer'];
const DAY_HEADER = /^\S+ · \d+ openings?$/;  // column A of a day header row; such rows have no Job ID

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  const token = PropertiesService.getScriptProperties().getProperty('RADAR_TOKEN');
  if (!token || data.token !== token) return reply({ ok: false, error: 'bad token' });

  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    writeCompanies(tab(ss, 'Companies', COMPANY_HEADER), data.companies || []);
    const openings = tab(ss, 'Openings', OPENING_HEADER.concat(TRACK_HEADER));
    ungroupDays(openings);  // job rows only from here: upsert and sort never see a day header
    const added = upsertOpenings(openings, data.openings || []);
    formatOpenings(openings);
    groupDays(openings);
    return reply({ ok: true, companies: (data.companies || []).length, openings_added: added });
  } finally {
    lock.releaseLock();
  }
}

function tab(ss, name, header) {
  const sheet = ss.getSheetByName(name) || ss.insertSheet(name);
  sheet.getRange(1, 1, 1, header.length).setValues([header]).setFontWeight('bold');
  sheet.setFrozenRows(1);
  return sheet;
}

function formatOpenings(sheet) {  // every run, so rows added since get it too: dropdowns, score colours
  const col = OPENING_HEADER.length + 1, rows = sheet.getMaxRows() - 1;
  const list = values => SpreadsheetApp.newDataValidation().requireValueInList(values, true).build();
  sheet.getRange(2, col, rows, 1).setDataValidation(list(STATUS));
  sheet.getRange(2, col + 1, rows, 1).setDataValidation(list(OUTCOME));
  const score = sheet.getRange('G2:G');
  const rule = formula => SpreadsheetApp.newConditionalFormatRule().setRanges([score]).whenFormulaSatisfied(formula);
  sheet.setConditionalFormatRules([  // High 75+, Medium 55+, Low; blank cells (day headers) stay plain
    rule('=AND(ISNUMBER($G2), $G2 >= 75)').setBackground('#c8e6c9').build(),
    rule('=AND(ISNUMBER($G2), $G2 >= 55)').setBackground('#fff3c4').build(),
    rule('=AND(ISNUMBER($G2), $G2 < 55)').setBackground('#eeeeee').build(),
  ]);
}

function ungroupDays(sheet) {
  const last = sheet.getLastRow();
  if (last < 2) return;
  const rows = sheet.getRange(2, 1, last - 1, OPENING_HEADER.length).getDisplayValues();
  for (let i = rows.length - 1; i >= 0; i--) {  // bottom-up: deleting a row never shifts one still to check
    if (rows[i][OPENING_HEADER.length - 1] !== '' || !DAY_HEADER.test(rows[i][0])) continue;
    const below = i + 3;  // first job row of that day
    if (below <= sheet.getMaxRows() && sheet.getRowGroupDepth(below) > 0) sheet.getRowGroup(below, 1).remove();
    sheet.deleteRow(i + 2);
  }
}

function groupDays(sheet) {
  const last = sheet.getLastRow();
  if (last < 2) return;
  sheet.setRowGroupControlPosition(SpreadsheetApp.GroupControlTogglePosition.BEFORE);  // -/+ on the header row
  const width = sheet.getLastColumn();
  const days = sheet.getRange(2, 1, last - 1, 1).getDisplayValues().map(r => r[0]);
  let end = days.length;
  while (end > 0) {  // bottom-up: inserting a header never shifts a day still to do
    let start = end - 1;
    while (start > 0 && days[start - 1] === days[end - 1]) start--;
    const top = start + 2, n = end - start;  // sheet row of the day's first job, jobs that day
    sheet.insertRowBefore(top);
    sheet.getRange(top, 1, 1, width).clearDataValidations().clearFormat().setFontWeight('bold').setBackground('#dfe3ea');
    sheet.getRange(top, 1).setValue(`${days[end - 1]} · ${n} opening${n === 1 ? '' : 's'}`);
    sheet.getRange(top + 1, 1, n, 1).shiftRowGroupDepth(1);
    end = start;
  }
}

function writeCompanies(sheet, companies) {
  const last = sheet.getLastRow();
  if (last > 1) sheet.getRange(2, 1, last - 1, COMPANY_HEADER.length).clearContent();
  const rows = companies.map(c => [c.name, c.platform, c.portal, c.key, c.fails]);
  if (rows.length) sheet.getRange(2, 1, rows.length, COMPANY_HEADER.length).setValues(rows);
}

function upsertOpenings(sheet, openings) {
  const width = OPENING_HEADER.length;
  const idCol = width;  // Job ID is the last radar column
  const last = sheet.getLastRow();
  const ids = last > 1 ? sheet.getRange(2, idCol, last - 1, 1).getValues().map(r => String(r[0])) : [];
  let added = 0;
  openings.forEach(o => {
    const row = [o.date_found, o.company, o.title, o.location, o.posted, o.source, o.score, o.why, o.url, o.id];
    const at = ids.indexOf(o.id);
    if (at >= 0) {
      row[0] = sheet.getRange(at + 2, 1).getValue();  // keep the day it was first found
      sheet.getRange(at + 2, 1, 1, width).setValues([row]);
    } else {
      sheet.appendRow(row.concat([STATUS[0]]));
      ids.push(o.id);
      added++;
    }
  });
  const rows = sheet.getLastRow() - 1;
  if (rows > 1) {  // group: newest day first, then company, then best score
    sheet.getRange(2, 1, rows, sheet.getLastColumn()).sort([
      { column: 1, ascending: false }, { column: 2, ascending: true }, { column: 7, ascending: false }]);
  }
  return added;
}

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
