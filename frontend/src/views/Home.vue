<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElButton } from 'element-plus'
import 'element-plus/es/components/button/style/css'
import { checkService } from '../api/health'
import services from '../services.json'

const checking = ref(false)
const results = ref<Record<string, boolean>>({})
async function refresh() {
  checking.value = true
  results.value = {}
  await Promise.all(services.map(async ({ name }) => {
    results.value[name] = await checkService(name)
  }))
  checking.value = false
}
onMounted(refresh)
</script>

<template>
  <main>
    <header><b>TrustAgent</b><a href="/">返回工作台</a></header>
    <section>
      <div><h1>服务连接检查</h1>
        <p aria-live="polite">{{ checking ? '正在检查…' : Object.values(results).filter(Boolean).length + ' / ' + services.length + ' 个服务在线' }}</p>
      </div>
      <ElButton type="primary" :loading="checking" @click="refresh">重新检查</ElButton>
    </section>
    <article v-for="s in services" :key="s.name">
      <div><strong>{{ s.title }}</strong><code>{{ s.name }} · :{{ s.port }}</code></div>
      <span :class="{ online: results[s.name] }">
        {{ results[s.name] === undefined ? '检查中' : results[s.name] ? '在线' : '未连接' }}
      </span>
    </article>
    <p>仅检查各服务的 /health。数据库、模型与 Fabric 网络需单独验证。</p>
  </main>
</template>

<style scoped>
:global(body) { margin:0; background:#f4f7fa; color:#162b43; font:16px system-ui,sans-serif }
main { max-width:760px; margin:5vh auto; padding:0 20px }
header,section,article { display:flex; align-items:center; justify-content:space-between }
header { border-bottom:1px solid #ced9e4; padding:0 0 18px; color:#2058a5; font-size:21px }
section { margin:32px 0 18px }
h1 { font-size:clamp(22px,4vw,30px); margin:0 }
article { background:white; border:1px solid #e1e8f0; padding:15px 20px; border-radius:10px; margin-bottom:9px }
code,p,small { display:block; color:#546780; font-size:14px; margin:6px 0 0 }
article span { color:#8a4b15; background:#fff4df; padding:5px 11px; border-radius:20px; font-size:14px }
article span.online { color:#096547; background:#e3f7ed }
main>p { margin:20px 0 }
</style>

