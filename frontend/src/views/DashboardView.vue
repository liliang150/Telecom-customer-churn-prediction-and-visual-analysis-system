<script setup>
// 风险总览页：展示当前预测批次的 KPI、风险结构、概率直方图、区域高风险率、
// 费用-概率散点与高风险客户滚动名单，并可从名单直接打开单客户 SHAP 归因抽屉。
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref } from 'vue'
import { Refresh, Right } from '@element-plus/icons-vue'
import { analysisApi, predictApi } from '../api'
import { getErrorMessage } from '../api/helpers'
import { formatDate, formatNumber, formatPercent } from '../utils/format'
import { buildPriorityFlow, buildPriorityWindow, nextPriorityScrollTop, resolvePriorityScrollTop } from '../utils/priorityFlow'
import PageHeader from '../components/PageHeader.vue'
import EChart from '../components/EChart.vue'
import ShapDrawer from '../components/ShapDrawer.vue'

const loading = ref(false)
const error = ref('')
const data = ref(null)
// 批次列表用于右上角切换“查看哪个批次的预测结果”，空字符串代表默认取最新批次
const batches = ref([])
const selectedBatch = ref('')
const drawerOpen = ref(false)
const selectedCustomer = ref('')
// 高风险名单使用虚拟滚动 + 自动循环滚动，这里保存视口与滚动位置
const priorityViewport = ref(null)
const priorityVisibleScrollTop = ref(0)
const priorityFlow = computed(() => buildPriorityFlow(data.value?.high_risk_customers || [], 6))
const priorityWindow = computed(() => buildPriorityWindow(priorityFlow.value.items, priorityVisibleScrollTop.value, 6))
// 风险摘要中“高风险率最高区域”：按 high_rate 取最大
const topRegion = computed(() => {
  const items = [...(data.value?.regions || [])]
  if (!items.length) return null
  return items.sort((a, b) => b.high_rate - a.high_rate)[0]
})

// 加载总览数据；selectedBatch 为空时不传参数，后端自动选择最新批次
async function load() {
  loading.value = true
  error.value = ''
  try { data.value = await analysisApi.dashboard(selectedBatch.value || undefined) } catch (err) { error.value = getErrorMessage(err) } finally { loading.value = false }
}
async function loadBatches() {
  try { batches.value = await predictApi.batches() } catch { batches.value = [] }
}
// 打开右侧抽屉查看单客户归因
function openShap(row) { selectedCustomer.value = row.customer_id; drawerOpen.value = true }

const priorityMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
let priorityFrame = 0
let previousTimestamp = 0
let priorityScrollPosition = 0
let appliedPriorityScrollTop = 0
// 同步用户手动滚动：区分程序写入的滚动值，避免自动动画与手动滚动互相打架
function syncPriorityScroll() {
  const viewport = priorityViewport.value
  if (!viewport) return
  priorityScrollPosition = resolvePriorityScrollTop(priorityScrollPosition, appliedPriorityScrollTop, viewport.scrollTop)
  appliedPriorityScrollTop = viewport.scrollTop
  priorityVisibleScrollTop.value = viewport.scrollTop
}
// 逐帧驱动自动滚动：鼠标悬停或键盘聚焦时暂停，系统开启减少动效时不滚动
function animatePriority(timestamp) {
  const viewport = priorityViewport.value
  const paused = viewport?.matches(':hover') || viewport?.matches(':focus-within')
  syncPriorityScroll()
  if (viewport && priorityFlow.value.shouldFlow && !priorityMotion.matches && !paused) {
    // 限制单帧间隔 ≤64ms，页面切回前台时不会突然跳跃一大段
    const elapsed = previousTimestamp ? Math.min(timestamp - previousTimestamp, 64) : 0
    const sequenceHeight = priorityFlow.value.items.length * 48
    const duration = priorityFlow.value.items.length * 3500
    priorityScrollPosition = nextPriorityScrollTop(priorityScrollPosition, sequenceHeight, elapsed, duration)
    viewport.scrollTop = priorityScrollPosition
    appliedPriorityScrollTop = viewport.scrollTop
    priorityVisibleScrollTop.value = viewport.scrollTop
  }
  previousTimestamp = timestamp
  priorityFrame = requestAnimationFrame(animatePriority)
}
// 预测完成事件：刷新批次列表；若当前是“最新批次”视图则一并刷新总览
function refreshAfterPrediction() {
  loadBatches()
  if (!selectedBatch.value) load()
}
onMounted(() => {
  load()
  loadBatches()
  // 模型/数据/预测三类更新事件都会触发刷新，保持页面与后台状态一致
  window.addEventListener('model:updated', load)
  window.addEventListener('data:updated', load)
  window.addEventListener('prediction:updated', refreshAfterPrediction)
})
// keep-alive 缓存页面：激活时重启滚动动画，离开时停止以节省性能
onActivated(() => {
  previousTimestamp = 0
  priorityFrame = requestAnimationFrame(animatePriority)
})
onDeactivated(() => cancelAnimationFrame(priorityFrame))
onBeforeUnmount(() => {
  cancelAnimationFrame(priorityFrame)
  window.removeEventListener('model:updated', load)
  window.removeEventListener('data:updated', load)
  window.removeEventListener('prediction:updated', refreshAfterPrediction)
})

// 风险结构环形图：中心显示预测客户总数，数据为低/中/高风险三类计数
const riskOption = computed(() => ({
  color: ['#8ba5b7', '#d49b3e', '#d94b4b'],
  tooltip: { trigger: 'item', formatter: '{b}<br/>{c} 人 · {d}%' },
  legend: { bottom: 0, icon: 'circle', itemWidth: 8, itemHeight: 8, textStyle: { color: '#657786', fontSize: 11 } },
  series: [{ type: 'pie', radius: ['52%', '72%'], center: ['50%', '43%'], avoidLabelOverlap: true, itemStyle: { borderColor: '#fffefb', borderWidth: 3 }, label: { show: true, position: 'center', formatter: () => `${formatNumber(data.value?.kpis.predicted_customers)}\n预测客户`, color: '#102a43', fontSize: 18, lineHeight: 27, fontWeight: 600 }, emphasis: { label: { show: true } }, data: data.value?.risk_distribution || [] }],
}))
// 概率直方图：后端已按 0.1 分十档统计好计数，这里直接作为类目轴数据
const histogramOption = computed(() => ({
  grid: { left: 46, right: 20, top: 22, bottom: 38 },
  tooltip: { trigger: 'axis', formatter: (params) => `流失概率 ${params[0].name}<br/>客户数：${formatNumber(params[0].value)}` },
  xAxis: { type: 'category', data: data.value?.probability_distribution.map((item) => item.range) || [], axisLabel: { color: '#66757f', fontSize: 10, interval: 1 }, axisLine: { lineStyle: { color: '#dfe5ea' } }, axisTick: { show: false } },
  yAxis: { type: 'value', minInterval: 1, axisLabel: { color: '#66757f', fontSize: 10 }, splitLine: { lineStyle: { color: '#edf0f2' } } },
  series: [{ type: 'bar', data: data.value?.probability_distribution.map((item) => item.count) || [], barMaxWidth: 32, itemStyle: { color: '#477dbb', borderRadius: [3, 3, 0, 0] } }],
}))
// 区域高风险率横向条形图：按高风险率升序排列，使最高的区域显示在顶部
const regionOption = computed(() => {
  const items = [...(data.value?.regions || [])].sort((a, b) => a.high_rate - b.high_rate)
  return {
    grid: { left: 72, right: 54, top: 14, bottom: 28 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, formatter: (params) => { const item = items[params[0].dataIndex]; return `区域 ${item.region}<br/>高风险率：${formatPercent(item.high_rate)}<br/>高风险 / 总客户：${item.high} / ${item.total}` } },
    xAxis: { type: 'value', max: (value) => Math.max(value.max * 1.12, 0.01), axisLabel: { color: '#66757f', fontSize: 10, formatter: (value) => `${Math.round(value * 100)}%` }, splitLine: { lineStyle: { color: '#edf0f2' } } },
    yAxis: { type: 'category', data: items.map((item) => `区域 ${item.region}`), axisLabel: { color: '#536776', fontSize: 11 }, axisLine: { show: false }, axisTick: { show: false } },
    series: [{ type: 'bar', data: items.map((item) => item.high_rate), barMaxWidth: 17, itemStyle: { color: '#d94b4b', borderRadius: [0, 3, 3, 0] }, label: { show: true, position: 'right', color: '#7b5555', fontSize: 10, formatter: ({ value }) => formatPercent(value) } }],
  }
})
// 费用-概率散点图：按风险等级拆成三个系列，便于观察高费用客户是否集中在中高风险
const scatterOption = computed(() => {
  const groups = ['低风险', '中风险', '高风险']
  const colors = { 低风险: '#6c94bd', 中风险: '#d49b3e', 高风险: '#d94b4b' }
  return {
    grid: { left: 48, right: 24, top: 42, bottom: 45 },
    legend: { top: 2, right: 8, icon: 'circle', itemWidth: 7, itemHeight: 7, textStyle: { color: '#657786', fontSize: 10 } },
    tooltip: { trigger: 'item', formatter: ({ value }) => `平均月费：¥${formatNumber(value[0], 2)}<br/>流失概率：${formatPercent(value[1])}<br/>${value[2]}` },
    xAxis: { type: 'value', name: '平均月费（元）', nameLocation: 'middle', nameGap: 30, nameTextStyle: { color: '#66757f', fontSize: 10 }, axisLabel: { color: '#66757f', fontSize: 10 }, splitLine: { lineStyle: { color: '#f0f2f4' } } },
    yAxis: { type: 'value', min: 0, max: 1, name: '流失概率', nameTextStyle: { color: '#66757f', fontSize: 10 }, axisLabel: { color: '#66757f', fontSize: 10, formatter: (value) => `${value * 100}%` }, splitLine: { lineStyle: { color: '#edf0f2' } } },
    series: groups.map((level) => ({ name: level, type: 'scatter', symbolSize: 7, itemStyle: { color: colors[level], opacity: .56 }, emphasis: { scale: 1.6, itemStyle: { opacity: 1 } }, data: (data.value?.fee_risk_points || []).filter((item) => item.risk_level === level).map((item) => [item.fee, item.probability, item.risk_level]) })),
  }
})
</script>

<template>
  <div class="workspace-page">
    <PageHeader title="风险总览" description="汇总当前预测批次的客户风险规模、概率分布与关键归因入口。">
      <template #actions>
        <el-select v-model="selectedBatch" class="batch-selector" :disabled="!batches.length" placeholder="最新批次" @change="load">
          <el-option label="最新批次（默认）" value="" />
          <el-option v-for="item in batches" :key="item.batch_id" :value="item.batch_id" :label="`${item.filename} · ${formatDate(item.created_at)}`" />
        </el-select>
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新数据</el-button>
      </template>
    </PageHeader>
    <el-result v-if="error && !data" icon="warning" title="总览暂时不可用" :sub-title="error"><template #extra><el-button type="primary" @click="load">重新加载</el-button></template></el-result>
    <template v-else>
      <section class="kpi-band overview-kpis" aria-label="关键指标" aria-live="polite">
        <div class="kpi-item"><div class="kpi-label">预测客户数</div><div class="kpi-value">{{ formatNumber(data?.kpis.predicted_customers) }}</div><div class="kpi-note">{{ data?.batch_id ? `批次 ${data.batch_id}` : '单客户预测记录' }}</div></div>
        <div class="kpi-item emphasis"><div class="kpi-label">高风险客户</div><div class="kpi-value">{{ formatNumber(data?.kpis.high_risk_customers) }}</div><div class="kpi-note">流失概率 ≥ 70%</div></div>
        <div class="kpi-item"><div class="kpi-label">高风险客户占比</div><div class="kpi-value">{{ formatPercent(data?.kpis.high_risk_rate) }}</div><div class="kpi-note">当前预测范围</div></div>
        <div class="kpi-item"><div class="kpi-label">XGBoost AUC</div><div class="kpi-value">{{ formatNumber(data?.kpis.model_auc, 3) }}</div><div class="kpi-note">当前生效模型</div></div>
      </section>
      <div class="overview-layout">
        <div class="overview-main">
          <section class="panel"><div class="panel-header"><div><h2>客户风险结构</h2><p>低、中、高风险客户数量与占比</p></div></div><div class="panel-body"><EChart :option="riskOption" :loading="loading" :empty="!data?.risk_distribution?.length" height="320px" aria-label="客户风险分布环形图" /></div></section>
          <section class="panel"><div class="panel-header"><div><h2>流失概率直方图</h2><p>以 0.1 为区间观察预测概率分布</p></div></div><div class="panel-body"><EChart :option="histogramOption" :loading="loading" :empty="!data?.probability_distribution?.length" height="320px" aria-label="流失概率分布直方图" /></div></section>
          <section class="panel"><div class="panel-header"><div><h2>区域高风险率</h2><p>按地理区域比较高风险客户占比</p></div></div><div class="panel-body"><EChart :option="regionOption" :loading="loading" :empty="!data?.regions?.length" height="280px" aria-label="区域高风险率横向条形图" /></div></section>
          <section class="panel"><div class="panel-header"><div><h2>费用与流失风险</h2><p>每个点代表一位客户，最多展示 500 个样本</p></div></div><div class="panel-body"><EChart :option="scatterOption" :loading="loading" :empty="!data?.fee_risk_points?.length" height="280px" aria-label="平均月费与流失概率散点图" /></div></section>
        </div>
        <aside class="overview-side" aria-label="风险摘要与高风险客户">
          <section class="panel summary-panel">
            <div class="panel-header"><div><h2>风险摘要</h2><p>当前预测范围的关键结论</p></div></div>
            <div class="summary-body" v-loading="loading">
              <div class="summary-item">
                <span>高风险客户</span>
                <strong>{{ formatNumber(data?.kpis.high_risk_customers) }}<small> 人</small></strong>
              </div>
              <div class="summary-item">
                <span>高风险占比</span>
                <strong>{{ formatPercent(data?.kpis.high_risk_rate) }}</strong>
              </div>
              <div class="summary-item">
                <span>高风险率最高区域</span>
                <strong>{{ topRegion ? `区域 ${topRegion.region}` : '—' }}</strong>
                <small v-if="topRegion" class="region-rate">高风险率 {{ formatPercent(topRegion.high_rate) }}</small>
              </div>
              <div class="summary-footnote">训练集实际流失率 {{ formatPercent(data?.kpis.actual_churn_rate) }} · 训练客户 {{ formatNumber(data?.kpis.train_customers) }}</div>
            </div>
          </section>
          <section class="panel priority-panel">
            <div class="panel-header">
              <div><h2>高风险客户</h2><p>当前批次全部 {{ formatNumber(priorityFlow.items.length) }} 人，按流失概率降序循环展示</p></div>
              <router-link to="/customers" class="view-all">全部客户 <el-icon><Right /></el-icon></router-link>
            </div>
            <div class="priority-table-shell" v-loading="loading" aria-label="高风险客户，按流失概率降序排列，点击归因查看 SHAP 解释">
              <div class="priority-grid priority-header" role="row">
                <div role="columnheader">客户 ID</div>
                <div class="cell-prob" role="columnheader">流失概率</div>
                <div class="cell-region" role="columnheader">区域</div>
                <div class="cell-fee" role="columnheader">平均月费</div>
                <div class="cell-factor" role="columnheader">首要风险因素</div>
                <div class="cell-action" role="columnheader">归因</div>
              </div>
              <div v-if="!loading && !priorityFlow.items.length" class="priority-empty">暂无高风险客户</div>
              <div v-else ref="priorityViewport" class="priority-viewport" @scroll="syncPriorityScroll">
                <div class="priority-track" :style="{ height: `${priorityWindow.totalHeight}px` }">
                  <div
                    v-for="{ customer: row, index, offset } in priorityWindow.rows"
                    :key="index"
                    class="priority-row"
                    :style="{ transform: `translateY(${offset}px)` }"
                    :aria-hidden="index >= priorityFlow.items.length ? 'true' : undefined"
                  >
                    <div class="priority-cell"><span class="customer-id" :title="row.customer_id">{{ row.customer_id }}</span></div>
                    <div class="priority-cell cell-prob"><span class="numeric prob-value">{{ formatPercent(row.probability) }}</span></div>
                    <div class="priority-cell cell-region">{{ row.region }}</div>
                    <div class="priority-cell cell-fee"><template v-if="row.monthly_fee >= 0">¥ {{ formatNumber(row.monthly_fee, 2) }}</template><template v-else>—</template></div>
                    <div class="priority-cell cell-factor"><span class="factor-text" :title="row.top_features?.[0]?.feature || '—'">{{ row.top_features?.[0]?.feature || '—' }}</span></div>
                    <div class="priority-cell cell-action"><el-button link type="primary" :tabindex="index >= priorityFlow.items.length ? -1 : 0" @click="openShap(row)">查看</el-button></div>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </aside>
      </div>
    </template>
    <ShapDrawer v-model="drawerOpen" :customer-id="selectedCustomer" />
  </div>
</template>

<style scoped>
.batch-selector { width: 260px; margin-right: 10px; }
.emphasis .kpi-value { color: #bd4040; }
.kpi-band.overview-kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.overview-layout { display: grid; grid-template-columns: minmax(0, 8fr) minmax(0, 4fr); gap: 18px; align-items: stretch; }
.overview-main { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; min-width: 0; }
.overview-side { display: flex; flex-direction: column; gap: 18px; min-width: 0; }
.summary-panel { flex: 1; display: flex; flex-direction: column; }
.summary-body { flex: 1; display: flex; flex-direction: column; padding: 0 20px 12px; }
.summary-item { flex: 1; display: flex; flex-direction: column; justify-content: center; gap: 4px; padding: 8px 0; border-bottom: 1px solid var(--line-soft); }
.summary-item:last-of-type { border-bottom: 0; }
.summary-item span { color: var(--muted); font-size: 12px; }
.summary-item strong { display: flex; align-items: baseline; gap: 3px; color: var(--navy); font-size: 22px; font-weight: 650; letter-spacing: -.02em; font-variant-numeric: tabular-nums; white-space: nowrap; }
.summary-item small { color: var(--muted); font-size: 11px; font-weight: 400; }
.region-rate { color: #66757f; }
.summary-footnote { margin-top: 8px; padding-top: 12px; border-top: 1px dashed var(--line); color: #66757f; font-size: 11px; line-height: 1.7; }
.priority-panel { flex: 0 0 auto; display: flex; flex-direction: column; container-type: inline-size; }
.priority-panel .panel-header { padding: 15px 16px 12px; }
.priority-table-shell { overflow: hidden; border-radius: 0 0 calc(var(--radius-panel) - 1px) calc(var(--radius-panel) - 1px); }
.view-all { display: inline-flex; align-items: center; gap: 5px; color: #2563c7; font-size: 12px; white-space: nowrap; flex-shrink: 0; }
.priority-grid, .priority-row { display: grid; grid-template-columns: minmax(0, 1fr) 78px 52px; width: 100%; }
.priority-header > div { display: flex; align-items: center; height: 40px; padding: 0 10px; background: #f5f7f8; color: #536776; font-size: 12px; font-weight: 600; white-space: nowrap; }
.priority-header > .cell-region, .priority-header > .cell-fee, .priority-header > .cell-factor,
.priority-row > .cell-region, .priority-row > .cell-fee, .priority-row > .cell-factor { display: none; }
.priority-viewport { height: 288px; overflow-x: hidden; overflow-y: auto; scrollbar-width: thin; scrollbar-color: #c6d0d9 transparent; }
.priority-track { position: relative; }
.priority-row { position: absolute; top: 0; left: 0; height: 48px; background: #fff; }
.priority-row:hover { background: #f6f9fc; }
.priority-cell { display: flex; align-items: center; min-width: 0; height: 48px; padding: 0 10px; box-sizing: border-box; border-bottom: 1px solid #edf0f2; color: #435a6b; font-size: 13px; white-space: nowrap; overflow: hidden; }
.customer-id, .factor-text { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.prob-value { color: #b04545; font-weight: 600; }
.factor-text { color: #536776; font-size: 12px; }
.priority-empty { height: 288px; display: grid; place-items: center; color: var(--muted); font-size: 13px; }
@container (min-width: 320px) {
  .priority-grid, .priority-row { grid-template-columns: minmax(0, 1fr) 78px 54px 52px; }
  .priority-header > .cell-region, .priority-row > .cell-region { display: flex; }
}
@container (min-width: 440px) {
  .priority-grid, .priority-row { grid-template-columns: minmax(0, 1fr) 78px 54px 86px 52px; }
  .priority-header > .cell-fee, .priority-row > .cell-fee { display: flex; }
}
@container (min-width: 500px) {
  .priority-grid, .priority-row { grid-template-columns: minmax(0, 1fr) 78px 54px 86px minmax(108px, 1.1fr) 52px; }
  .priority-header > .cell-factor, .priority-row > .cell-factor { display: flex; }
}
@media (max-width: 1279px) {
  .overview-layout { grid-template-columns: 1fr; }
  .overview-side { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: stretch; }
}
@media (max-width: 1023px) {
  .overview-main { grid-template-columns: 1fr; }
  .overview-side { grid-template-columns: 1fr; }
  .kpi-band.overview-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .kpi-band.overview-kpis .kpi-item:nth-child(3)::before { display: none; }
  .kpi-band.overview-kpis .kpi-item:nth-child(n+3) { border-top: 1px solid var(--line); }
}
</style>
