<script setup>
// 页面标题栏：统一各业务页的大标题、说明文字与右侧操作区（slot: actions）。
defineProps({ title: String, description: String })
</script>

<template>
  <header class="page-header">
    <div>
      <h1>{{ title }}</h1>
      <p v-if="description">{{ description }}</p>
    </div>
    <div v-if="$slots.actions" class="page-actions"><slot name="actions" /></div>
  </header>
</template>

<style scoped>
h1 { text-wrap: balance; }
p { text-wrap: pretty; }
</style>
