// 全局 axios 实例：统一注入登录令牌、拆分响应信封、处理登录态失效。
// 所有业务模块都通过本实例发请求，避免各处重复写鉴权与错误处理。
import axios from 'axios'
import { unwrapEnvelope } from './helpers'

const http = axios.create({
  baseURL: '/',
  // 训练、批量预测等接口耗时较长，默认给 120 秒；批量预测单独放宽到 300 秒
  timeout: 120000,
})

// 请求拦截：从 localStorage 读取 JWT，按 Bearer 方案放入 Authorization 头
http.interceptors.request.use((config) => {
  const token = localStorage.getItem('churn_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

http.interceptors.response.use(
  (response) => {
    // 文件下载（CSV / Markdown）返回 blob，保持原始响应以便前端自行保存
    if (response.config.responseType === 'blob') return response
    // 普通 JSON 响应统一拆掉 {code, message, data} 信封，调用方直接拿到 data
    return unwrapEnvelope(response.data)
  },
  (error) => {
    // 401 表示令牌失效：清理本地会话并广播事件，由 AppShell 统一跳转登录页
    if (error?.response?.status === 401) {
      localStorage.removeItem('churn_token')
      localStorage.removeItem('churn_user')
      window.dispatchEvent(new CustomEvent('auth:unauthorized'))
    }
    return Promise.reject(error)
  },
)

export default http
