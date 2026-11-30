const BGRelayersView = {
  props: ["refreshKey"],
  data() {
    return { rows: [], cadence: [], timeline: [], error: '', filter: '' };
  },
  computed: {
    filtered() {
      const merged = this.rows.map(r => {
        const c = this.cadence.find(x => x.relayer_id === r.id) || {};
        return {
          ...r,
          pending_drafts: c.pending_drafts ?? 0,
          released_count: c.released_count ?? 0,
          gate: c.gate || (r.status === 'online' ? '可推进' : '禁推进'),
        };
      });
      if (!this.filter) return merged;
      const f = this.filter.toLowerCase();
      return merged.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
  },
  methods: {
    fmtTs(ts) {
      if (!ts) return '—';
      return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });
    },
    async reload() {
      try {
        const [rows, cadence, tl] = await Promise.all([
          BridgeAPI.list_relayers(),
          BridgeAPI.release_cadence(),
          BridgeAPI.relay_online_timeline(),
        ]);
        this.rows = rows;
        this.cadence = cadence;
        this.timeline = (tl.timeline || []).slice(0, 8);
        this.error = '';
      } catch (e) { this.error = e.message; }
    },
  },
  async mounted() { await this.reload(); },
  watch: { refreshKey() { this.reload(); } },
  template: `
    <section class="panel bridge-panel">
      <header class="panel-head">
        <h2>中继节点</h2>
        <p class="hint">跨链桥铸赎守卫 · 中继节点视图 · 在线态与释节拍双栏分账</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫台说明 · 中继节点</summary>
        <p>中继在线态与释节拍双栏分列：在线态只认当班心跳，释节拍只数影子草案与正式释放，两栏分账互不代写。</p>
        <p>中继离线禁止推进原链释放：离线一格即判「禁推进」，离线节拍只落影子草案账，不得当成可推进假绿。</p>
        <p>取舍：释推只许甲事务（在线整笔放行）或乙草案（离线记账、在线单事务联表升正），禁止拼缝。</p>
        <ul>
          <li>并发争用占位键：中继释放互斥（败方不升正式，争用键单列）</li>
          <li>交班附在线态时间线（见下）</li>
        </ul>
      </details>
      <p v-if="error" class="err">{{ error }}</p>

      <table class="data-table" v-if="filtered.length">
        <thead>
          <tr>
            <th>ID</th><th>中继号</th><th>桥</th><th>在线态</th><th>最后心跳</th>
            <th>释节拍（草案/已释）</th><th>推进闸</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id">
            <td>{{ r.id }}</td>
            <td class="mono">{{ r.relayer_code }}</td>
            <td>{{ r.bridge_code }}</td>
            <td>
              <span class="badge" :class="'relay-' + r.status">{{ r.status }}</span>
            </td>
            <td class="mono">{{ fmtTs(r.last_heartbeat) }}</td>
            <td>{{ r.pending_drafts }} 草案 · {{ r.released_count }} 已释</td>
            <td>
              <span class="badge" :class="r.gate === '可推进' ? 'gate-open' : 'gate-shut'">{{ r.gate }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无记录</p>

      <h3 class="sub-head">交班在线态时间线</h3>
      <table class="data-table" v-if="timeline.length">
        <thead><tr><th>时刻</th><th>类别</th><th>详情</th></tr></thead>
        <tbody>
          <tr v-for="(t, i) in timeline" :key="i">
            <td class="mono">{{ fmtTs(t.ts) }}</td>
            <td>{{ t.kind === 'status_change' ? '在线态变更' : '当班事件' }}</td>
            <td class="mono">
              {{ t.kind === 'status_change'
                ? ('relayers#' + t.data.entity_id + ' ' + t.data.old_value + '→' + t.data.new_value + ' by ' + t.data.actor)
                : (t.data.action + ' ' + t.data.target + ' ' + t.data.detail) }}
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无在线态时间线</p>
    </section>
  `,
};
