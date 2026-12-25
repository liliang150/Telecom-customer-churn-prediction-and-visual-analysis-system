<script setup>
// 风险等级标签：把“低风险/中风险/高风险”映射为固定的标签配色。
// 分级文案由后端返回，前端只负责展示，不重复做阈值判断。
import { computed } from 'vue'
import { riskTagType } from '../utils/format'

const props = defineProps({ level: { type: String, default: '未知' } })

// tone 用于附加 CSS 类（tone-low / tone-medium / tone-high），实现自定义底色与文字色
const tone = computed(() => ({ 低风险: 'low', 中风险: 'medium', 高风险: 'high' }[props.level] || 'unknown'))
</script>

<template>
  <el-tag :type="riskTagType(level)" :class="['risk-tag', `tone-${tone}`]" effect="light" round size="small">{{ level }}</el-tag>
</template>

<style scoped>
.risk-tag { font-size: 11.5px; font-weight: 500; padding: 0 10px; }
.tone-low { --el-tag-bg-color: #eef2f5; --el-tag-border-color: rgba(139, 165, 183, .34); --el-tag-text-color: #51697c; }
.tone-medium { --el-tag-bg-color: #fdf6e8; --el-tag-border-color: rgba(212, 155, 62, .34); --el-tag-text-color: #8a6118; }
.tone-high { --el-tag-bg-color: #fdeeee; --el-tag-border-color: rgba(217, 75, 75, .34); --el-tag-text-color: #a53232; }
.tone-unknown { --el-tag-bg-color: #f2f5f7; --el-tag-border-color: #e2e7eb; --el-tag-text-color: #6b7c8a; }
</style>
