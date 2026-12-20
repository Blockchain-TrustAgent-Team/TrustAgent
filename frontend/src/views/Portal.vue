<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { api, list, sample, segment, token, clearSession, type Row } from '../api/client'
import Task from './Task.vue'
import Review from './Review.vue'
import AgentManager from './AgentManager.vue'
import Shell from './Shell.vue'
import Status from './Status.vue'
import CodeId from './CodeId.vue'
import {label,short,time} from '../display'
import './portal.css'
const overview=ref<Row>({})
const search=ref('')
const market=computed(()=>rows.value.filter(a=>[a.name,a.description,...(a.capabilities||[]).map((c:string)=>label('capability',c)),...(a.capabilities||[])].join(' ').toLowerCase().includes(search.value.toLowerCase())))
const block=ref<Row>(),height=ref('')
async function lookupBlock(){
 block.value=undefined
 block.value=await api('/blockchain/blocks/'+segment(height.value))
}
const history=ref<Record<string,Row[]>>({})
async function lookupHistory(id:string){
 history.value[id]=await list('/agents/'+segment(id)+'/history')
}

const dev = import.meta.env.DEV
const username = ref(''), password = ref('')
const user = ref<Row>(), page = ref(''), selected = ref('')
const busy = ref(false), error = ref(''), notice = ref('')
const rows = ref<Row[]>([]), wallet = ref<Row>({}), escrow = ref<Row[]>([])
const roles:Record<string,string> = {CLIENT:'需求方',PROVIDER:'服务提供方',SUPERVISOR:'联盟监督员'}
const home = computed(()=>user.value?.role==='PROVIDER'?'我的智能体':user.value?.role==='SUPERVISOR'?'验收中心':user.value?.role==='CLIENT'?'我的任务':'工作台')
const menus:Record<string,string[]>={
 CLIENT:['工作台','智能体市场','我的任务','验收中心','积分钱包','交易查询'],
 PROVIDER:['工作台','智能体市场','我的智能体','积分钱包','交易查询'],
 SUPERVISOR:['工作台','验收中心','交易查询']
}
const nav=computed(()=>menus[user.value?.role]||['工作台'])
const count=(status:string)=>rows.value.filter(r=>r.status===status).length
const ownAgents=async()=>(await list('/agents')).filter(a=>a.org_id&&a.org_id===user.value?.org_id)
const transaction = ref<Row>(), tx = ref('')
const title = ref(''), description = ref(''), requirements = ref('')
const files = ref<File[]>([])
let uploaded = new WeakMap<File,string>()
const lines = (s:string)=>s.split('\n').map(x=>x.trim()).filter(Boolean)

async function run(fn:()=>Promise<void>) {
  if(busy.value)return
  busy.value=true
  error.value=notice.value=''
  try {await fn()} catch(e){error.value=(e as Error).message}
  finally {busy.value=false}
}
const trail=ref<{name:string,id:string}[]>([])

const activeSection=computed(()=>trail.value[0]?.name || page.value)
function back(){
  return run(async()=>{
    const target=trail.value.pop()
    if(target)await open(target.name,target.id)
  })
}
function reset(){
  trail.value=[]
  uploaded=new WeakMap()
  user.value=undefined
  page.value=selected.value=title.value=description.value=requirements.value=tx.value=''
  files.value=[]
  rows.value=[]
  transaction.value=undefined
}
watch(token,v=>{if(!v&&!sample) reset()})
async function login(){
  const result = await api('/auth/login',{username:username.value,password:password.value})
  password.value=''
  if(!sample){
    const jwt=result.access_token||result.token
    if(!jwt)throw Error('登录响应缺少访问令牌')
    sessionStorage.setItem('jwt',jwt)
    token.value=jwt
  }
  await identify()
}
async function identify(){
  user.value=await api('/auth/me')
  await open(home.value)
}
if(token.value&&!sample)run(identify)
async function logout(){
  try{await api('/auth/logout',{})}finally{if(!sample)clearSession();reset()}
}
async function open(name:string,id=''){
  history.value={}
  height.value=''
  block.value=undefined
  search.value=''
  selected.value=id
  page.value=name
  rows.value=[]
  transaction.value=undefined
  if(name==='工作台'){
    wallet.value={}
    overview.value={}
    const role=user.value?.role
    const jobs=[api('/blockchain/overview').then(r=>overview.value=r)]
    if(role==='CLIENT'||role==='PROVIDER')jobs.push(api('/wallet').then(r=>wallet.value=r))
    if(role==='CLIENT')jobs.push(list('/tasks').then(r=>rows.value=r))
    if(role==='PROVIDER')jobs.push(ownAgents().then(r=>rows.value=r))
    if(role==='SUPERVISOR')jobs.push(list('/reviews').then(r=>rows.value=r))
    const failed=(await Promise.allSettled(jobs)).filter(x=>x.status==='rejected')
    if(failed.length)throw Error(failed.map(x=>x.reason.message).join(' · '))
  }
  if(name==='智能体市场')rows.value=await list('/agents')
  if(name==='我的任务')rows.value=await list('/tasks')
  if(name==='验收中心')rows.value=(await list('/reviews')).sort((a,b)=>Number(b.status==='DISPUTED')-Number(a.status==='DISPUTED'))
  if(name==='我的智能体')rows.value=await ownAgents()
  if(name==='积分钱包'){
    wallet.value={}
    escrow.value=[]
    wallet.value=await api('/wallet')
    rows.value=await list('/wallet/transactions')
    escrow.value=await list('/wallet/escrows')
  }
  if(name==='交易查询'&&id){tx.value=id;await query()}
}
const go=(name:string,id='')=>run(async()=>{
  // 侧栏切换重置层级，只有从业务记录进入的交易查询保留来源。
  if(nav.value.includes(name)&&!id){
    trail.value=[]
  }else if(page.value!==name||selected.value!==id){
    trail.value.push({name:page.value,id:selected.value})
  }

  await open(name,id)
})
async function query(){
  transaction.value=undefined
  transaction.value=await api('/blockchain/transactions/'+segment(tx.value.trim()))
}
async function publish(){
  const input_files=[]
  for(const file of files.value){
    if(file.size>20*1024**2 || !/\.(xlsx|csv)$/i.test(file.name))throw Error('请选择 20 MB 以内的 CSV 或 XLSX 文件')
    if(!uploaded.has(file)){
      const form=new FormData()
      form.append('file',file)
      const result=await api('/files',form)
      if(!result.file_id)throw Error('上传未返回文件编号')
      uploaded.set(file,result.file_id)
    }
    input_files.push({file_id:uploaded.get(file)})
  }
  const result=await api('/tasks',{title:title.value,description:description.value,requirements:lines(requirements.value),task_type:'DATA_ANALYSIS',input_files})
  if(!result.task_id)throw Error('未收到任务编号')
  title.value=description.value=requirements.value=''
  files.value=[]

  await open('任务详情',result.task_id)
}
function agentSaved(action:string){
  run(async()=>{
    notice.value=sample?'样例'+action+'已保存':action+'申请已提交，生效状态以签名交易确认结果为准'
    await open('我的智能体')
  })
}
</script>
<template>
<div class="portal">
<header v-if="!user" class="bar"><strong><svg width="34" height="36" viewBox="0 0 34 36" aria-hidden="true"><path fill="#92bcff" d="M17 0 34 9 17 18 0 9Z"/><path fill="#557aff" d="M0 13 15 21V36L0 28Z"/><path fill="#946cff" d="M34 13 19 21V36L34 28Z"/></svg> TrustAgent</strong>
<a href="/health">服务检查 ↗</a>
</header>
<div v-if="sample&&!user" class="warning">本地样例 · 数据仅在本页生效，不调用真实服务或区块链　<a href="/">返回正式入口</a></div>
<main v-if="!user" class="login">
<section class="hero">
  <small>联盟链 · 多智能体协作平台</small>
  <h1>让每一步协作<br><em>都有据可查</em></h1>
  <p>发布分析任务，核对智能体报价，追踪交付与积分结算。</p>
  <svg class="network" viewBox="0 0 560 260" role="img" aria-label="四个组织通过联盟链协作的示意图">
    <defs>
      <pattern id="mesh" width="64" height="32" patternUnits="userSpaceOnUse">
        <path d="M0 0L64 32M64 0L0 32" stroke="#789dff" opacity=".2"/>
      </pattern>
      <radialGradient id="fade"><stop stop-color="white"/><stop offset="1" stop-color="white" stop-opacity="0"/></radialGradient>
      <mask id="edge"><ellipse cx="280" cy="144" rx="280" ry="125" fill="url(#fade)"/></mask>
      <linearGradient id="glass" x2="1" y2=".65">
        <stop stop-color="#75d4ff"/><stop offset=".5" stop-color="#305aff"/><stop offset="1" stop-color="#9f69ff"/>
      </linearGradient>
      <g id="slab" stroke-linejoin="round">
        <path d="M-80 0V16L0 56 80 16V0" fill="#233ed5" stroke="#889dff"/>
        <path d="M0 40V56L80 16V0" fill="#6339ce"/>
        <path d="M-80 0 0-40 80 0 0 40Z" fill="url(#glass)" stroke="#b0ddff" stroke-width="1.5"/>
        <path d="M-60 0 0-30 60 0 0 30Z" fill="none" stroke="white" opacity=".5"/>
      </g>
    </defs>
    <rect width="560" height="260" fill="url(#mesh)" mask="url(#edge)"/>
    <g fill="none" stroke="url(#glass)" stroke-width="2">
      <path d="M106 78 430 240M454 78 130 240M54 178 280 65 506 178" stroke-dasharray="5 5"/>
      <path d="M106 78 54 104 200 177 280 137 360 177 506 104 454 78"/>
    </g>
    <g v-for="([x,y],i) in [[106,78],[54,178],[454,78],[506,178]]" :key="i" :transform="'translate('+x+' '+y+')'">
      <use href="#slab" transform="scale(.37)"/>
      <circle r="4" fill="white"/>
      <text y="-26" text-anchor="middle" fill="#b7caff" font-size="13" font-family="monospace">ORG 0{{i+1}}</text>
    </g>
    <g class="core">
      <use v-for="y in [150,119,88]" :key="y" href="#slab" x="280" :y="y"/>
      <path d="M260 87 276 95 302 82" fill="none" stroke="white" stroke-width="5"/>
    </g>
  </svg>
</section><form class="panel" @submit.prevent="run(login)"><h2>{{sample?'选择样例身份':'登录工作台'}}</h2>
<template v-if="sample"><button v-for="(label,role) in roles" :key="role" :disabled="busy" @click="username=String(role)">{{label}}</button></template>
<template v-else>
<label>用户名<input v-model.trim="username" autocomplete="username" required placeholder="请输入用户名"></label>
<label>密码<input v-model="password" required type="password" autocomplete="current-password" placeholder="请输入密码"></label>
<button :disabled="busy">{{busy?'正在连接…':'登录 →'}}</button>
<a v-if="dev" href="/?sample">体验本地样例 →</a></template>
<div role="alert">{{error}}</div></form>
</main>
<Shell v-else :user="user" :role="roles[user.role]" :nav="nav" :page="page" :active="activeSection" :busy="busy" :trail="trail" @go="go" @back="back" @logout="run(logout)">
<div class="row"><h1>{{page}}</h1><button v-if="page==='我的任务'&&user.role==='CLIENT'" :disabled="busy" @click="go('发布任务')">＋ 发布任务</button>
<button v-else-if="nav.includes(page)" class="lite" :disabled="busy" @click="run(()=>open(page,selected))">刷新</button></div>
<p role="alert" v-if="error">{{error}}</p><p v-if="busy||notice">{{busy?'正在处理…':notice}}</p>
<template v-if="page==='工作台'">
 <div class="grid">
  <template v-if="user.role==='CLIENT'">
   <div class="panel">可用积分<h1>{{wallet.available_balance??'—'}}</h1>冻结积分　{{wallet.frozen_balance??'—'}}</div>
   <div class="panel">我的任务<h1>{{rows.length}}</h1>待确认报价 {{count('QUOTED')}}　验收中 {{count('REVIEWING')}}</div>
  </template>
  <template v-if="user.role==='PROVIDER'">
   <div class="panel">本组织智能体<h1>{{rows.length}}</h1>可接单 {{count('AVAILABLE')}}　忙碌 {{count('BUSY')}}</div>
   <div class="panel">组织可用积分<h1>{{wallet.available_balance??'—'}}</h1><button class="link" @click="go('积分钱包')">查看收益流水 →</button></div>
  </template>
  <template v-if="user.role==='SUPERVISOR'">
   <div class="panel">待处理争议<h1>{{count('DISPUTED')}}</h1><button class="link" @click="go('验收中心')">进入验收中心 →</button></div>
   <div class="panel">已结束验收<h1>{{count('APPROVED')+count('REJECTED')}}</h1>通过 {{count('APPROVED')}}　未通过 {{count('REJECTED')}}</div>
  </template>
  <div class="panel">联盟链区块高度<h1>{{overview.block_height??overview.height??'—'}}</h1>{{overview.channel_name||overview.channel||'暂无通道信息'}}</div>
 </div>
 <section v-if="!busy&&!error" class="panel">
  <div class="row"><h2>{{user.role==='SUPERVISOR'?'待监督的验收':home}}</h2><button class="lite" @click="go(home)">查看全部</button></div>
  <article v-for="r in rows.filter(x=>user?.role!=='SUPERVISOR'||x.status==='DISPUTED').slice(0,5)" :key="r.agent_id||r.review_id||r.task_id" class="row">
   <b>{{r.name||r.title||r.task_title||'成果验收'}}</b>
   <span v-if="user.role==='PROVIDER'">{{r.price}} 积分</span>
   <Status :kind="user.role==='PROVIDER'?'agent':user.role==='SUPERVISOR'?'review':'task'" :value="r.status"/>
  </article>
  <p v-if="user.role==='SUPERVISOR'?!count('DISPUTED'):!rows.length">暂无记录</p>
 </section>
</template>
<template v-else-if="page==='智能体市场'">
<input v-model.trim="search" placeholder="按名称或能力筛选" aria-label="查找智能体">
<p v-if="rows.length&&!market.length">没有符合条件的智能体</p><div class="grid"><section class="panel" v-for="a in market" :key="a.agent_id">
<div class="row"><h2>{{a.name}}</h2><Status kind="agent" :value="a.status"/></div><p>{{a.description}}</p>{{a.org_name||a.org_id}} · {{a.price}} 积分
<details><summary>服务详情</summary><CodeId :value="a.agent_id" title="智能体"/><p>{{a.capabilities?.map((c:string)=>label('capability',c)).join('、')}}</p>{{a.supported_inputs?.join('、')}} {{a.supported_outputs?.join('、')}}</details>
<button class="link" :disabled="busy" @click="run(()=>lookupHistory(a.agent_id))">查看服务历史</button>
<template v-if="history[a.agent_id]"><p v-if="!history[a.agent_id].length">暂无服务记录</p>
<article v-for="h in history[a.agent_id]" :key="h.subtask_id">{{h.name||h.subtask_name||'服务记录'}} · {{time(h.completed_at)}} <Status kind="step" :value="h.status"/></article></template></section></div>
</template>
<Task @reviews="go('验收中心')" :key="selected" v-else-if="page==='任务详情'" :id="selected" :user="user" @trace="go('交易查询',$event)" />
<Review :key="selected" v-else-if="page==='验收详情'" :id="selected" :user="user" @trace="go('交易查询',$event)" />
<form v-else-if="page==='发布任务'" class="panel" @submit.prevent="run(publish)">
<label>任务名称<input required v-model.trim="title" placeholder="例如，季度销售分析"></label>
<label>分析目标<textarea required v-model.trim="description" placeholder="描述数据范围、分析维度和预期用途"/></label>
<label>交付要求 · 每行一项<textarea required v-model.trim="requirements" placeholder="例如，按月汇总销售额并生成趋势图"/></label>
<label>销售明细 · CSV / XLSX，单个文件不超过 20 MB<input type="file" multiple accept=".csv,.xlsx" @change="files=Array.from(($event.target as HTMLInputElement).files||[])"></label>
<p>{{files.map(f=>f.name).join('、')}}</p>
<button :disabled="busy">提交任务</button></form>
<AgentManager v-else-if="page==='我的智能体'&&user.role==='PROVIDER'" :org="user.org_id" :agents="rows" :busy="busy" @saved="agentSaved"/>
<template v-else-if="page==='积分钱包'">
<div class="grid"><section class="panel">可用积分<h1>{{wallet.available_balance??'—'}}</h1></section><section class="panel">冻结积分<h1>{{wallet.frozen_balance??'—'}}</h1></section></div>
<h2>订单托管</h2><p v-if="!escrow.length&&!busy&&!error">暂无托管记录</p><article v-for="a in escrow" :key="a.order_id" class="panel row"><CodeId :value="a.order_id" title="订单"/> <b>{{a.escrow_amount}} 积分</b><Status kind="order" :value="a.status"/></article>
<h2>积分流水</h2><article class="panel row" v-for="r in rows" :key="r.tx_id">{{label('type',r.tx_type||r.type)}} · {{time(r.created_at)}} <b>{{r.amount}} 积分</b><button v-if="r.tx_id" @click="go('交易查询',r.tx_id)">交易详情</button></article></template>
<template v-else-if="page==='交易查询'"><form class="panel" @submit.prevent="run(query)"><label>链上交易编号<input required v-model.trim="tx"></label><button :disabled="busy">查询交易</button></form><section class="panel" v-if="transaction"><div class="row"><CodeId :value="transaction.tx_id||tx" title="交易"/><Status kind="tx" :value="transaction.status||transaction.tx_status"/></div><p>区块高度　{{transaction.block_number??'—'}}　确认时间　{{time(transaction.confirmed_at)}}</p><details><summary>原始交易字段</summary><pre>{{JSON.stringify(transaction,null,2)}}</pre></details></section>
<form v-if="!sample" class="panel" @submit.prevent="run(lookupBlock)">
<label>区块编号<input required inputmode="numeric" pattern="[0-9]+" v-model.trim="height"></label><button :disabled="busy">查询区块</button>
<template v-if="block"><p>区块 {{block.number??block.block_number??height}}　交易数 {{block.transaction_count??block.transactions?.length??'—'}}</p>
<details><summary>原始区块字段</summary><pre>{{JSON.stringify(block,null,2)}}</pre></details></template></form>
</template>
<template v-else><button class="panel row entry" v-for="r in rows" :key="page==='验收中心'?r.review_id:r.task_id" @click="page==='验收中心'?go('验收详情',r.review_id):go('任务详情',r.task_id)">
<span><b>{{r.title||r.task_title||(page==='验收中心'?'成果验收':'分析任务')}}</b><small>{{short(r.task_id||r.order_id)}} · {{r.round?'第 '+r.round+' 轮':time(r.created_at)}}</small></span><Status :kind="page==='验收中心'?'review':'task'" :value="r.status"/></button></template>
<p v-if="nav.includes(page)&&!['交易查询','工作台'].includes(page)&&!busy&&!error&&!rows.length">暂无记录</p>
</Shell></div></template>



