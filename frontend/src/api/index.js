// 接口封装层：按后端路由分组（认证/分析/预测/数据/系统/模型）。
// 信封已由 http.js 拦截器拆解，这里的每个方法都直接返回业务数据；
// 带文件上传的接口使用 FormData，下载类接口设置 responseType: 'blob'。
import http from './http'

export const authApi = {
  /** 登录，返回 {access_token, username, role} */
  login: (payload) => http.post('/api/auth/login', payload),
  /** 注册普通运营账户（viewer），返回结构同登录 */
  register: (payload) => http.post('/api/auth/register', payload),
  /** 修改当前用户密码，参数 {current_password, new_password} */
  changePassword: (payload) => http.post('/api/auth/password', payload),
  /** 健康检查：数据库连通性与模型是否就绪 */
  health: () => http.get('/api/health'),
}

export const analysisApi = {
  /** 风险总览；不传 batchId 时后端默认取最新批次 */
  dashboard: (batchId) => http.get('/api/analysis/dashboard', { params: batchId ? { batch_id: batchId } : {} }),
  /** 重点客户分页查询，params 支持 risk_level/region/min_fee/customer_id/page/page_size */
  risk: (params) => http.get('/api/analysis/risk', { params }),
  /** 全局特征重要性 + Top12 特征的蜂群图样本 */
  features: () => http.get('/api/analysis/features'),
  /** 单客户 SHAP 归因（取该客户最近一次预测记录） */
  shap: (customerId) => http.get('/api/analysis/shap', { params: { customer_id: customerId } }),
  /** 单特征依赖数据；不传 feature 时后端默认返回重要性第一名的特征 */
  dependency: (feature) => http.get('/api/analysis/dependency', { params: feature ? { feature } : {} }),
}

export const predictApi = {
  /** 取预测数据首行作为演示客户 */
  sample: () => http.get('/api/data/sample'),
  /** 单客户实时预测，record 为原始字段字典 */
  single: (record) => http.post('/api/predict/churn', { record }),
  /** 批量预测：提交文件后返回 job，需轮询 batchStatus 拿进度 */
  batch: (file) => {
    const data = new FormData()
    data.append('file', file)
    return http.post('/api/predict/batch', data, { timeout: 300000 })
  },
  /** 轮询批量预测任务状态 */
  batchStatus: (jobId) => http.get(`/api/predict/batch/${encodeURIComponent(jobId)}`),
  /** 最近 50 个批次 */
  batches: () => http.get('/api/predict/batches'),
  /** 导出批次 CSV（blob，前端再触发浏览器下载） */
  exportBatch: (batchId) => http.get(`/api/predict/batches/${encodeURIComponent(batchId)}/export`, { responseType: 'blob' }),
  /** 删除批次及其全部预测记录 */
  deleteBatch: (batchId) => http.delete(`/api/predict/batches/${encodeURIComponent(batchId)}`),
}

export const dataApi = {
  /** 数据概览：规模、缺失、重复、标签分布与质量报告 */
  overview: () => http.get('/api/data/overview'),
  /** 探索性分析：相关性 Top 特征、分箱流失率与相关矩阵 */
  eda: () => http.get('/api/data/eda'),
  /** 上传并校验数据（第一阶段），kind 为 train 或 predict */
  upload: (kind, file) => {
    const data = new FormData()
    data.append('file', file)
    return http.post(`/api/data/upload?kind=${kind}`, data)
  },
  /** 确认替换数据（第二阶段，管理员），生成数据版本快照 */
  confirm: (savedName, kind) => http.post('/api/data/confirm', { saved_name: savedName, kind }),
  /** 训练/预测数据的历史版本列表 */
  versions: () => http.get('/api/data/versions'),
  /** 恢复指定数据版本 */
  activate: (version) => http.post('/api/data/versions/activate', { version }),
}

export const systemApi = {
  /** 运行环境、模型与数据版本、依赖版本、功能模块 */
  info: () => http.get('/api/system/info'),
}

export const modelApi = {
  /** 当前上线模型的完整元数据与指标 */
  evaluate: () => http.get('/api/model/evaluate'),
  /** 阈值-指标权衡曲线（后端按模型/数据版本缓存） */
  thresholdCurve: () => http.get('/api/model/threshold-curve'),
  /** 解释性评估：集中度、模型一致率、分风险等级 Top 归因 */
  explainability: () => http.get('/api/model/explainability'),
  /** 最近一次最大树深敏感性实验结果 */
  sensitivity: () => http.get('/api/model/sensitivity'),
  /** 启动敏感性实验，返回 job */
  runSensitivity: () => http.post('/api/model/sensitivity', { quick: false }),
  /** 轮询敏感性实验进度 */
  sensitivityStatus: (jobId) => http.get(`/api/model/sensitivity/${encodeURIComponent(jobId)}`),
  /** 最近一次 Lasso 特征筛选实验结果 */
  featureSelection: () => http.get('/api/model/feature-selection'),
  /** 启动特征筛选实验，返回 job */
  runFeatureSelection: () => http.post('/api/model/feature-selection', { quick: false }),
  /** 轮询特征筛选实验进度 */
  featureSelectionStatus: (jobId) => http.get(`/api/model/feature-selection/${encodeURIComponent(jobId)}`),
  /** 导出 Markdown 评估摘要（blob） */
  exportEvaluationReport: () => http.get('/api/model/evaluation-report', { responseType: 'blob' }),
  /** 训练候选模型（产物不会自动上线），返回 job */
  train: () => http.post('/api/model/train', { quick: false }),
  /** 轮询训练任务状态 */
  trainingStatus: (jobId) => http.get(`/api/model/train/${encodeURIComponent(jobId)}`),
  /** 模型版本列表 */
  versions: () => http.get('/api/model/versions'),
  /** 切换上线模型 */
  activate: (version) => http.post('/api/model/activate', { version }),
  /** 删除非上线模型版本 */
  remove: (version) => http.delete(`/api/model/versions/${encodeURIComponent(version)}`),
}
