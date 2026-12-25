// 展示格式化工具：风险分级、百分比/数字/日期格式化与缺失值占位。

/**
 * 按概率归档风险等级。
 * 阈值 0.7 / 0.4 必须与后端 backend/ml/risk.py 及训练元数据 risk_thresholds 保持一致。
 */
export function riskLevel(probability) {
  if (probability >= 0.7) return '高风险'
  if (probability >= 0.4) return '中风险'
  return '低风险'
}

/** 风险等级 → Element Plus 标签类型（danger/warning/success）。 */
export function riskTagType(level) {
  return { 高风险: 'danger', 中风险: 'warning', 低风险: 'success' }[level] || 'info'
}

/** 小数转百分比字符串，空值与 NaN 统一显示为“—”。 */
export function formatPercent(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${(Number(value) * 100).toFixed(digits)}%`
}

/** 数字千分位格式化，空值与 NaN 统一显示为“—”。 */
export function formatNumber(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return Number(value).toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

/** 去掉暂存文件名前的 20 位时间戳前缀，还原用户看到的原始文件名。 */
export function displaySourceName(savedName) {
  return savedName?.replace(/^\d{20}_/, '') || 'train.csv'
}

/** ISO 时间字符串 → 本地化日期时间；非法值原样返回。 */
export function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

/** 特征取值展示：缺失显示“缺失”，数值按量级保留 0–2 位小数。 */
export function featureValue(value) {
  if (value === null || value === undefined || value === '') return '缺失'
  return typeof value === 'number' ? formatNumber(value, Math.abs(value) < 10 ? 2 : 0) : String(value)
}
