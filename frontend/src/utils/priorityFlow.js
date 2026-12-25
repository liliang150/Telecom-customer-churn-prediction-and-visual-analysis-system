// 总览页“高风险客户”滚动列表的工具函数。
// 列表行高固定 48px；数据超过可视行数时把列表复制一份首尾衔接，实现无缝循环滚动，
// 同时只渲染可视窗口附近的行（虚拟滚动），避免上百行 DOM 拖慢页面。

/**
 * 预处理列表：按流失概率降序，判断是否需要循环滚动。
 * 返回 {items, shouldFlow, sequences}，其中 sequences 为渲染用的数据序列。
 */
export function buildPriorityFlow(customers, visibleRows = 6) {
  const items = [...customers].sort((a, b) => b.probability - a.probability)
  const shouldFlow = items.length > visibleRows
  return {
    items,
    shouldFlow,
    sequences: shouldFlow ? [items, items] : [items],
  }
}

/**
 * 计算当前滚动位置需要渲染的行。
 * 参数：items（升序客户列表）、scrollTop（容器滚动距离）、visibleRows（可视行数）、overscan（上下预渲染行数）。
 * 索引对 items.length 取模，使第二份副本继续使用同一批数据，实现循环。
 * 返回 {rows: [{customer, index, offset}], totalHeight}，offset 用于 absolute 定位。
 */
export function buildPriorityWindow(items, scrollTop, visibleRows = 6, overscan = 2) {
  const rowHeight = 48
  const rowCount = items.length > visibleRows ? items.length * 2 : items.length
  const start = Math.max(0, Math.floor(scrollTop / rowHeight) - overscan)
  const end = Math.min(rowCount, Math.ceil((scrollTop + visibleRows * rowHeight) / rowHeight) + overscan)
  const rows = []
  for (let index = start; index < end; index += 1) {
    rows.push({ customer: items[index % items.length], index, offset: index * rowHeight })
  }
  return { rows, totalHeight: rowCount * rowHeight }
}

/**
 * 区分“自动滚动写入的位置”和“用户手动滚动的位置”。
 * 若实际 scrollTop 与上次写入值差异明显，说明用户接管了滚动，应改用实际值，
 * 避免自动动画把用户的手动滚动立即拉回。
 */
export function resolvePriorityScrollTop(preciseScrollTop, appliedScrollTop, actualScrollTop) {
  return Math.abs(actualScrollTop - appliedScrollTop) > 0.01 ? actualScrollTop : preciseScrollTop
}

/**
 * 根据帧间隔推进自动滚动位置，走完一份序列后取模回到起点，形成无限循环。
 * durationMs 默认 28 秒滚完一份，elapsedMs 由 requestAnimationFrame 提供（上限 64ms 防跳变）。
 */
export function nextPriorityScrollTop(scrollTop, sequenceHeight, elapsedMs, durationMs = 28000) {
  if (sequenceHeight <= 0 || elapsedMs <= 0) return scrollTop
  const next = scrollTop + sequenceHeight * (elapsedMs / durationMs)
  return next >= sequenceHeight ? next % sequenceHeight : next
}
