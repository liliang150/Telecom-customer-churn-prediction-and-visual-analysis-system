const FONT_FAMILY = '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", system-ui, -apple-system, sans-serif'

export const CHART_THEME = 'churn'

export const LEVEL_COLORS = Object.freeze({ low: '#8ba5b7', medium: '#d49b3e', high: '#d94b4b' })

export const SERIES_COLORS = Object.freeze({
  primary: '#2563c7',
  baseline: '#9a6eaa',
  neutral: '#477dbb',
  muted: '#9aafbf',
  positive: '#d94b4b',
  negative: '#367bc5',
})

export const AXIS_COLORS = Object.freeze({
  line: '#dfe5ea',
  grid: '#edf0f2',
  label: '#66757f',
  name: '#657786',
})

export function registerChurnTheme(echarts) {
  echarts.registerTheme(CHART_THEME, {
    color: ['#2563c7', '#d49b3e', '#d94b4b', '#477dbb', '#9a6eaa', '#5c8f7f', '#8ba5b7'],
    textStyle: { fontFamily: FONT_FAMILY, color: '#536776', fontSize: 11 },
    legend: {
      itemWidth: 9,
      itemHeight: 9,
      itemGap: 16,
      textStyle: { color: '#536776', fontSize: 11 },
    },
    tooltip: {
      backgroundColor: 'rgba(255, 254, 251, 0.98)',
      borderColor: '#e2e7eb',
      borderWidth: 1,
      padding: [9, 12],
      textStyle: { color: '#314b60', fontSize: 12, fontFamily: FONT_FAMILY },
      extraCssText: 'box-shadow: 0 10px 28px rgba(16, 42, 67, 0.12); border-radius: 8px;',
      axisPointer: {
        lineStyle: { color: '#c8d3dc', width: 1 },
        crossStyle: { color: '#c8d3dc', width: 1 },
        shadowStyle: { color: 'rgba(37, 99, 199, 0.06)' },
      },
    },
    categoryAxis: {
      axisLine: { lineStyle: { color: AXIS_COLORS.line } },
      axisTick: { show: false },
      axisLabel: { color: AXIS_COLORS.label, fontSize: 10 },
      splitLine: { show: false },
    },
    valueAxis: {
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: AXIS_COLORS.label, fontSize: 10 },
      splitLine: { lineStyle: { color: AXIS_COLORS.grid } },
    },
    line: { symbolSize: 5, lineStyle: { width: 2 } },
    bar: { itemStyle: { borderRadius: [3, 3, 0, 0] } },
    pie: {
      itemStyle: { borderColor: '#fffefb', borderWidth: 2 },
      label: { color: '#314b60', fontSize: 11 },
    },
    scatter: { symbolSize: 6 },
  })
}
