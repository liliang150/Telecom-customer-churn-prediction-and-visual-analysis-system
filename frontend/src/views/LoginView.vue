<script setup>
// 登录/注册页：同一表单在两种模式间切换，登录成功按 redirect 参数跳回原页面。
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock, User } from '@element-plus/icons-vue'
import { useAuth } from '../stores/auth'
import { getErrorMessage } from '../api/helpers'

const REMEMBER_KEY = 'churn_remember_username'
const router = useRouter()
const route = useRoute()
const { login, register } = useAuth()
// 记住用户名只保存用户名，不保存密码
const remembered = localStorage.getItem(REMEMBER_KEY) || ''
const mode = ref('login')
// 演示环境预填默认管理员账号，方便答辩时直接登录
const form = reactive({ username: remembered || 'admin', password: 'admin123', confirm: '' })
const remember = ref(Boolean(remembered))
const loading = ref(false)
const error = ref('')
// 从工作台因 401 跳回时会带 expired=1，提示登录已过期
const notice = ref(route.query.expired === '1' ? '登录已过期，请重新登录' : '')
const capsLock = ref(false)
const usernameRef = ref()
const passwordRef = ref()

// 用户重新输入时清掉旧错误，避免提示滞留
watch(() => [form.username, form.password, form.confirm], () => {
  if (error.value) error.value = ''
})

onMounted(() => {
  // 桌面端自动聚焦：已填用户名则聚焦密码框
  if (window.innerWidth > 760) (form.username ? passwordRef.value : usernameRef.value)?.focus()
})

// 检测大写锁定并提示，减少密码输错
function checkCapsLock(event) {
  capsLock.value = Boolean(event.getModifierState?.('CapsLock'))
}

// 切换登录/注册模式：清空密码与错误，注册模式下不预填 admin
function switchMode(next) {
  if (mode.value === next) return
  mode.value = next
  error.value = ''
  capsLock.value = false
  form.password = ''
  form.confirm = ''
  if (next === 'register') {
    notice.value = ''
    if (form.username === 'admin') form.username = ''
  } else if (!form.username) {
    form.username = remembered || 'admin'
  }
}

// 提交：先做前端校验（用户名、密码长度、两次一致），再调用登录或注册接口
async function submit() {
  if (loading.value) return
  error.value = ''
  notice.value = ''
  const username = form.username.trim()
  if (!username || !form.password) {
    error.value = '请输入用户名和密码'
    return
  }
  if (mode.value === 'register') {
    if (username.length < 3) {
      error.value = '用户名至少 3 个字符'
      return
    }
    if (form.password.length < 8) {
      error.value = '密码至少 8 位'
      return
    }
    if (form.password !== form.confirm) {
      error.value = '两次输入的密码不一致'
      return
    }
  }
  loading.value = true
  try {
    if (mode.value === 'register') {
      await register({ username, password: form.password })
    } else {
      await login({ username, password: form.password })
      // 勾选“记住用户名”时持久化，否则清除
      if (remember.value) localStorage.setItem(REMEMBER_KEY, username)
      else localStorage.removeItem(REMEMBER_KEY)
    }
    // 只接受站内相对路径，防止 redirect 参数被用于跳转到外部站点
    const redirect = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') ? route.query.redirect : '/dashboard'
    await router.replace(redirect)
  } catch (err) {
    error.value = getErrorMessage(err)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-context" aria-label="平台介绍">
      <div class="login-brand"><div class="login-mark"><span /><span /><span /></div><strong>流失智析</strong></div>
      <div class="context-copy">
        <span class="eyebrow">TELECOM CUSTOMER INTELLIGENCE</span>
        <h1>把客户风险转化为<br>清晰的运营行动</h1>
        <p>基于 XGBoost 的电信客户流失预测与可视化分析系统</p>
      </div>
      <div class="context-foot"><span>风险识别</span><i /><span>特征归因</span><i /><span>精准挽留</span></div>
    </section>
    <section class="login-workspace">
      <form class="login-form" @submit.prevent="submit">
        <div class="form-heading">
          <span>运营工作台</span>
          <h2>{{ mode === 'login' ? '欢迎登录' : '创建账户' }}</h2>
          <p>{{ mode === 'login' ? '使用系统账户进入客户风险工作区' : '注册后以运营用户身份进入工作区' }}</p>
        </div>
        <div v-if="notice" class="login-notice" role="status">{{ notice }}</div>
        <div class="field-group">
          <label for="username">用户名</label>
          <el-input id="username" ref="usernameRef" v-model="form.username" size="large" autocomplete="username" placeholder="请输入用户名" :prefix-icon="User" :aria-invalid="Boolean(error)" aria-describedby="login-error" />
        </div>
        <div class="field-group">
          <label for="password">{{ mode === 'login' ? '密码' : '设置密码' }}</label>
          <el-input id="password" ref="passwordRef" v-model="form.password" size="large" type="password" show-password :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" :placeholder="mode === 'login' ? '请输入密码' : '至少 8 位'" :prefix-icon="Lock" :aria-invalid="Boolean(error)" aria-describedby="login-error" @keyup="checkCapsLock" @blur="capsLock = false" />
          <div v-if="capsLock" class="caps-hint">大写锁定已开启</div>
        </div>
        <div v-if="mode === 'register'" class="field-group">
          <label for="confirm">确认密码</label>
          <el-input id="confirm" v-model="form.confirm" size="large" type="password" show-password autocomplete="new-password" placeholder="再次输入密码" :prefix-icon="Lock" :aria-invalid="Boolean(error)" aria-describedby="login-error" />
        </div>
        <div v-if="mode === 'login'" class="login-options"><el-checkbox v-model="remember" size="small">记住用户名</el-checkbox></div>
        <div id="login-error" class="login-error" aria-live="polite">{{ error }}</div>
        <el-button type="primary" size="large" native-type="submit" :loading="loading" :disabled="loading">{{ loading ? (mode === 'login' ? '正在验证…' : '正在创建…') : (mode === 'login' ? '进入工作台' : '注册并登录') }}</el-button>
        <div class="login-switch">
          <template v-if="mode === 'login'">还没有账户？<button type="button" @click="switchMode('register')">立即注册</button></template>
          <template v-else>已有账户？<button type="button" @click="switchMode('login')">返回登录</button></template>
        </div>
        <div v-if="mode === 'login'" class="login-hint"><span>答辩演示账户</span><code>admin / admin123</code></div>
      </form>
      <footer>毕业设计 · 电信客户流失智能运营平台</footer>
    </section>
  </main>
</template>

<style scoped>
.login-page { min-height: 100vh; display: grid; grid-template-columns: minmax(380px, .95fr) minmax(460px, 1.05fr); background: #fffefb; }
.login-context { background: #102a43; color: #fff; padding: 48px clamp(40px, 6vw, 92px) 38px; display: flex; flex-direction: column; position: relative; overflow: hidden; }
.login-context::after { content: ""; position: absolute; right: -120px; bottom: 12%; width: 360px; height: 360px; border: 1px solid rgba(150,184,217,.12); border-radius: 50%; box-shadow: 0 0 0 70px rgba(150,184,217,.035), 0 0 0 140px rgba(150,184,217,.025); pointer-events: none; }
.login-brand { display: flex; align-items: center; gap: 12px; font-size: 18px; letter-spacing: .1em; }
.login-mark { width: 32px; height: 32px; border: 1px solid rgba(255,255,255,.4); border-radius: 7px; padding: 7px; display: flex; align-items: flex-end; gap: 3px; }
.login-mark span { width: 4px; background: #d7e7f8; }.login-mark span:nth-child(1) { height: 8px; }.login-mark span:nth-child(2) { height: 17px; }.login-mark span:nth-child(3) { height: 12px; }
.context-copy { margin: auto 0; position: relative; z-index: 1; }
.eyebrow { color: #89a6c0; font-size: 10px; letter-spacing: .18em; }
.context-copy h1 { margin: 22px 0 20px; font-size: clamp(31px, 3.4vw, 46px); line-height: 1.4; letter-spacing: -.02em; font-weight: 550; }
.context-copy p { color: #a9bccb; max-width: 390px; font-size: 14px; line-height: 1.8; }
.context-foot { display: flex; align-items: center; gap: 13px; color: #91a8bb; font-size: 11px; position: relative; z-index: 1; }.context-foot i { width: 3px; height: 3px; background: #59748c; border-radius: 50%; }
.login-workspace { display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 40px 28px 24px; }
.login-form { width: min(100%, 390px); margin: auto; }
.form-heading > span { color: #2563c7; font-size: 11px; letter-spacing: .12em; }
.form-heading h2 { margin: 13px 0 9px; font-size: 29px; font-weight: 600; color: #102a43; }
.form-heading p { margin: 0 0 34px; color: #788895; font-size: 13px; }
.field-group { margin-bottom: 20px; }.field-group label { display: block; margin-bottom: 8px; color: #3d5569; font-size: 12px; font-weight: 550; }
.field-group :deep(.el-input__wrapper) { padding: 4px 13px; }
.login-notice { margin: -18px 0 18px; padding: 9px 12px; border-radius: 8px; background: #eef5fd; color: #2563c7; font-size: 12px; }
.caps-hint { margin-top: 6px; color: #b7791f; font-size: 12px; }
.login-options { display: flex; align-items: center; justify-content: space-between; margin: -6px 0 10px; }
.login-options :deep(.el-checkbox__label) { font-size: 12px; color: #657786; }
.login-error { min-height: 25px; color: #c74646; font-size: 12px; margin-top: -4px; }
.login-form > .el-button { width: 100%; height: 44px; }
.login-switch { margin-top: 14px; text-align: center; color: #788895; font-size: 12px; }
.login-switch button { border: 0; background: none; padding: 0 2px; color: #2563c7; font-size: 12px; cursor: pointer; }
.login-switch button:hover { text-decoration: underline; }
.login-hint { margin-top: 16px; display: flex; justify-content: space-between; color: #8a98a4; font-size: 11px; }.login-hint code { color: #597185; font-family: inherit; }
.login-workspace footer { color: #9aa6af; font-size: 10px; text-align: center; }
@media (max-width: 760px) { .login-page { grid-template-columns: 1fr; }.login-context { display: none; }.login-workspace { min-height: 100vh; padding: 32px 24px 22px; } }
</style>
