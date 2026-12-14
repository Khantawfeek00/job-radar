/** @OnlyCurrentDoc  Limits the script to this one spreadsheet: it cannot open your other files. */
/**
 * Job radar -> Google Sheet. Paste into the sheet's Extensions > Apps Script, then deploy as a web app
 * (README, "Google Sheet"). Each radar run POSTs {token, companies, openings} here.
 *
 * Companies tab: rewritten every run from state/companies.json.
 * Openings tab:  one row per job, newest day first, grouped by day then company. A job seen again updates its
 *                row. Status, Outcome and Notes (after "Job ID") are yours: the radar sets Status to "To apply"
 *                on a new row and never touches them again; they stay with their row when the tab is sorted.
 */
const COMPANY_HEADER = ['Company', 'Platform', 'Career portal', 'Feed key', 'Failed runs'];
const OPENING_HEADER = ['Date found', 'Company', 'Title', 'Location', 'Posted', 'Source', 'Score', 'Why', 'Apply link', 'Job ID'];
const TRACK_HEADER = ['Status', 'Outcome', 'Notes'];  // filled by you
const STATUS = ['To apply', 'Applied', 'Skipped'];
const OUTCOME = ['Shortlisted', 'Rejected', 'No reply', 'Offer'];

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  const token = PropertiesService.getScriptProperties().getProperty('RADAR_TOKEN');
  if (!token || data.token !== token) return reply({ ok: false, error: 'bad token' });

  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    writeCompanies(tab(ss, 'Companies', COMPANY_HEADER), data.companies || []);
    const added = upsertOpenings(openingsTab(ss), data.openings || []);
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

function openingsTab(ss) {
  const fresh = !ss.getSheetByName('Openings');
  const sheet = tab(ss, 'Openings', OPENING_HEADER.concat(TRACK_HEADER));
  if (fresh) {  // one-time setup: dropdowns for tracking, score colours (High 75+, Medium 55+, Low)
    const col = OPENING_HEADER.length + 1;
    const list = values => SpreadsheetApp.newDataValidation().requireValueInList(values, true).build();
    sheet.getRange(2, col, sheet.getMaxRows() - 1, 1).setDataValidation(list(STATUS));
    sheet.getRange(2, col + 1, sheet.getMaxRows() - 1, 1).setDataValidation(list(OUTCOME));
    const score = sheet.getRange('G2:G');
    const rule = () => SpreadsheetApp.newConditionalFormatRule().setRanges([score]);
    sheet.setConditionalFormatRules([
      rule().whenNumberGreaterThanOrEqualTo(75).setBackground('#c8e6c9').build(),
      rule().whenNumberGreaterThanOrEqualTo(55).setBackground('#fff3c4').build(),
      rule().whenNumberLessThan(55).setBackground('#eeeeee').build(),
    ]);
  }
  return sheet;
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
