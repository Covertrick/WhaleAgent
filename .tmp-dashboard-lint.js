const fs = require('fs');
const p = 'C:/Project/Tiny-Claude-Code/agent/admin/static/dashboard.html';
const s = fs.readFileSync(p, 'utf8');
const html = s.slice(s.indexOf('<body'));
const count = (re) => (html.match(re) || []).length;
const tags = ['div', 'section', 'template', 'span', 'p', 'button', 'nav', 'aside', 'main',
  'table', 'thead', 'tbody', 'tr', 'td', 'th', 'select', 'option', 'a', 'label',
  'h1', 'h2', 'h3', 'textarea', 'pre', 'ul', 'li'];
let bad = 0;
for (const t of tags) {
  const open = count(new RegExp('<' + t + '(?=[\\s>])', 'g'));
  const close = count(new RegExp('</' + t + '>', 'g'));
  if (open !== close) { console.log('TAG_MISMATCH', t, 'open=' + open, 'close=' + close); bad++; }
}
console.log('tag_mismatches=' + bad);

const ids = [...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);
const dup = ids.filter((x, i) => ids.indexOf(x) !== i);
console.log('ids=' + JSON.stringify(ids));
console.log('duplicate_ids=' + JSON.stringify([...new Set(dup)]));

const vshow = [...html.matchAll(/v-show="tab==='([a-zA-Z]+)'"/g)].map((m) => m[1]);
const vshowDup = vshow.filter((x, i) => vshow.indexOf(x) !== i);
console.log('v_show=' + JSON.stringify(vshow));
console.log('v_show_duplicates=' + JSON.stringify([...new Set(vshowDup)]));

console.log('v_html=' + count(/v-html/g));
console.log('innerHTML=' + count(/innerHTML/g));
console.log('new_deps_script_tags=' + count(/<script\s+src=/g));

// setup() return 覆盖检查
const retStart = html.lastIndexOf('return {');
const retEnd = html.indexOf('};', retStart);
const ret = html.slice(retStart, retEnd);
const required = ['navGroups', 'inspectorNavItems', 'isInspectorTab', 'selRunId', 'selRun',
  'runOptions', 'runOptionsLoading', 'runOptionsErr', 'loadRunOptions', 'missing', 'valText', 'shortHash',
  'stateData', 'stateDataErr', 'stateDataLoading', 'stateHistory', 'stateHistoryErr', 'stateHistoryLoading',
  'stateHistoryNote', 'stateSelVersion', 'stateView', 'versionOptions', 'stateDiff', 'stateDiffErr',
  'stateDiffLoading', 'diffFrom', 'diffTo', 'loadState', 'loadStateHistory', 'refreshStateAll',
  'pickStateVersion', 'loadStateDiff', 'diffOpCls', 'diffRowCls', 'diffSign',
  'evidenceData', 'evidenceErr', 'evidenceLoading', 'evidenceItems', 'evidenceTimeline', 'loadEvidence',
  'evidenceTypeText', 'evidenceTypeCls', 'evidenceTypeDot',
  'planData', 'planErr', 'planLoading', 'planNodes', 'planTimeline', 'loadPlans', 'nodeStatusRecorded',
  'planEventText', 'intentsData', 'intentsErr', 'intentsLoading', 'intentList', 'intentStats', 'loadIntents',
  'isUnknownStatus', 'intentStatusText', 'intentStatusCls'];
const missingKeys = required.filter((k) => !new RegExp('(^|[\\s,{])' + k + '\\s*[,}]').test(ret));
console.log('return_missing=' + JSON.stringify(missingKeys));

// 模板里引用但 return 未暴露的常见新增标识符（粗查）
const tpl = html.slice(0, html.indexOf('<script>'));
const tplIds = [...new Set([...tpl.matchAll(/\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(/g)].map((m) => m[1]))];
const ignored = new Set(['if', 'for', 'return', 'function', 'String', 'Number', 'Array', 'Object', 'Math']);
const notExposed = tplIds.filter((n) => !ignored.has(n) && !new RegExp('(^|[\\s,{])' + n + '\\s*[,}]').test(ret));
console.log('template_calls_not_in_return=' + JSON.stringify(notExposed));

// run 相关接口
const apis = [...new Set([...s.matchAll(/'\/api\/runs[^']*'/g)].map((m) => m[0]))];
console.log('run_apis=' + JSON.stringify(apis));
