// 轻量会话状态：token 与用户信息保存在 localStorage，刷新页面后仍保持登录。
// 所有页面通过 useAuth() 共享同一份 reactive state，不做额外状态管理库。
import { computed, reactive } from 'vue'
import { authApi } from '../api'

/** 读取本地缓存的用户信息；JSON 损坏时按未登录处理。 */
function storedUser() {
  try {
    return JSON.parse(localStorage.getItem('churn_user') || 'null')
  } catch {
    return null
  }
}

const state = reactive({
  token: localStorage.getItem('churn_token') || '',
  user: storedUser(),
})

export function useAuth() {
  /** 是否已登录（仅以 token 是否存在判断，失效由接口 401 兜底）。 */
  const isAuthenticated = computed(() => Boolean(state.token))
  /** 是否管理员：控制训练、切换版本、替换数据等按钮的显隐。 */
  const isAdmin = computed(() => state.user?.role === 'admin')

  /** 登录/注册成功后写入会话并持久化到 localStorage。 */
  function applySession(data) {
    state.token = data.access_token
    state.user = { username: data.username, role: data.role }
    localStorage.setItem('churn_token', data.access_token)
    localStorage.setItem('churn_user', JSON.stringify(state.user))
  }

  async function login(credentials) {
    applySession(await authApi.login(credentials))
  }

  async function register(credentials) {
    applySession(await authApi.register(credentials))
  }

  /** 退出登录：清空内存状态与本地存储。 */
  function logout() {
    state.token = ''
    state.user = null
    localStorage.removeItem('churn_token')
    localStorage.removeItem('churn_user')
  }

  return { state, isAuthenticated, isAdmin, login, register, logout }
}
