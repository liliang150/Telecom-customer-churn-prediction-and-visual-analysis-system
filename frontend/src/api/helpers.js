// 接口响应与错误的通用处理工具。

/**
 * 校验后端统一响应信封并取出 data。
 * 后端约定成功响应为 {code: 200, message: 'success', data}；
 * code 不为 200 时直接抛错，让调用方的 catch 分支统一处理。
 */
export function unwrapEnvelope(payload) {
  if (!payload || payload.code !== 200) {
    throw new Error(payload?.message || '服务响应异常')
  }
  return payload.data
}

/** 判断是否为登录态失效（401）。 */
export function isUnauthorized(error) {
  return error?.response?.status === 401
}

/**
 * 把接口错误转换成可展示的中文提示。
 * 兼容三种形态：detail 为字符串（业务错误）、为数组（参数校验错误）、
 * 以及无响应体的网络错误。
 */
export function getErrorMessage(error) {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((item) => item.msg).join('；')
  return error?.message || '操作失败，请稍后重试'
}
