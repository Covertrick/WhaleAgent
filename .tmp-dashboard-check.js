const { createApp, ref, reactive, computed, watch, onMounted, onBeforeUnmount, nextTick } = Vue;
createApp({
  setup() {
    const me = ref(null), err = ref(''), metrics = ref(null);
    const schedules = ref([]), knowledge = ref([]);
    const vault = ref({ enabled: false, files: [], graph: { nodes: [], edges: [] } });
    const memQ = ref(''), vaultQ = ref(''), tab = ref('overview');
    const graphEl = ref(null);
    let chart = null;
    const tabs = [
      { id: 'sched', label: '待办' },
      { id: 'mem', label: '记忆' },
      { id: 'vault', label: 'Vault' },
      { id: 'runs', label: '运行' },
      { id: 'chat', label: '对话' },
      // —— WhaleAgent Control Center 新增页签 ——
      { id: 'overview', label: '概览' },
      { id: 'state', label: '状态' },
      { id: 'evidence', label: '证据' },
      { id: 'plan', label: '计划' },
      { id: 'ledger', label: '账本' },
      { id: 'knowledge', label: '知识' },
    ];
    // 左侧导航分组：每个导航项对应一个 tab 值，未激活不高亮
    const TAB_MAP = {};
    tabs.forEach(t => { TAB_MAP[t.id] = t; });
    const NAV_GROUPS = [
      { key: 'observe', label: '观察', ids: ['overview', 'runs', 'state', 'evidence'] },
      { key: 'talk', label: '对话', ids: ['chat'] },
      { key: 'exec', label: '执行', ids: ['plan', 'ledger'] },
      { key: 'data', label: '数据', ids: ['sched', 'knowledge', 'mem', 'vault'] },
    ];
    const navGroups = NAV_GROUPS.map(g => ({
      key: g.key, label: g.label, items: g.ids.map(id => TAB_MAP[id]).filter(Boolean),
    }));
    const inspectorNavItems = ['state', 'evidence', 'plan', 'ledger']
      .map(id => TAB_MAP[id]).filter(Boolean);
    const boardCols = [
      { key: 'pending', label: '进行中' },
      { key: 'done', label: '已完成' },
      { key: 'cancelled', label: '已取消' },
    ];
    const modal = reactive({
      open: false, mode: 'edit', title: '', content: '', download: '',
      kind: '', fields: [], error: '', saving: false, id: null,
    });
    const form = reactive({ title: '', text: '', due_at: '', category: 'todo', kind: 'note', path: '' });

    // —— 运行页签（Run Inspector）——
    const runs = ref([]), runsLoading = ref(false), runsErr = ref('');
    const curTrace = ref(null), traceDetail = ref(null);
    const traceLoading = ref(false), traceErr = ref('');
    const live = ref(false);
    const expanded = reactive({});
    const toast = ref('');
    let toastTimer = null, es = null;

    async function api(path, opts) {
      const r = await fetch(path, { credentials: 'same-origin', ...opts });
      if (!r.ok) throw new Error(await errText(r));
      const ct = r.headers.get('content-type') || '';
      if (ct.includes('application/json')) return r.json();
      return r.text();
    }
    // 把 FastAPI 的 {"detail": "..."} 还原成人能读的一句话
    async function errText(r) {
      const raw = await r.text();
      try {
        const j = JSON.parse(raw);
        if (j && j.detail) return String(j.detail);
        if (j && j.error) return String(j.error);
      } catch (_) { /* 非 JSON，原样返回 */ }
      return raw || r.statusText || ('HTTP ' + r.status);
    }
    function showToast(msg) {
      toast.value = String(msg || '操作失败');
      if (toastTimer) clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { toast.value = ''; }, 6000);
    }
    // 写操作统一兜底：失败弹提示，不再静默
    async function guard(label, fn) {
      try { return await fn(); }
      catch (e) {
        showToast(label + '失败：' + String((e && e.message) || e));
        return null;
      }
    }
    function byStatus(st) {
      return schedules.value.filter(s => {
        const x = s.status || 'pending';
        if (st === 'pending') return x === 'pending' || x === 'reminded';
        return x === st;
      });
    }
    function closeModal() { modal.open = false; modal.error = ''; }

    async function loadMe() { me.value = await api('/api/me'); }
    async function loadMetrics() { metrics.value = await api('/metrics'); }
    async function loadSchedules() {
      const d = await api('/api/schedules');
      schedules.value = d.items || [];
    }
    async function loadKnowledge() {
      const d = await api('/api/knowledge?q=' + encodeURIComponent(memQ.value || '') + '&limit=50');
      knowledge.value = d.items || [];
    }
    async function loadVault() {
      const d = await api('/api/vault?q=' + encodeURIComponent(vaultQ.value || ''));
      vault.value = d;
      await nextTick();
      if (!graphEl.value || !window.echarts || !d.enabled) return;
      if (!chart) chart = echarts.init(graphEl.value);
      const g = d.graph || { nodes: [], edges: [] };
      chart.setOption({
        backgroundColor: 'transparent',
        series: [{
          type: 'graph', layout: 'force', roam: true,
          data: (g.nodes || []).map(n => ({ ...n, label: { show: true, color: '#c9d4e0', fontSize: 9 } })),
          links: g.edges || [],
          force: { repulsion: 140, edgeLength: 70 },
          lineStyle: { color: '#3d5468' }, itemStyle: { color: '#14b8a6' },
        }],
      });
      resizeGraph();
    }
    // 图谱在 v-show 隐藏的页签里 init 会拿到 0 宽 → 显式 resize
    function resizeGraph() {
      if (!chart) return;
      try { chart.resize(); } catch (_) { /* 图表未就绪，忽略 */ }
    }
    function onWindowResize() { resizeGraph(); }

    async function setStatus(s, status) {
      await guard('修改待办状态', async () => {
        await api('/api/schedules/' + s.id + '/status', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status }),
        });
        await loadSchedules();
      });
    }
    async function delSched(s) {
      if (!confirm('删除待办「' + s.title + '」？')) return;
      await guard('删除待办', async () => {
        await api('/api/schedules/' + s.id, { method: 'DELETE' });
        await loadSchedules();
      });
    }
    async function delMem(k) {
      if (!confirm('删除记忆？')) return;
      await guard('删除记忆', async () => {
        await api('/api/knowledge/' + k.id, { method: 'DELETE' });
        await loadKnowledge();
        await loadMetrics();
      });
    }
    async function delVault(f) {
      if (!confirm('删除笔记 ' + f.path + '？')) return;
      await guard('删除笔记', async () => {
        await api('/api/vault/file?path=' + encodeURIComponent(f.path), { method: 'DELETE' });
        await loadVault();
        await loadMe();
      });
    }

    async function previewMem(k) {
      const d = await api('/api/knowledge/' + k.id);
      modal.open = true; modal.mode = 'preview';
      modal.title = d.title || k.id;
      modal.content = d.text_full || d.text || '';
      modal.download = '/api/knowledge/' + k.id + '/download';
    }
    async function previewSched(s) {
      const d = await api('/api/schedules/' + s.id);
      modal.open = true; modal.mode = 'preview';
      modal.title = d.title;
      modal.content = JSON.stringify(d, null, 2);
      modal.download = '/api/schedules/' + s.id + '/download';
    }
    async function previewVault(f) {
      const d = await api('/api/vault/file?path=' + encodeURIComponent(f.path));
      modal.open = true; modal.mode = 'preview';
      modal.title = d.title || f.path;
      modal.content = d.content || '';
      modal.download = '/api/vault/file/download?path=' + encodeURIComponent(f.path);
    }

    function openCreate(kind) {
      modal.open = true; modal.mode = 'create'; modal.kind = kind; modal.id = null; modal.error = '';
      form.title = ''; form.text = ''; form.due_at = ''; form.category = 'todo'; form.kind = 'note'; form.path = '';
      if (kind === 'sched') {
        modal.title = '新建待办'; modal.fields = ['title', 'due_at', 'category'];
        const d = new Date(Date.now() + 86400000);
        form.due_at = d.toISOString().slice(0, 19) + '+08:00';
      } else if (kind === 'mem') {
        modal.title = '新建记忆'; modal.fields = ['title', 'kind', 'text'];
      } else {
        modal.title = '新建 Vault 笔记'; modal.fields = ['title', 'path', 'text'];
        form.text = '---\ntitle: \ntags: [qq-agent]\n---\n\n';
      }
    }
    async function editMem(k) {
      const d = await api('/api/knowledge/' + k.id);
      modal.open = true; modal.mode = 'edit'; modal.kind = 'mem'; modal.id = k.id;
      modal.title = '编辑记忆'; modal.fields = ['title', 'kind', 'text']; modal.error = '';
      form.title = d.title || ''; form.kind = d.kind || 'note'; form.text = d.text_full || d.text || '';
    }
    function editSched(s) {
      modal.open = true; modal.mode = 'edit'; modal.kind = 'sched'; modal.id = s.id;
      modal.title = '编辑待办'; modal.fields = ['title', 'due_at', 'category']; modal.error = '';
      form.title = s.title; form.due_at = s.due_at || ''; form.category = s.category || 'todo';
    }
    async function editVault(f) {
      const d = await api('/api/vault/file?path=' + encodeURIComponent(f.path));
      modal.open = true; modal.mode = 'edit'; modal.kind = 'vault'; modal.id = f.path;
      modal.title = '编辑笔记'; modal.fields = ['path', 'text']; modal.error = '';
      form.path = f.path; form.text = d.content || '';
    }

    async function saveModal() {
      modal.saving = true; modal.error = '';
      try {
        if (modal.kind === 'sched') {
          const body = { title: form.title, due_at: form.due_at, category: form.category };
          if (modal.mode === 'create') await api('/api/schedules', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          else await api('/api/schedules/' + modal.id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          await loadSchedules();
        } else if (modal.kind === 'mem') {
          const body = { title: form.title, kind: form.kind, text: form.text };
          if (modal.mode === 'create') await api('/api/knowledge', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          else await api('/api/knowledge/' + modal.id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          await loadKnowledge(); await loadMetrics();
        } else {
          if (modal.mode === 'create') {
            await api('/api/vault/file', {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ title: form.title, path: form.path, content: form.text }),
            });
          } else {
            await api('/api/vault/file', {
              method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ path: form.path || modal.id, content: form.text }),
            });
          }
          await loadVault(); await loadMe();
        }
        closeModal();
      } catch (e) {
        modal.error = String(e.message || e);
      } finally {
        modal.saving = false;
      }
    }

    // ============ 运行页签（Run Inspector）============
    const STATUS_TEXT = {
      succeeded: '成功', unknown: '未知', failed: '失败',
      max_rounds: '轮次用尽', incomplete: '未完成', running: '运行中',
    };
    const OUTCOME_TEXT = { succeeded: '成功', failed: '失败', unknown: '未知' };

    function statusText(s) { return STATUS_TEXT[s] || s || '未知'; }
    function statusCls(s) {
      if (s === 'succeeded') return 'tag-teal';
      if (s === 'running') return 'tag-sky';
      if (s === 'failed') return 'tag-rose';
      if (s === 'max_rounds' || s === 'incomplete') return 'tag-amber';
      return 'tag-slate';
    }
    function outcomeText(o) { return OUTCOME_TEXT[o] || o || '未知'; }
    function outcomeCls(o) {
      if (o === 'succeeded') return 'tag-teal';
      if (o === 'failed') return 'tag-rose';
      return 'tag-amber';
    }
    function fmtTime(iso) {
      if (!iso) return '—';
      const d = new Date(iso);
      if (isNaN(d.getTime())) return String(iso);
      const p = n => String(n).padStart(2, '0');
      return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
        + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
    }
    function fmtNum(n) {
      if (n === null || n === undefined || n === '') return '—';
      const v = Number(n);
      return isFinite(v) ? v.toLocaleString('zh-CN') : String(n);
    }
    function fmtDur(ms) {
      if (ms === null || ms === undefined || ms === '') return '—';
      const v = Number(ms);
      if (!isFinite(v)) return '—';
      return v >= 1000 ? (v / 1000).toFixed(2) + 's' : v + 'ms';
    }
    function argsText(a) {
      try { return JSON.stringify(a === undefined ? {} : a, null, 2); }
      catch (_) { return String(a); }
    }
    function itemKind(type) {
      if (type === 'model.step') return 'model';
      if (type === 'decision') return 'decision';
      if (type === 'plan.snapshot') return 'plan';
      if (type === 'run.start') return 'start';
      if (type === 'run.error') return 'error';
      if (type === 'run.finish') return 'finish';
      return 'other';
    }

    async function loadTraces() {
      runsLoading.value = true; runsErr.value = '';
      try {
        const r = await fetch('/api/traces?limit=50', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        runs.value = Array.isArray(d && d.traces) ? d.traces : [];
      } catch (e) {
        runsErr.value = String((e && e.message) || e);
        runs.value = [];
      } finally {
        runsLoading.value = false;
      }
    }
    async function loadTrace(id) {
      if (!id) return;
      traceLoading.value = true; traceErr.value = '';
      try {
        const r = await fetch('/api/traces/' + encodeURIComponent(id), { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        traceDetail.value = {
          summary: (d && d.summary) || {},
          records: (d && Array.isArray(d.records)) ? d.records.slice() : [],
        };
      } catch (e) {
        traceErr.value = String((e && e.message) || e);
      } finally {
        traceLoading.value = false;
      }
    }
    function openTrace(t) {
      if (!t || !t.trace_id) return;
      stopStream();
      curTrace.value = t;
      traceDetail.value = null;
      traceErr.value = '';
      Object.keys(expanded).forEach(k => { delete expanded[k]; });
      loadTrace(t.trace_id);
    }
    function closeTrace() {
      stopStream();
      curTrace.value = null;
      traceDetail.value = null;
      traceErr.value = '';
    }
    function refreshTrace() {
      if (curTrace.value) loadTrace(curTrace.value.trace_id);
    }
    function toggleGroup(key) { expanded[key] = !expanded[key]; }

    const traceSummary = computed(() => {
      const d = traceDetail.value;
      const s = d && d.summary;
      if (s && Object.keys(s).length) return s;
      return curTrace.value || {};
    });

    // 按 round 分组；tool.start / tool.end 按 call_id 合并成同一张卡
    const traceGroups = computed(() => {
      const d = traceDetail.value;
      const recs = (d && Array.isArray(d.records)) ? d.records.slice() : [];
      recs.sort((a, b) => (Number(a && a.seq) || 0) - (Number(b && b.seq) || 0));
      const groups = [], index = new Map(), toolCards = new Map();
      for (const rec of recs) {
        if (!rec || typeof rec !== 'object') continue;
        const type = rec.type || '';
        let gkey, glabel;
        if (type === 'run.finish') { gkey = 'finish'; glabel = '运行结束'; }
        else if (rec.round === null || rec.round === undefined) { gkey = 'meta'; glabel = '运行信息'; }
        else { gkey = 'round:' + rec.round; glabel = '第 ' + rec.round + ' 轮'; }
        let g = index.get(gkey);
        if (!g) { g = { key: gkey, label: glabel, items: [] }; index.set(gkey, g); groups.push(g); }
        if (type === 'tool.start' || type === 'tool.end') {
          const cid = rec.call_id || ('seq' + rec.seq);
          const tk = gkey + '#' + cid;
          let card = toolCards.get(tk);
          if (!card) {
            card = {
              kind: 'tool', key: tk, seq: Number(rec.seq) || 0,
              tool: rec.tool || '工具', call_id: cid, start: null, end: null,
            };
            toolCards.set(tk, card);
            g.items.push(card);
          }
          if (type === 'tool.start') card.start = rec; else card.end = rec;
        } else {
          g.items.push({
            kind: itemKind(type),
            key: gkey + '#' + (rec.seq === null || rec.seq === undefined ? 'x' : rec.seq) + '-' + type,
            seq: Number(rec.seq) || 0,
            rec,
          });
        }
      }
      groups.forEach(g => g.items.sort((a, b) => (a.seq || 0) - (b.seq || 0)));
      return groups;
    });

    // —— SSE：新 record 直接 push 进时间线 ——
    function stopStream() {
      if (es) {
        try { es.close(); } catch (_) { /* 已关闭 */ }
        es = null;
      }
      live.value = false;
    }
    function applyFinish(rec) {
      const d = traceDetail.value;
      if (!d) return;
      const s = d.summary || (d.summary = {});
      if (rec.status !== undefined) s.status = rec.status;
      if (rec.termination !== undefined) s.termination = rec.termination;
      if (rec.rounds !== undefined) s.rounds = rec.rounds;
      if (rec.error !== undefined) s.error = rec.error;
      if (rec.reply_preview !== undefined) s.reply_preview = rec.reply_preview;
      if (rec.model_calls !== undefined) s.model_calls = rec.model_calls;
      if (rec.tool_calls !== undefined) s.tool_calls = rec.tool_calls;
      if (rec.max_context_chars !== undefined) s.max_context_chars = rec.max_context_chars;
      if (rec.duration_ms !== undefined) s.duration_ms = rec.duration_ms;
      if (rec.total_usage) s.usage = rec.total_usage;
    }
    function startStream() {
      const t = curTrace.value;
      if (!t || !t.trace_id) return;
      if (typeof window.EventSource !== 'function') {
        showToast('当前浏览器不支持实时推送');
        live.value = false;
        return;
      }
      stopStream();
      if (!traceDetail.value) traceDetail.value = { summary: t, records: [] };
      if (!Array.isArray(traceDetail.value.records)) traceDetail.value.records = [];
      try {
        es = new EventSource('/api/traces/' + encodeURIComponent(t.trace_id) + '/stream');
      } catch (e) {
        showToast('实时连接失败：' + String((e && e.message) || e));
        es = null; live.value = false;
        return;
      }
      live.value = true;
      es.onmessage = (ev) => {
        let rec = null;
        try { rec = JSON.parse(ev.data); } catch (_) { return; }
        if (!rec) return;
        const d = traceDetail.value;
        if (!d) traceDetail.value = { summary: {}, records: [] };
        if (!Array.isArray(traceDetail.value.records)) traceDetail.value.records = [];
        // 若服务端从头回放，按 seq 去重，避免时间线重复
        const seen = (rec.seq !== undefined && rec.seq !== null)
          && traceDetail.value.records.some(r => r && r.seq === rec.seq && r.type === rec.type);
        if (!seen) traceDetail.value.records.push(rec);
        if (rec.type === 'run.finish') { applyFinish(rec); stopStream(); }
      };
      es.addEventListener('done', () => { stopStream(); });
      es.onerror = () => { stopStream(); };
    }
    function toggleLive() {
      if (live.value) stopStream();
      else startStream();
    }

    // ============ 对话页签（左聊天 / 右实时轨迹）============
    const CHAT_SESSION_KEY = 'dsh-chat-session';
    const CHAT_TIMEOUT_MS = 60000;

    function readChatSession() {
      try {
        let s = localStorage.getItem(CHAT_SESSION_KEY);
        if (!s) {
          s = (window.crypto && typeof window.crypto.randomUUID === 'function')
            ? window.crypto.randomUUID()
            : 'sess-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
          localStorage.setItem(CHAT_SESSION_KEY, s);
        }
        return s;
      } catch (_) {
        // 隐私模式/禁用存储：退化为内存里的临时会话
        return 'sess-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
      }
    }

    const chatSession = ref(readChatSession());
    const chatMessages = ref([]);
    const chatInput = ref('');
    const chatSending = ref(false), chatPolling = ref(false);
    const chatErr = ref(''), chatHistErr = ref(''), chatHistLoading = ref(false);
    const chatRecords = ref([]), chatRunId = ref('');
    const chatExpanded = reactive({});
    const chatPane = ref('chat');
    const chatScrollEl = ref(null);
    let chatEs = null, chatTimer = null;

    const CHAT_CHIP = {
      'run.start': { label: '开始', cls: 'tag-teal' },
      'model.step': { label: '模型', cls: 'tag-sky' },
      'decision': { label: '决策', cls: 'tag-violet' },
      'tool.start': { label: '工具', cls: 'tag-amber' },
      'tool.end': { label: '工具结束', cls: 'tag-amber' },
      'plan.snapshot': { label: '计划', cls: 'tag-teal' },
      'compact': { label: '压缩', cls: 'tag-teal' },
      'run.error': { label: '错误', cls: 'tag-rose' },
      'run.finish': { label: '结束', cls: 'tag-slate' },
    };
    function chatChip(rec) {
      const t = rec && rec.type;
      if (t === 'run.finish') return { label: '结束', cls: statusCls(rec.status) };
      return CHAT_CHIP[t] || { label: t || '记录', cls: 'tag-slate' };
    }
    function chatRowKey(rec) {
      if (!rec) return 'x';
      const seq = (rec.seq === undefined || rec.seq === null) ? 'x' : rec.seq;
      return (rec.type || 'rec') + '#' + seq + (rec.call_id ? '@' + rec.call_id : '');
    }
    function toggleChatRow(rec) {
      const k = chatRowKey(rec);
      chatExpanded[k] = !chatExpanded[k];
    }
    // tool.start 的参数：tool.end 行也把配对 start 的 args 展示出来
    function chatToolArgs(rec) {
      if (!rec) return null;
      if (rec.type === 'tool.start') return (rec.args === undefined) ? null : rec.args;
      if (!rec.call_id) return null;
      const s = chatRecords.value.find(x => x && x.type === 'tool.start' && x.call_id === rec.call_id);
      if (!s || s.args === undefined) return null;
      return s.args;
    }
    function chatStageText(stage) {
      if (stage === 'structured') return '结构化';
      if (stage === 'legacy') return '旧版';
      return stage || '未知';
    }
    // 压缩降幅百分比：(1 - after/before)*100，before 缺失/非正数时不显示
    function chatDropPct(rec) {
      if (!rec) return null;
      const before = Number(rec.tokens_before);
      const after = Number(rec.tokens_after);
      if (!isFinite(before) || !isFinite(after) || before <= 0) return null;
      const pct = (1 - after / before) * 100;
      if (!isFinite(pct)) return null;
      return Math.round(pct);
    }

    const chatMetrics = computed(() => {
      let rounds = 0, tokens = 0, ctx = 0, finishTokens = -1;
      for (const rec of chatRecords.value) {
        if (!rec) continue;
        if (rec.type === 'model.step') {
          const r = Number(rec.round);
          if (isFinite(r)) rounds = Math.max(rounds, r);
          const t = Number(rec.usage && rec.usage.total_tokens);
          if (isFinite(t)) tokens += t;
          const c = Number(rec.context_chars);
          if (isFinite(c)) ctx = Math.max(ctx, c);
        } else if (rec.type === 'run.finish') {
          const r = Number(rec.rounds);
          if (isFinite(r)) rounds = Math.max(rounds, r);
          const t = Number(rec.total_usage && rec.total_usage.total_tokens);
          if (isFinite(t)) finishTokens = t;
          const c = Number(rec.max_context_chars);
          if (isFinite(c)) ctx = Math.max(ctx, c);
        }
      }
      return { rounds, tokens: finishTokens >= 0 ? finishTokens : tokens, ctx };
    });
    const chatRunStatus = computed(() => {
      if (chatSending.value) return 'running';
      for (let i = chatRecords.value.length - 1; i >= 0; i -= 1) {
        const rec = chatRecords.value[i];
        if (rec && rec.type === 'run.finish') return rec.status || 'unknown';
      }
      return '';
    });
    const chatHasTrace = computed(() => chatRecords.value.some(r => r && r.trace_id));

    function scrollChatEnd() {
      nextTick(() => {
        const el = chatScrollEl.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    }

    // SSE 的所有退出路径都走这里：成功 / 错误 / 超时 / 切页签 / 卸载 / 清空会话
    function closeChatStream() {
      if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
      if (chatEs) {
        try { chatEs.close(); } catch (_) { /* 已关闭 */ }
        chatEs = null;
      }
    }
    function chatFail(msg) {
      closeChatStream();
      chatPolling.value = false;
      chatSending.value = false;
      chatErr.value = String(msg || '出错了');
      showToast(String(msg || '出错了'));
    }
    // 终止：用 run.finish 的完整 reply 收尾（status 非 succeeded 时气泡标红）
    function finishChat(rec) {
      if (!chatSending.value) return;
      closeChatStream();
      chatPolling.value = false;
      const rawStatus = (rec && rec.status) ? String(rec.status) : '';
      const ok = !rawStatus || rawStatus === 'succeeded';
      const errorText = (rec && rec.error) ? String(rec.error) : '';
      let content = (rec && rec.reply !== undefined && rec.reply !== null) ? String(rec.reply) : '';
      if (!content && rec && rec.reply_preview) content = String(rec.reply_preview);
      if (!ok) {
        const tail = errorText || ('状态：' + statusText(rawStatus));
        content = content ? (content + '\n\n【未完成】' + tail) : ('【未完成】' + tail);
      }
      if (!content) content = '（本轮没有文本回复）';
      chatMessages.value.push({
        role: 'assistant', content, error: !ok, status: rawStatus,
      });
      chatErr.value = ok ? '' : ('本轮未完成' + (errorText ? '：' + errorText : (rawStatus ? '（' + statusText(rawStatus) + '）' : '')));
      chatSending.value = false;
      scrollChatEnd();
    }
    // 兜底：GET /api/chat/{run_id} 轮询一次
    async function pollChat(runId, timedOut) {
      if (!runId) {
        chatFail((timedOut ? '超时：' : '') + '没有 run_id，无法查询结果。');
        return;
      }
      closeChatStream();
      chatPolling.value = true;
      try {
        const r = await fetch('/api/chat/' + encodeURIComponent(runId), { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        const st = (d && d.status) ? String(d.status) : '';
        if (st && st !== 'running') {
          finishChat({ type: 'run.finish', status: st, reply: d.reply, error: d.error, policy: d.policy });
          return;
        }
        chatPolling.value = false;
        chatFail(timedOut
          ? '超时：60 秒没等到 run.finish，兜底查询显示任务还在运行。'
          : '实时连接已断开，兜底查询显示任务还在运行。');
      } catch (e) {
        chatPolling.value = false;
        chatFail((timedOut ? '超时：' : '') + '查询结果失败：' + String((e && e.message) || e));
      }
    }
    function openChatStream(runId) {
      closeChatStream();
      if (!runId) { chatFail('没有拿到 run_id，无法接收实时轨迹。'); return; }
      if (typeof window.EventSource !== 'function') {
        pollChat(runId, true);
        return;
      }
      try {
        chatEs = new EventSource('/api/traces/' + encodeURIComponent(runId) + '/stream');
      } catch (e) {
        chatEs = null;
        pollChat(runId, false);
        return;
      }
      chatTimer = setTimeout(() => {
        chatTimer = null;
        if (!chatSending.value) return;
        closeChatStream();
        pollChat(runId, true);
      }, CHAT_TIMEOUT_MS);
      chatEs.onmessage = (ev) => {
        let rec = null;
        try { rec = JSON.parse(ev.data); } catch (_) { return; }
        if (!rec || typeof rec !== 'object') return;
        // 服务端可能从头回放：按 seq + type 去重
        const seen = (rec.seq !== undefined && rec.seq !== null)
          && chatRecords.value.some(r => r && r.seq === rec.seq && r.type === rec.type);
        if (!seen) chatRecords.value.push(rec);
        if (rec.type === 'run.finish') { finishChat(rec); return; }
        if (rec.type === 'run.error') chatErr.value = '运行错误：' + (rec.error || '未知');
      };
      chatEs.addEventListener('done', () => {
        // 流正常结束但还没收到 run.finish：轮询一次确认
        closeChatStream();
        if (chatSending.value) pollChat(runId, false);
      });
      chatEs.onerror = () => {
        closeChatStream();
        if (chatSending.value) pollChat(runId, false);
      };
    }

    async function loadChatHistory() {
      if (!chatSession.value) chatSession.value = readChatSession();
      if (chatSending.value) return;
      chatHistLoading.value = true; chatHistErr.value = '';
      try {
        const r = await fetch('/api/chat/history?session_id=' + encodeURIComponent(chatSession.value), { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        const list = Array.isArray(d && d.messages) ? d.messages : [];
        chatMessages.value = list
          .filter(m => m && typeof m === 'object')
          .map(m => ({
            role: m.role === 'user' ? 'user' : 'assistant',
            content: String(m.content === null || m.content === undefined ? '' : m.content),
            error: false,
            status: '',
          }));
        scrollChatEnd();
      } catch (e) {
        chatHistErr.value = String((e && e.message) || e);
      } finally {
        chatHistLoading.value = false;
      }
    }

    async function sendChat() {
      const text = String(chatInput.value || '').trim();
      if (!text || chatSending.value) return;
      chatErr.value = '';
      chatHistErr.value = '';
      chatSending.value = true;
      chatPolling.value = false;
      chatRecords.value = [];
      chatRunId.value = '';
      Object.keys(chatExpanded).forEach(k => { delete chatExpanded[k]; });
      const optimistic = { role: 'user', content: text, error: false, status: '' };
      chatMessages.value.push(optimistic);
      chatInput.value = '';
      scrollChatEnd();
      try {
        const r = await fetch('/api/chat', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: chatSession.value, text }),
        });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        const runId = (d && d.run_id) ? String(d.run_id) : '';
        if (!runId) throw new Error('服务端没有返回 run_id');
        chatRunId.value = runId;
        openChatStream(runId);
      } catch (e) {
        // 400/409：把 detail 显示出来，并恢复发送按钮（气泡回滚、文字放回输入框）
        const msg = String((e && e.message) || e);
        const i = chatMessages.value.indexOf(optimistic);
        if (i >= 0) chatMessages.value.splice(i, 1);
        chatInput.value = text;
        chatSending.value = false;
        chatErr.value = msg;
        showToast('发送失败：' + msg);
        scrollChatEnd();
      }
    }

    async function resetChat() {
      if (!confirm('清空当前会话的消息？')) return;
      closeChatStream();
      chatSending.value = false;
      chatPolling.value = false;
      chatRecords.value = [];
      chatRunId.value = '';
      chatErr.value = '';
      chatHistErr.value = '';
      chatInput.value = '';
      chatMessages.value = [];
      Object.keys(chatExpanded).forEach(k => { delete chatExpanded[k]; });
      try {
        const r = await fetch('/api/chat/reset', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ session_id: chatSession.value }),
        });
        if (!r.ok) throw new Error(await errText(r));
        showToast('会话已清空');
      } catch (e) {
        showToast('清空会话失败：' + String((e && e.message) || e));
      }
    }

    function toggleChatPane() {
      chatPane.value = chatPane.value === 'chat' ? 'trace' : 'chat';
    }
    function onChatKeydown(e) {
      if (!e || e.key !== 'Enter') return;
      if (e.shiftKey || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      sendChat();
    }
    // 跳到运行页签看完整轨迹：优先按 run_id 匹配，找不到就用记录里的 trace_id
    async function openFullTrace() {
      const runId = chatRunId.value;
      const recTrace = (chatRecords.value.find(r => r && r.trace_id) || {}).trace_id || '';
      if (!runId && !recTrace) { showToast('还没有可查看的轨迹'); return; }
      tab.value = 'runs';
      closeChatStream();
      runsLoading.value = true;
      try {
        const r = await fetch('/api/traces?limit=50', { credentials: 'same-origin' });
        if (r.ok) {
          const d = await r.json();
          runs.value = Array.isArray(d && d.traces) ? d.traces : [];
        }
      } catch (_) { /* 列表拿不到时仍尝试用记录里的 trace_id */ }
      finally { runsLoading.value = false; }
      const hit = (runs.value || []).find(t => t
        && ((runId && t.run_id === runId) || (recTrace && t.trace_id === recTrace)));
      if (hit) openTrace(hit);
      else if (recTrace) openTrace({ trace_id: recTrace });
      else showToast('运行列表里没找到这条轨迹（run ' + runId + '）');
    }

    // ============ WhaleAgent Control Center：Inspector 数据层 ============
    // Run 下拉数据全部来自后端 /api/runs；页面上的状态值一律原样展示，不在前端推导。
    const selRunId = ref('');
    const runOptions = ref([]);
    const runOptionsLoading = ref(false), runOptionsErr = ref('');
    const INSPECTOR_TABS = ['state', 'evidence', 'plan', 'ledger'];
    function isInspectorTabId(id) { return INSPECTOR_TABS.indexOf(id) >= 0; }
    const isInspectorTab = computed(() => isInspectorTabId(tab.value));
    const selRun = computed(() => {
      const id = selRunId.value;
      if (!id) return null;
      return runOptions.value.find(r => r && r.run_id === id) || null;
    });
    // 缺数据判定：null / undefined / 空串 / 空数组都算未记录（0 与 false 是有效值）
    function missing(v) {
      if (v === null || v === undefined) return true;
      if (typeof v === 'string') return v.trim() === '';
      if (Array.isArray(v)) return v.length === 0;
      return false;
    }
    function valText(v) {
      if (v === null || v === undefined) return '';
      if (typeof v === 'string') return v;
      try { return JSON.stringify(v); } catch (_) { return String(v); }
    }
    // 摘要用短哈希（默认前 12 位）
    function shortHash(h, n) {
      if (h === null || h === undefined || h === '') return '';
      const s = String(h);
      const len = (n === undefined || n === null) ? 12 : n;
      return s.length > len ? s.slice(0, len) : s;
    }
    async function loadRunOptions() {
      runOptionsLoading.value = true; runOptionsErr.value = '';
      try {
        const r = await fetch('/api/runs?limit=50', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        const list = Array.isArray(d && d.runs) ? d.runs : [];
        runOptions.value = list.filter(x => x && x.run_id).map(x => ({
          run_id: String(x.run_id),
          status: x.status || '',
          user_id: x.user_id || '',
          text: x.text || '',
          harness_rev: x.harness_rev || '',
          updated_at: x.updated_at || '',
        }));
        if (selRunId.value && !runOptions.value.some(x => x.run_id === selRunId.value)) {
          selRunId.value = '';
        }
      } catch (e) {
        runOptionsErr.value = String((e && e.message) || e);
        runOptions.value = [];
      } finally {
        runOptionsLoading.value = false;
      }
    }

    // —— 状态（State Inspector）——
    const stateData = ref(null), stateDataErr = ref(''), stateDataLoading = ref(false);
    const stateHistory = ref([]), stateHistoryErr = ref(''), stateHistoryLoading = ref(false);
    const stateHistoryNote = ref('');
    const stateSelVersion = ref(null);
    const stateDiff = ref(null), stateDiffErr = ref(''), stateDiffLoading = ref(false);
    const diffFrom = ref(''), diffTo = ref('');

    async function loadState() {
      const rid = selRunId.value;
      stateDataErr.value = ''; stateData.value = null;
      if (!rid) return;
      stateDataLoading.value = true;
      try {
        const r = await fetch('/api/runs/' + encodeURIComponent(rid) + '/state', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        stateData.value = await r.json();
      } catch (e) {
        stateDataErr.value = String((e && e.message) || e);
        stateData.value = null;
      } finally {
        stateDataLoading.value = false;
      }
    }
    async function loadStateHistory() {
      const rid = selRunId.value;
      stateHistoryErr.value = ''; stateHistory.value = []; stateHistoryNote.value = '';
      if (!rid) return;
      stateHistoryLoading.value = true;
      try {
        const r = await fetch('/api/runs/' + encodeURIComponent(rid) + '/state/history', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        const d = await r.json();
        const hist = Array.isArray(d && d.history) ? d.history.slice() : [];
        hist.sort((a, b) => (Number(a && a.version) || 0) - (Number(b && b.version) || 0));
        stateHistory.value = hist;
        if (d && d.recorded === false) {
          stateHistoryNote.value = d.note || '后端未记录该 Run 的版本历史。';
        }
        const vs = hist.map(h => h && h.version).filter(v => !missing(v));
        if (vs.length) {
          diffFrom.value = String(vs[0]);
          diffTo.value = String(vs[vs.length - 1]);
        } else {
          diffFrom.value = ''; diffTo.value = '';
        }
        if (stateSelVersion.value !== null && !vs.some(v => String(v) === String(stateSelVersion.value))) {
          stateSelVersion.value = null;
        }
      } catch (e) {
        stateHistoryErr.value = String((e && e.message) || e);
        stateHistory.value = [];
      } finally {
        stateHistoryLoading.value = false;
      }
    }
    async function refreshStateAll() {
      await Promise.all([loadState(), loadStateHistory()]);
    }
    function pickStateVersion(v) {
      stateSelVersion.value = (v === null || v === undefined) ? null : v;
    }
    const stateView = computed(() => {
      if (stateSelVersion.value === null) return stateData.value || {};
      const hit = stateHistory.value.find(h => h && String(h.version) === String(stateSelVersion.value));
      return hit || stateData.value || {};
    });
    // Diff 版本下拉：历史版本 + 当前快照版本
    const versionOptions = computed(() => {
      const out = [];
      const push = (v) => {
        if (missing(v)) return;
        const s = String(v);
        if (out.indexOf(s) < 0) out.push(s);
      };
      stateHistory.value.forEach(h => push(h && h.version));
      if (stateData.value) push(stateData.value.version);
      return out;
    });
    async function loadStateDiff() {
      const rid = selRunId.value;
      stateDiffErr.value = ''; stateDiff.value = null;
      if (!rid) { stateDiffErr.value = '请先选择一个 Run'; return; }
      if (diffFrom.value === '' || diffTo.value === '') {
        stateDiffErr.value = '请选择两个版本再对比';
        return;
      }
      stateDiffLoading.value = true;
      try {
        const url = '/api/runs/' + encodeURIComponent(rid) + '/state/diff'
          + '?from=' + encodeURIComponent(diffFrom.value) + '&to=' + encodeURIComponent(diffTo.value);
        const r = await fetch(url, { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        stateDiff.value = await r.json();
      } catch (e) {
        stateDiffErr.value = String((e && e.message) || e);
        stateDiff.value = null;
      } finally {
        stateDiffLoading.value = false;
      }
    }
    function diffOpCls(op) {
      const o = String(op || '').toUpperCase();
      if (o === 'ADD') return 'diff-add';
      if (o === 'REMOVE' || o === 'DELETE') return 'diff-remove';
      if (o === 'CHANGE' || o === 'UPDATE') return 'diff-change';
      return 'text-slate-300';
    }
    function diffRowCls(op) {
      const o = String(op || '').toUpperCase();
      if (o === 'ADD') return 'diff-row-add';
      if (o === 'REMOVE' || o === 'DELETE') return 'diff-row-remove';
      if (o === 'CHANGE' || o === 'UPDATE') return 'diff-row-change';
      return '';
    }
    function diffSign(op) {
      const o = String(op || '').toUpperCase();
      if (o === 'ADD') return '+';
      if (o === 'REMOVE' || o === 'DELETE') return '−';
      if (o === 'CHANGE' || o === 'UPDATE') return '~';
      return '·';
    }

    // —— 证据（Evidence Inspector）——
    const evidenceData = ref(null), evidenceErr = ref(''), evidenceLoading = ref(false);
    const evidenceItems = computed(() => {
      const d = evidenceData.value;
      return (d && Array.isArray(d.items)) ? d.items : [];
    });
    const evidenceTimeline = computed(() => {
      const d = evidenceData.value;
      return (d && Array.isArray(d.timeline)) ? d.timeline : [];
    });
    async function loadEvidence() {
      const rid = selRunId.value;
      evidenceErr.value = ''; evidenceData.value = null;
      if (!rid) return;
      evidenceLoading.value = true;
      try {
        const r = await fetch('/api/runs/' + encodeURIComponent(rid) + '/evidence', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        evidenceData.value = await r.json();
      } catch (e) {
        evidenceErr.value = String((e && e.message) || e);
        evidenceData.value = null;
      } finally {
        evidenceLoading.value = false;
      }
    }
    function evidenceTypeText(t) {
      if (t === 'evidence.read') return '读取';
      if (t === 'evidence.stale') return '过期';
      if (t === 'evidence.refreshed') return '刷新';
      return t || '记录';
    }
    function evidenceTypeCls(t) {
      if (t === 'evidence.stale') return 'tag-amber';
      if (t === 'evidence.refreshed') return 'tag-teal';
      return 'tag-slate';
    }
    function evidenceTypeDot(t) {
      if (t === 'evidence.stale') return 'tl-item tl-item-stale';
      if (t === 'evidence.refreshed') return 'tl-item tl-item-refreshed';
      return 'tl-item';
    }

    // —— 计划（Plan Inspector）——
    const planData = ref(null), planErr = ref(''), planLoading = ref(false);
    const planNodes = computed(() => {
      const d = planData.value;
      return (d && Array.isArray(d.nodes)) ? d.nodes : [];
    });
    const planTimeline = computed(() => {
      const d = planData.value;
      return (d && Array.isArray(d.timeline)) ? d.timeline : [];
    });
    async function loadPlans() {
      const rid = selRunId.value;
      planErr.value = ''; planData.value = null;
      if (!rid) return;
      planLoading.value = true;
      try {
        const r = await fetch('/api/runs/' + encodeURIComponent(rid) + '/plans', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        planData.value = await r.json();
      } catch (e) {
        planErr.value = String((e && e.message) || e);
        planData.value = null;
      } finally {
        planLoading.value = false;
      }
    }
    // node_status_recorded=false 时节点状态一律 NOT_RECORDED，绝不自己编 DONE/PENDING
    function nodeStatusRecorded(n) {
      const d = planData.value;
      if (!d || d.node_status_recorded === false) return false;
      if (n && n.status_recorded === false) return false;
      return true;
    }
    function planEventText(t) {
      if (t === 'plan.created') return '计划创建';
      if (t === 'plan.invalidated') return '计划失效';
      return t || '计划事件';
    }

    // —— 账本（Execution Ledger）——
    const intentsData = ref(null), intentsErr = ref(''), intentsLoading = ref(false);
    const intentList = computed(() => {
      const d = intentsData.value;
      return (d && Array.isArray(d.intents)) ? d.intents : [];
    });
    const intentStats = computed(() => {
      const s = { total: 0, succeeded: 0, failed: 0, unknown: 0 };
      for (const it of intentList.value) {
        if (!it) continue;
        s.total += 1;
        const st = String(it.status || '').toLowerCase();
        if (st === 'succeeded' || st === 'success') s.succeeded += 1;
        else if (st === 'failed') s.failed += 1;
        else if (st === 'unknown') s.unknown += 1;
      }
      return s;
    });
    async function loadIntents() {
      const rid = selRunId.value;
      intentsErr.value = ''; intentsData.value = null;
      if (!rid) return;
      intentsLoading.value = true;
      try {
        const r = await fetch('/api/runs/' + encodeURIComponent(rid) + '/intents', { credentials: 'same-origin' });
        if (!r.ok) throw new Error(await errText(r));
        intentsData.value = await r.json();
      } catch (e) {
        intentsErr.value = String((e && e.message) || e);
        intentsData.value = null;
      } finally {
        intentsLoading.value = false;
      }
    }
    function isUnknownStatus(s) { return String(s || '').toLowerCase() === 'unknown'; }
    function intentStatusText(s) {
      const v = String(s || '').toLowerCase();
      if (v === 'succeeded' || v === 'success') return '成功';
      if (v === 'failed') return '失败';
      if (v === 'running') return '运行中';
      if (v === 'started') return '已开始';
      return s || '未知';
    }
    function intentStatusCls(s) {
      const v = String(s || '').toLowerCase();
      if (v === 'succeeded' || v === 'success') return 'tag-teal';
      if (v === 'failed') return 'tag-rose';
      if (v === 'running') return 'tag-sky';
      return 'tag-slate';
    }

    // 选中 Run 变化：清空四个 Inspector 的旧数据，只加载当前页签
    function loadInspectorForTab() {
      if (!selRunId.value) return Promise.resolve();
      const t = tab.value;
      if (t === 'state') return refreshStateAll();
      if (t === 'evidence') return loadEvidence();
      if (t === 'plan') return loadPlans();
      if (t === 'ledger') return loadIntents();
      return Promise.resolve();
    }
    watch(selRunId, () => {
      stateData.value = null; stateHistory.value = []; stateHistoryNote.value = '';
      stateDiff.value = null; stateSelVersion.value = null;
      stateDataErr.value = ''; stateHistoryErr.value = ''; stateDiffErr.value = '';
      diffFrom.value = ''; diffTo.value = '';
      evidenceData.value = null; evidenceErr.value = '';
      planData.value = null; planErr.value = '';
      intentsData.value = null; intentsErr.value = '';
      loadInspectorForTab();
    });

    watch(tab, (v) => {
      if (v === 'runs') {
        loadTraces();
        if (curTrace.value) refreshTrace();
      } else {
        stopStream();
      }
      if (v === 'chat') {
        chatHistErr.value = '';
        if (!chatSending.value) loadChatHistory();
        nextTick(() => {
          const el = chatScrollEl.value;
          if (el) el.scrollTop = el.scrollHeight;
        });
      } else {
        // 切换页签：必须关闭对话 SSE；本轮仍在跑则解除发送态
        closeChatStream();
        if (chatSending.value) {
          chatSending.value = false;
          chatPolling.value = false;
          chatErr.value = '已离开对话页签，本轮实时轨迹已断开。';
        }
      }
      // 图谱页签从 display:none 变为可见后补一次 resize
      if (v === 'vault') nextTick(() => resizeGraph());
      // Inspector 页签：选中 Run 后按当前页签拉数据（未选中时不发请求）
      if (isInspectorTabId(v)) loadInspectorForTab();
    });

    async function reloadAll() {
      err.value = '';
      try {
        await loadMe();
        await Promise.all([loadMetrics(), loadSchedules(), loadKnowledge(), loadVault(), loadRunOptions()]);
      } catch (e) {
        err.value = String(e.message || e); me.value = null;
      }
    }
    onMounted(() => {
      window.addEventListener('resize', onWindowResize);
      reloadAll();
    });
    onBeforeUnmount(() => {
      window.removeEventListener('resize', onWindowResize);
      stopStream();
      closeChatStream();
    });
    return {
      me, err, metrics, schedules, knowledge, vault, memQ, vaultQ, tab, tabs, boardCols,
      graphEl, modal, form, byStatus, reloadAll, loadKnowledge, loadVault,
      setStatus, delSched, delMem, delVault, previewMem, previewSched, previewVault,
      openCreate, editMem, editSched, editVault, saveModal, closeModal,
      // 运行页签（Run Inspector）
      runs, runsLoading, runsErr, curTrace, traceDetail, traceLoading, traceErr,
      live, expanded, toast, traceSummary, traceGroups,
      loadTraces, loadTrace, openTrace, closeTrace, refreshTrace, toggleLive, toggleGroup,
      statusText, statusCls, outcomeText, outcomeCls, fmtTime, fmtNum, fmtDur, argsText,
      // 对话页签（聊天 + 实时轨迹）
      chatSession, chatMessages, chatInput, chatSending, chatPolling, chatErr,
      chatHistErr, chatHistLoading, chatRecords, chatRunId, chatExpanded, chatPane,
      chatScrollEl, chatMetrics, chatRunStatus, chatHasTrace, readChatSession,
      chatChip, chatRowKey, toggleChatRow, chatToolArgs, loadChatHistory, sendChat,
      resetChat, toggleChatPane, onChatKeydown, openFullTrace, closeChatStream,
      openChatStream, finishChat, pollChat, chatFail, scrollChatEnd,
      chatStageText, chatDropPct,
      // WhaleAgent Control Center：导航 + Inspector
      navGroups, inspectorNavItems, isInspectorTab, selRunId, selRun,
      runOptions, runOptionsLoading, runOptionsErr, loadRunOptions,
      missing, valText, shortHash,
      // 状态（State Inspector）
      stateData, stateDataErr, stateDataLoading, stateHistory, stateHistoryErr,
      stateHistoryLoading, stateHistoryNote, stateSelVersion, stateView, versionOptions,
      stateDiff, stateDiffErr, stateDiffLoading, diffFrom, diffTo,
      loadState, loadStateHistory, refreshStateAll, pickStateVersion, loadStateDiff,
      diffOpCls, diffRowCls, diffSign,
      // 证据（Evidence Inspector）
      evidenceData, evidenceErr, evidenceLoading, evidenceItems, evidenceTimeline,
      loadEvidence, evidenceTypeText, evidenceTypeCls, evidenceTypeDot,
      // 计划（Plan Inspector）
      planData, planErr, planLoading, planNodes, planTimeline,
      loadPlans, nodeStatusRecorded, planEventText,
      // 账本（Execution Ledger）
      intentsData, intentsErr, intentsLoading, intentList, intentStats,
      loadIntents, isUnknownStatus, intentStatusText, intentStatusCls,
    };
  },
}).mount('#app');
