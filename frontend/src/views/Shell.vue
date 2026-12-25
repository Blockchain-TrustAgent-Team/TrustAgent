<script setup lang="ts">
import {ref,watch} from 'vue'
import {Menu,User,Document,Wallet,Search,Checked,Monitor,Expand,Fold,Grid} from '@element-plus/icons-vue'
import {sample,type Row} from '../api/client'
import {organizationName} from '../organizations'
const props=defineProps<{user:Row,role:string,nav:string[],page:string,active:string,busy:boolean,trail:{name:string}[]}>()
const emit=defineEmits<{go:[name:string],logout:[],back:[],ancestor:[index:number]}>()
const icons:Row={'工作台':Monitor,'我的任务':Document,'验收中心':Checked,'积分钱包':Wallet,'交易查询':Search,'我的智能体':User,'智能体市场':Grid}
const narrow=()=>matchMedia('(max-width:800px)').matches
const collapsed=ref(narrow()||localStorage.getItem('ta.compact')==='1')
function navigate(name:string){
 if(narrow())collapsed.value=true
 emit('go',name)
}
const main=ref<HTMLElement>()
watch(collapsed,v=>!narrow()&&localStorage.setItem('ta.compact',v?'1':'0'))
watch(()=>props.page,()=>main.value?.scrollTo(0,0))
</script>
<template>
<div class="shell" :class="{compact:collapsed}">
 <aside>
  <div class="brand"><svg width="31" height="34" viewBox="0 0 34 36" aria-hidden="true"><path fill="#a4caff" d="M17 0 34 9 17 18 0 9Z"/><path fill="#557aff" d="M0 13 15 21V36L0 28Z"/><path fill="#987aff" d="M34 13 19 21V36L34 28Z"/></svg><span>TrustAgent</span></div>
  <nav><button v-for="n in nav" :key="n" :aria-label="n" :title="n" :disabled="busy" :aria-current="active===n?'page':undefined" @click="navigate(n)"><component :is="icons[n]||Menu"/><span>{{n}}</span></button></nav>
  <a href="/health" target="_blank" title="服务检查"><Monitor/><span>服务检查 ↗</span></a>
 </aside>
 <div class="body">
  <header class="top">
    <button class="link" :aria-label="collapsed?'展开菜单':'收起菜单'" :aria-expanded="!collapsed" @click="collapsed=!collapsed"><component :is="collapsed?Expand:Fold"/></button>
    <div class="crumb"><span v-for="(item,index) in trail" :key="index"><button class="link" :disabled="busy" @click="$emit('ancestor',index)">{{item.name}}</button> / </span><b>{{page}}</b></div>
    <div class="identity" :title="'账户编号：'+user.user_id"><b>{{role||'当前用户'}}</b><small>{{organizationName(user)}}</small></div>
    <button class="lite" :disabled="busy" @click="$emit('logout')">退出</button>
  </header>
  <div v-if="sample" class="warning">开发样例 · 仅用于交互测试，数据未上链，刷新后重置　<a href="/">正式入口</a></div>
  <main ref="main" class="workspace">
    <button v-if="trail.length" class="link" :disabled="busy" @click="$emit('back')">← 返回{{trail.at(-1)?.name}}</button>
    <slot/>
  </main>
 </div>
</div>
</template>
