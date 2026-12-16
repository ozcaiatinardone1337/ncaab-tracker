/**
 * NCAAB tracker: refreshes the "Teams" and "Underperformers vs. Current Ranking" tabs from GitHub every hour.
 *
 * One-time setup (in the Google Sheet): Extensions > Apps Script, replace everything with this
 * file, Save, choose "setup" in the function menu, Run, and allow access when Google asks.
 *
 * It only ever replaces the data with a newer, complete copy: if GitHub is unreachable or the
 * file looks wrong (not 365 teams, columns missing), the sheet is left as it was.
 */
var REPO = 'ozcaiatinardone1337/ncaab-tracker';
var BRANCH = 'claude/tracker-data';
var TAB = 'Teams';
var NUMERIC = ['AP', 'Avg margin', 'Rating', 'Rating rank', 'Avg vs line', 'Rest days', 'My line'];
var LINKS = {'Injury report': 'Injury report', 'ESPN team page': 'ESPN page'};
var UNDER_TAB = 'Underperformers vs. Current Ranking';
var UNDER_NUMERIC = ['AP', 'Cover %', 'Avg vs line', 'Results rank', 'Market rank', 'Market premium (pts)'];
var GROUP_COLORS = {'Good, overpriced': '#fff2cc', 'Good, fairly priced (likely luck)': '#d9ead3',
                    'Underperforming (priced on reputation)': '#f4cccc', 'Mediocre, fairly priced': '#eeeeee'};

function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('updateTracker').timeBased().everyHours(1).create();
  PropertiesService.getScriptProperties().deleteProperty('sha');
  updateTracker();
}

function latestSha_() {
  try {
    var r = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/commits/' + encodeURIComponent(BRANCH),
                              {muteHttpExceptions: true, headers: {Accept: 'application/vnd.github.sha'}});
    if (r.getResponseCode() === 200) return r.getContentText().trim();
  } catch (e) {}
  return null;
}

function fetchText_(path, sha) {
  var url = sha ? 'https://raw.githubusercontent.com/' + REPO + '/' + sha + '/' + path
                : 'https://raw.githubusercontent.com/' + REPO + '/' + BRANCH + '/' + path + '?t=' + Date.now();
  var r = UrlFetchApp.fetch(url, {muteHttpExceptions: true});
  if (r.getResponseCode() !== 200) throw new Error('GitHub returned ' + r.getResponseCode() + ' for ' + path);
  return r.getContentText('UTF-8');
}

function updateTracker() {
  var props = PropertiesService.getScriptProperties();
  var sha = latestSha_();
  if (sha && sha === props.getProperty('sha')) return;           // nothing new
  var rows = Utilities.parseCsv(fetchText_('data/teams.csv', sha));
  var status = {};
  try { status = JSON.parse(fetchText_('data/status.json', sha)); } catch (e) {}
  var header = rows[0];
  if (rows.length - 1 !== 365 || header.indexOf('Team') !== 0 || header.indexOf('Record') < 0) {
    throw new Error('teams.csv looks wrong (' + (rows.length - 1) + ' rows); sheet left unchanged');
  }
  var ss = SpreadsheetApp.getActive();
  var sh = ss.getSheetByName(TAB) || ss.insertSheet(TAB);
  var data = rows.map(function (r, i) {
    return r.map(function (v, j) {
      var col = header[j];
      if (i === 0) return v;
      if (NUMERIC.indexOf(col) >= 0) return v === '' ? '' : Number(v);
      if (LINKS[col] && v) return '=HYPERLINK("' + v + '","' + LINKS[col] + '")';
      return v;
    });
  });
  sh.clear();
  var range = sh.getRange(1, 1, data.length, header.length);
  // text format first so records like 9–1 and dates stay as typed
  range.setNumberFormat('@');
  NUMERIC.forEach(function (c) {
    var j = header.indexOf(c);
    if (j >= 0) sh.getRange(2, j + 1, data.length - 1, 1).setNumberFormat(c === 'AP' || c === 'Rating rank' || c === 'Rest days' ? '0' : '0.0;-0.0;0');
  });
  range.setValues(data);
  sh.getRange(1, 1, 1, header.length).setFontWeight('bold').setBackground('#1f3a5f').setFontColor('#ffffff').setWrap(true);
  sh.setFrozenRows(1);
  sh.setFrozenColumns(1);
  if (sh.getFilter()) sh.getFilter().remove();
  range.createFilter();
  var note = 'Updated ' + Utilities.formatDate(new Date(), 'America/New_York', 'EEE MMM d, h:mm a') + ' ET';
  if (status.games_through) note += ' | games through ' + status.games_through;
  sh.getRange(1, 1).setNote(note);
  try { updateUnderperformers_(ss, sha, note); } catch (e) { Logger.log('underperformers tab skipped: ' + e); }
  ss.rename('NCAAB 2026-27 Team Tracker');
  if (sha) props.setProperty('sha', sha);
}

function updateUnderperformers_(ss, sha, note) {
  var rows = Utilities.parseCsv(fetchText_('data/underperformers.csv', sha));
  var header = rows[0];
  if (header[0] !== 'Team' || header.indexOf('Group') < 0 || header.indexOf('Market premium (pts)') < 0) {
    throw new Error('underperformers.csv looks wrong');
  }
  var sh = ss.getSheetByName(UNDER_TAB) || ss.insertSheet(UNDER_TAB);
  var data = rows.map(function (r, i) {
    return r.map(function (v, j) {
      if (i === 0) return v;
      if (UNDER_NUMERIC.indexOf(header[j]) >= 0) return v === '' ? '' : Number(v);
      return v;
    });
  });
  sh.clear();
  if (sh.getFilter()) sh.getFilter().remove();
  var range = sh.getRange(1, 1, data.length, header.length);
  range.setNumberFormat('@');
  UNDER_NUMERIC.forEach(function (c) {
    var j = header.indexOf(c);
    if (j >= 0 && data.length > 1) sh.getRange(2, j + 1, data.length - 1, 1).setNumberFormat(c === 'Avg vs line' || c === 'Market premium (pts)' ? '0.0;-0.0;0' : '0');
  });
  range.setValues(data);
  var g = header.indexOf('Group');
  for (var i = 1; i < data.length; i++) {
    var color = GROUP_COLORS[data[i][g]];
    if (color) sh.getRange(i + 1, 1, 1, header.length).setBackground(color);
  }
  sh.getRange(1, 1, 1, header.length).setFontWeight('bold').setBackground('#1f3a5f').setFontColor('#ffffff').setWrap(true);
  sh.setFrozenRows(1);
  sh.setFrozenColumns(1);
  range.createFilter();
  sh.getRange(1, 1).setNote(note + '\n\nResults rank: how well the team has actually played (score margins). ' +
    'Market rank: how good the DraftKings closing lines assume it is. Market premium: points per game the market rates ' +
    'the team above its results. Groups: Good, overpriced = top-50 results, premium 4+. Good, fairly priced = top-50 ' +
    'results, premium under 4 (losing ATS record most likely luck). Underperforming = results outside the top 50, ' +
    'premium 2.5+ (priced on reputation). Lists Power-conference and ranked teams covering under 50% or averaging 2+ points worse than the line.');
}
