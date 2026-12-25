// 蜂群图着色：把特征原始取值映射到 0–1 的 colorValue，交给 ECharts visualMap 上色。

/** 线性插值分位数（与 numpy.percentile 的线性插值口径一致）。 */
function quantile(sortedValues, probability) {
  const position = (sortedValues.length - 1) * probability
  const lower = Math.floor(position)
  const upper = Math.ceil(position)
  if (lower === upper) return sortedValues[lower]
  return sortedValues[lower] + (sortedValues[upper] - sortedValues[lower]) * (position - lower)
}

/**
 * 为每个样本点补充 colorValue。
 * 按特征分组，用 5% 与 95% 分位数作为色阶端点再截断归一化，
 * 这样极端值不会把大多数点压成同一颜色；分位数相同（近似常量）时统一取中间色。
 * 输入/输出均为 [{feature, value, shap_value}]，输出额外带 colorValue ∈ [0,1]。
 */
export function normalizeSwarmColors(items) {
  const groups = new Map()
  for (const item of items) {
    if (!groups.has(item.feature)) groups.set(item.feature, [])
    groups.get(item.feature).push(item.value)
  }

  const ranges = new Map()
  for (const [feature, values] of groups) {
    const sorted = [...values].sort((a, b) => a - b)
    let low = quantile(sorted, 0.05)
    let high = quantile(sorted, 0.95)
    if (high === low && sorted[0] !== sorted[sorted.length - 1]) {
      low = sorted[0]
      high = sorted[sorted.length - 1]
    }
    ranges.set(feature, { low, high })
  }

  return items.map((item) => {
    const { low, high } = ranges.get(item.feature)
    const colorValue = high === low ? 0.5 : Math.min(1, Math.max(0, (item.value - low) / (high - low)))
    return { ...item, colorValue }
  })
}
