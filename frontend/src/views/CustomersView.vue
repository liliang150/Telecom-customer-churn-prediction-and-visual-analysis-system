<script setup>
// 重点客户页：按风险等级、区域、最低月费、客户 ID 组合筛选当前预测范围内的客户，
// 结果按流失概率降序分页展示，可点击某行查看 SHAP 归因。
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Refresh, Search } from '@element-plus/icons-vue'
import { analysisApi } from '../api'
import { getErrorMessage } from '../api/helpers'
import { featureValue, formatNumber, formatPercent } from '../utils/format'
import PageHeader from '../components/PageHeader.vue'
import RiskTag from '../components/RiskTag.vue'
import ShapDrawer from '../components/ShapDrawer.vue'

const route = useRoute()
const loading = ref(false)
const error = ref('')
const result = ref({ items: [], total: 0, distribution: {}, regions: [] })
// 筛选条件直接对应后端 /api/analysis/risk 的查询参数
const filters = reactive({ risk_level: '', region: '', min_fee: null, customer_id: '', page: 1, page_size: 20 })
const drawerOpen = ref(false)
const selectedCustomer = ref('')

// 加载列表：过滤掉空值参数，避免把 "" / null 传给后端导致类型错误
async function load() {
  loading.value = true
  error.value = ''
  const params = Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== '' && value !== null && value !== undefined))
  try { result.value = await analysisApi.risk(params) } catch (err) { error.value = getErrorMessage(err) } finally { loading.value = false }
}
// 应用筛选时回到第一页，避免停留在超出结果范围的页码
function applyFilters() { filters.page = 1; load() }
function resetFilters() { Object.assign(filters, { risk_level: '', region: '', min_fee: null, customer_id: '', page: 1, page_size: 20 }); load() }
function openShap(row) { selectedCustomer.value = row.customer_id; drawerOpen.value = true }

onMounted(() => {
  // 支持从总览页“全部客户”跳转时带 customer_id，直接定位并打开归因抽屉
  if (route.query.customer_id) {
    filters.customer_id = String(route.query.customer_id)
    selectedCustomer.value = filters.customer_id
    drawerOpen.value = true
  }
  load()
  // 新的批量/单客户预测完成后自动刷新名单
  window.addEventListener('prediction:updated', load)
})
onBeforeUnmount(() => window.removeEventListener('prediction:updated', load))
</script>

<template>
  <div class="workspace-page">
    <PageHeader title="重点客户" description="筛选当前预测范围内的客户，按流失概率降序确定挽留优先级并查看个体归因。">
      <template #actions><el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button></template>
    </PageHeader>
    <section class="kpi-band customer-kpis" aria-label="客户范围统计" aria-live="polite">
      <div class="kpi-item"><div class="kpi-label">当前范围</div><div class="kpi-value">{{ formatNumber(result.total) }}</div><div class="kpi-note">位客户</div></div>
      <div class="kpi-item emphasis"><div class="kpi-label">高风险客户</div><div class="kpi-value">{{ formatNumber(result.distribution?.高风险) }}</div><div class="kpi-note">流失概率 ≥ 70%</div></div>
      <div class="kpi-item"><div class="kpi-label">中风险客户</div><div class="kpi-value">{{ formatNumber(result.distribution?.中风险) }}</div><div class="kpi-note">流失概率 40% – 70%</div></div>
      <div class="kpi-item"><div class="kpi-label">低风险客户</div><div class="kpi-value">{{ formatNumber(result.distribution?.低风险) }}</div><div class="kpi-note">流失概率低于 40%</div></div>
    </section>
    <section class="panel customers-panel">
      <div class="panel-header">
        <div><h2>客户名单</h2><p>筛选当前预测范围内的客户，按流失概率降序确定挽留优先级</p></div>
      </div>
      <div class="filter-body" aria-label="客户筛选">
        <el-form label-position="top" @submit.prevent="applyFilters">
          <div class="filter-grid">
            <el-form-item label="风险等级"><el-select v-model="filters.risk_level" clearable placeholder="全部风险" style="width:100%"><el-option label="高风险" value="高风险" /><el-option label="中风险" value="中风险" /><el-option label="低风险" value="低风险" /></el-select></el-form-item>
            <el-form-item label="地理区域"><el-select v-model="filters.region" clearable filterable placeholder="全部区域" style="width:100%"><el-option v-for="item in result.regions" :key="item.region" :label="`区域 ${item.region}（${item.total}）`" :value="item.region" /></el-select></el-form-item>
            <el-form-item label="最低平均月费"><el-input-number v-model="filters.min_fee" :min="0" :precision="2" :controls="false" placeholder="不限金额" style="width:100%" /></el-form-item>
            <el-form-item label="客户 ID"><el-input v-model="filters.customer_id" clearable placeholder="支持模糊查询" @keyup.enter="applyFilters" /></el-form-item>
            <div class="filter-actions"><el-button native-type="button" @click="resetFilters">重置</el-button><el-button type="primary" native-type="submit" :icon="Search" :loading="loading">查询客户</el-button></div>
          </div>
        </el-form>
      </div>
      <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="error-alert" />
      <el-table class="data-table" :data="result.items" v-loading="loading" empty-text="没有符合条件的客户" row-key="customer_id">
        <el-table-column prop="customer_id" label="客户 ID" min-width="125" fixed="left" />
        <el-table-column label="流失概率（降序）" min-width="160"><template #default="{ row }"><div class="probability-cell"><strong>{{ formatPercent(row.probability, 2) }}</strong><el-progress :percentage="Math.round(row.probability * 100)" :show-text="false" :stroke-width="5" :color="row.probability >= .7 ? '#d94b4b' : row.probability >= .4 ? '#d49b3e' : '#6c94bd'" /></div></template></el-table-column>
        <el-table-column label="风险等级" width="100"><template #default="{ row }"><RiskTag :level="row.risk_level" /></template></el-table-column>
        <el-table-column prop="region" label="区域" width="90" />
        <el-table-column label="平均月费" min-width="115"><template #default="{ row }"><template v-if="row.monthly_fee >= 0">¥ {{ formatNumber(row.monthly_fee, 2) }}</template><template v-else>—</template></template></el-table-column>
        <el-table-column label="主要贡献特征" min-width="230"><template #default="{ row }"><span class="table-feature" :title="row.top_features?.map((item) => `${item.feature}：${featureValue(item.feature_value)}`).join('；')">{{ row.top_features?.[0]?.feature || '—' }}<template v-if="row.top_features?.[0]"> · {{ featureValue(row.top_features[0].feature_value) }}</template></span></template></el-table-column>
        <el-table-column prop="model_version" label="模型版本" min-width="160" show-overflow-tooltip />
        <el-table-column label="操作" width="100" fixed="right"><template #default="{ row }"><el-button link type="primary" @click="openShap(row)">SHAP 归因</el-button></template></el-table-column>
      </el-table>
      <div class="table-footer"><el-pagination v-model:current-page="filters.page" v-model:page-size="filters.page_size" :total="result.total" :page-sizes="[20, 50, 100]" layout="total, sizes, prev, pager, next, jumper" background @current-change="load" @size-change="applyFilters" /></div>
    </section>
    <ShapDrawer v-model="drawerOpen" :customer-id="selectedCustomer" />
  </div>
</template>

<style scoped>
.customer-kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.customer-kpis .emphasis .kpi-value { color: #bd4040; }
.customer-kpis .kpi-item:nth-child(4)::before { display: block; }
.filter-body { padding: 14px 20px 0; border-bottom: 1px solid var(--line-soft); }
.filter-grid { display: grid; grid-template-columns: 1fr 1.2fr 1fr 1.2fr auto; gap: 14px; align-items: end; }
.filter-grid :deep(.el-form-item) { margin-bottom: 16px; }.filter-grid :deep(.el-form-item__label) { font-size: 12px; line-height: 1.5; margin-bottom: 6px; }
.filter-actions { display: flex; gap: 8px; padding-bottom: 16px; }
.error-alert { margin: 12px 20px 0; }
.probability-cell { display: grid; grid-template-columns: 58px minmax(50px, 1fr); align-items: center; gap: 10px; }.probability-cell strong { font-weight: 600; color: #314b60; font-variant-numeric: tabular-nums; }
@media (min-width: 901px) { .customer-kpis .kpi-item:nth-child(n+4) { border-top: 0; } }
@media (max-width: 1250px) { .filter-grid { grid-template-columns: repeat(4, 1fr); }.filter-actions { grid-column: 4; justify-content: flex-end; } }
@media (max-width: 900px) { .customer-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }.customer-kpis .kpi-item:nth-child(n+3) { border-top: 1px solid var(--line); }.customer-kpis .kpi-item:nth-child(odd)::before { display: none; } }
@media (max-width: 850px) { .filter-grid { grid-template-columns: repeat(2, 1fr); }.filter-actions { grid-column: 2; } }
@media (max-width: 540px) { .filter-grid { grid-template-columns: 1fr; gap: 0; }.filter-actions { grid-column: auto; justify-content: stretch; }.filter-actions .el-button { flex: 1; } }
</style>
