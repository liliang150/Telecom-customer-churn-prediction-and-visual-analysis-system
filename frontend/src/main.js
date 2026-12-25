// 前端入口：注册路由与 Element Plus（中文语言包），挂载根组件。
// Element Plus 全量引入并统一设置 zh-cn，保证分页、日期等内置文案为中文。
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import './assets/main.css'
import App from './App.vue'
import router from './router'

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount('#app')
