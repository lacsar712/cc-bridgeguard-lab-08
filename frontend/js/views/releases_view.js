const BGReleasesView = {
  props: ["refreshKey"],
  data() {
    return { rows: [], drafts: [], error: '', note: '', filter: '' };
  },
  computed: {
    filtered() {
      if (!this.filter) return this.rows;
      const f = this.filter.toLowerCase();
      return this.rows.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
    filteredDrafts() {
      if (!this.filter) return this.drafts;
      const f = this.filter.toLowerCase();
      return this.drafts.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
  },
  methods: {
    fmtTs(ts) {
      if (!ts) return '—';
      return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });
    },
    async promote(d) {
      this.error = ''; this.note = '';
      try {
        const rel = await BridgeAPI.promote_release({ draft_id: d.id });
        this.note = `草案 ${d.draft_code} 已单事务联表升正 → 释放 ${rel.release_code}`;
        await this.reload();
      } catch (e) {
        this.error = `升正被拒：${e.message}`;
      }
    },
    async reload() {
      try {
        const [rows, drafts] = await Promise.all([
          BridgeAPI.list_releases(),
          BridgeAPI.list_release_drafts(),
        ]);
        this.rows = rows;
        this.drafts = drafts;
        this.error = '';
      } catch (e) { this.error = e.message; }
    },
  },
  async mounted() { await this.reload(); },
  watch: { refreshKey() { this.reload(); } },
  template: `
    <section class="panel bridge-panel">
      <header class="panel-head">
        <h2>原链释放</h2>
        <p class="hint">跨链桥铸赎守卫 · 原链释放视图 · 正式册与影子草案账分账</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫台说明 · 原链释放</summary>
        <p>甲路径：中继离线推进释放时整笔拒写，原链释放正式册零增，并留中继在线态×释节拍对照（审计当班册＋风险旗标）。</p>
        <p>乙路径：离线节拍只写入中继影子草案账；中继在线后单事务联表写入释册升正，升正不回写中继在线态（禁中继页闪绿）。</p>
        <p>取舍：释推只许甲事务或乙草案，禁止拼缝；并发争用占位键「中继释放互斥」，败方不得升正式。</p>
      </details>
      <p v-if="error" class="err">{{ error }}</p>
      <p v-if="note" class="msg ok">{{ note }}</p>

      <h3 class="sub-head">正式册（甲事务 / 乙升正落定）</h3>
      <table class="data-table" v-if="filtered.length">
        <thead>
          <tr><th>ID</th><th>释放号</th><th>意图</th><th>赎回册</th><th>中继</th><th>状态</th><th>释放时刻</th><th>经办</th></tr>
        </thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id">
            <td>{{ r.id }}</td>
            <td class="mono">{{ r.release_code }}</td>
            <td>{{ r.intent_id }}</td>
            <td>{{ r.redeem_book_id }}</td>
            <td>{{ r.relayer_id ?? '—' }}</td>
            <td><span class="badge gate-open">{{ r.status }}</span></td>
            <td class="mono">{{ fmtTs(r.released_at) }}</td>
            <td>{{ r.released_by }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">正式册零记录</p>

      <h3 class="sub-head">中继影子草案账（乙路径 · 不计正式口径）</h3>
      <table class="data-table" v-if="filteredDrafts.length">
        <thead>
          <tr><th>ID</th><th>草案号</th><th>意图</th><th>中继</th><th>中继在线态</th><th>状态</th><th>记账时刻</th><th>升正</th></tr>
        </thead>
        <tbody>
          <tr v-for="d in filteredDrafts" :key="d.id">
            <td>{{ d.id }}</td>
            <td class="mono">{{ d.draft_code }}</td>
            <td>{{ d.intent_code || d.intent_id }}</td>
            <td class="mono">{{ d.relayer_code }}</td>
            <td><span class="badge" :class="'relay-' + d.relay_status">{{ d.relay_status }}</span></td>
            <td><span class="badge" :class="d.status === 'draft' ? 'gate-shut' : 'gate-open'">{{ d.status }}</span></td>
            <td class="mono">{{ fmtTs(d.created_at) }}</td>
            <td>
              <button v-if="d.status === 'draft'" class="btn ghost" type="button" @click="promote(d)">升正</button>
              <span v-else class="hint">→ 释放#{{ d.promoted_release_id }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">影子草案账零记录</p>
    </section>
  `,
};
