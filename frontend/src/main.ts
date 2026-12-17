import { createApp, h } from 'vue'
import { createRouter, createWebHistory, RouterView } from 'vue-router'
import Portal from './views/Portal.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: Portal },
    { path: '/health', component: () => import('./views/Home.vue') }
  ]
})
createApp({ render: () => h(RouterView) }).use(router).mount('#app')
