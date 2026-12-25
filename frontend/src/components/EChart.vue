<script setup>
// 通用 ECharts 容器：封装实例创建/销毁、尺寸自适应、配置更新与加载/空/错误状态。
// 页面只需传入 option，无需关心 echarts.init 与 resize 细节。
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts'
import { CHART_THEME, registerChurnTheme } from '../utils/chartTheme'

registerChurnTheme(echarts)

const props = defineProps({
  // 完整的 ECharts option；深度监听变化后整体替换
  option: { type: Object, required: true },
  // 容器高度（CSS 值），默认 320px
  height: { type: String, default: '320px' },
  loading: Boolean,
  error: { type: String, default: '' },
  empty: Boolean,
  // 无障碍读屏用的图表描述
  ariaLabel: { type: String, default: '数据图表' },
})

const container = ref(null)
let chart
let observer
let frame
// 尊重系统“减少动态效果”设置，开启时关闭入场动画
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches

// 渲染：错误或空数据时清空画布；否则整体替换 option（notMerge=true，避免残留旧系列）
function render() {
  if (!chart) return
  if (props.error || props.empty) {
    chart.clear()
    return
  }
  chart.setOption({ ...props.option, animation: !reducedMotion, animationDuration: 260, animationEasing: 'cubicOut' }, true)
}

// 尺寸变化时用 requestAnimationFrame 合并多次 resize，避免频繁重绘
function resize() {
  cancelAnimationFrame(frame)
  frame = requestAnimationFrame(() => chart?.resize())
}

onMounted(async () => {
  await nextTick()
  chart = echarts.init(container.value, CHART_THEME, { renderer: 'canvas' })
  // 监听容器尺寸（侧边栏折叠、响应式布局变化）自动调整画布
  observer = new ResizeObserver(resize)
  observer.observe(container.value)
  render()
})

watch(() => props.option, render, { deep: true })
watch(() => [props.error, props.empty], render)

// 卸载时清理动画帧、尺寸监听与图表实例，防止内存泄漏
onBeforeUnmount(() => {
  cancelAnimationFrame(frame)
  observer?.disconnect()
  chart?.dispose()
})

defineExpose({ resize })
</script>

<template>
  <div class="chart-shell" :style="{ height }">
    <div ref="container" class="chart-canvas" role="img" :aria-label="ariaLabel" />
    <div v-if="loading" class="chart-state" aria-live="polite"><span class="state-spinner" />图表加载中</div>
    <div v-else-if="error" class="chart-state chart-error" role="alert">{{ error }}</div>
    <div v-else-if="empty" class="chart-state">暂无可展示的数据</div>
  </div>
</template>

<style scoped>
.chart-shell { width: 100%; min-height: 180px; position: relative; }
.chart-canvas { width: 100%; height: 100%; }
.chart-state { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 9px; background: rgba(255, 254, 251, .88); color: #657786; font-size: 13px; text-align: center; padding: 20px; }
.chart-error { color: #b44242; }
.state-spinner { width: 16px; height: 16px; border: 2px solid #d7e2ef; border-top-color: #2563c7; border-radius: 50%; animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
