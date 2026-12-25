// 路由表与全局守卫。
// 业务页面全部懒加载，首屏只加载登录页或当前页面的代码块；
// 未登录访问任意业务页会被重定向到登录页，并携带 redirect 以便登录后跳回。
import { createRouter, createWebHistory } from 'vue-router'
import { useAuth } from '../stores/auth'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue'), meta: { title: '登录' } },
  // AppShell 为带侧边栏/顶栏的布局壳，六个业务页面作为其子路由渲染在内容区
  {
    path: '/',
    component: () => import('../layouts/AppShell.vue'),
    children: [
      { path: '', redirect: '/dashboard' },
      { path: 'dashboard', name: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '风险总览' } },
      { path: 'customers', name: 'customers', component: () => import('../views/CustomersView.vue'), meta: { title: '重点客户' } },
      { path: 'features', name: 'features', component: () => import('../views/FeatureAnalysisView.vue'), meta: { title: '特征分析' } },
      { path: 'prediction', name: 'prediction', component: () => import('../views/PredictionView.vue'), meta: { title: '流失预测' } },
      { path: 'data-model', name: 'data-model', component: () => import('../views/DataModelView.vue'), meta: { title: '数据与模型' } },
      { path: 'system', name: 'system', component: () => import('../views/SystemInfoView.vue'), meta: { title: '系统信息' } },
    ],
  },
  // 未知路径统一回到总览页
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach((to) => {
  const { isAuthenticated } = useAuth()
  // 未登录访问业务页：带上原目标路径去登录
  if (to.path !== '/login' && !isAuthenticated.value) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  // 已登录再访问登录页：直接进入工作台
  if (to.path === '/login' && isAuthenticated.value) return '/dashboard'
  // 路由 meta.title 作为浏览器标题后缀
  document.title = `${to.meta.title || '工作台'} · 客户流失智能运营平台`
  return true
})

export default router
