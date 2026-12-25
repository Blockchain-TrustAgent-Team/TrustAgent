<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { api, list, sample, segment, token, clearSession, type Row } from '../api/client'
import Task from './Task.vue'
import Review from './Review.vue'
import AgentManager from './AgentManager.vue'
import Shell from './Shell.vue'
import Status from './Status.vue'
import CodeId from './CodeId.vue'
import TransactionDetails from './TransactionDetails.vue'
import {label,time,transactionStatus,transactionTitle,transactionExplanation,walletExplanation,walletChanges} from '../display'
import {loadOrganizations,clearOrganizations,organizationName} from '../organizations'
import './portal.css'
const overview=ref<Row>({})
const search=ref('')
const market=computed(()=>rows.value.filter(a=>a.status!=='RETIRED').filter(a=>[a.name,a.description,...(a.capabilities||[]).map((c:string)=>label('capability',c)),...(a.capabilities||[])].join(' ').toLowerCase().includes(search.value.toLowerCase())))
const block=ref<Row>(),height=ref('')
async function lookupBlock(){
 block.value=undefined
 block.value=await api('/blockchain/blocks/'+segment(height.value))
}
const history=ref<Record<string,Row>>({})
async function lookupHistory(id:string){
 history.value[id]=await api('/agents/'+segment(id)+'/history')
}

const dev = import.meta.env.DEV
const username = ref(''), password = ref('')
const user = ref<Row>(), page = ref(''), selected = ref('')
const busy = ref(false), error = ref(''), notice = ref('')
const rows = ref<Row[]>([]), wallet = ref<Row>({}), escrow = ref<Row[]>([])
const roles:Record<string,string> = {CLIENT:'买家',PROVIDER:'服务方',SUPERVISOR:'监督员'}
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
const walletTasks=ref<Row[]>([])
const walletTask=(id:string)=>walletTasks.value.find(t=>t.order_id===id)
const queryPageKey=ref(0)
const transactionDialog=ref<HTMLDialogElement>(),detailId=ref('')
function inspectTransaction(id:string){
  detailId.value=id
  transactionDialog.value?.showModal()
}
function closeTransaction(){
  transactionDialog.value?.close()
  detailId.value=''
}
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
function ancestor(index:number){
 return run(async()=>{
  const target=trail.value[index]
  if(!target)return
  trail.value=trail.value.slice(0,index)
  await open(target.name,target.id)
 })
}
function reset(){
  closeTransaction()
  clearOrganizations()
  walletTasks.value=[]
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
  try{await loadOrganizations()}catch{notice.value='组织名称暂未加载，请稍后刷新页面。'}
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
  if(name==='验收中心'){
    const reviews=await list('/reviews')
    rows.value=await Promise.all(reviews.map(async r=>{
      try{
        const context=await api('/reviews/'+segment(r.review_id)+'/context')
        return {...r,task_title:context.task.title,task_id:context.task.task_id}
      }catch{return r}
    }))
    rows.value.sort((a,b)=>Number(b.status==='DISPUTED')-Number(a.status==='DISPUTED'))
  }
  if(name==='我的智能体')rows.value=await ownAgents()
  if(name==='积分钱包'){
    walletTasks.value=[]
    wallet.value={}
    escrow.value=[]
    wallet.value=await api('/wallet')
    rows.value=await list('/wallet/transactions')
    escrow.value=await list('/wallet/escrows')
    if(user.value?.role==='CLIENT')walletTasks.value=await list('/tasks')
  }
  if(name==='交易查询'){
    queryPageKey.value++
    tx.value=id
    if(id)await query()
  }
}
const go=(name:string,id='')=>run(async()=>{
  // 业务凭证在弹窗中查看，保留任务标签、验收输入及原页面滚动位置。
  if(name==='交易查询'&&id){inspectTransaction(id);return}
  // 侧栏切换重置层级。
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
  if(files.value.length!==1)throw Error('当前每个任务请选择一份 CSV 或 XLSX 销售表')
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
    notice.value=action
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
<Shell v-else :user="user" :role="roles[user.role]" :nav="nav" :page="page" :active="activeSection" :busy="busy" :trail="trail" @go="go" @back="back" @ancestor="ancestor" @logout="run(logout)">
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
   <button class="lite" @click="user.role==='PROVIDER'?go('我的智能体'):user.role==='SUPERVISOR'?go('验收详情',r.review_id):go('任务详情',r.task_id)">{{user.role==='PROVIDER'?'管理服务':user.role==='SUPERVISOR'?'处理验收':'查看任务'}}</button>
  </article>
  <p v-if="user.role==='SUPERVISOR'?!count('DISPUTED'):!rows.length">暂无记录</p>
 </section>
</template>
<template v-else-if="page==='智能体市场'">
<input v-model.trim="search" placeholder="按名称或能力筛选" aria-label="查找智能体">
<p v-if="rows.length&&!market.length">没有符合条件的智能体</p><div class="grid"><section class="panel" v-for="a in market" :key="a.agent_id">
<div class="row"><h2>{{a.name}}</h2><Status kind="agent" :value="a.status"/></div><p>{{a.description}}</p><p>服务提供方：{{organizationName(a)}}</p><b>{{a.price}} 积分 / 次</b>
<p>服务能力：{{a.capabilities?.map((c:string)=>label('capability',c)).join('、')}}</p>
<details><summary>查看服务编号与接入信息</summary><CodeId :value="a.agent_id" title="智能体编号"/><p v-if="a.service_key">服务标识：{{a.service_key}}</p></details>
<button class="link" :disabled="busy" @click="run(()=>lookupHistory(a.agent_id))">查看服务历史</button>
<template v-if="history[a.agent_id]"><p>已结束订单中的服务任务：{{history[a.agent_id].completed_count??0}} 次，其中成功交付 {{history[a.agent_id].success_count??0}} 次。</p><small>同一子任务的重试、免费重做不重复计数。</small></template></section></div>
</template>
<Task @reviews="go('验收中心')" :key="selected" v-else-if="page==='任务详情'" :id="selected" :user="user" @trace="go('交易查询',$event)" />
<Review :key="selected" v-else-if="page==='验收详情'" :id="selected" :user="user" @trace="go('交易查询',$event)" />
<form v-else-if="page==='发布任务'" class="panel" @submit.prevent="run(publish)">
<p>当前支持销售表格的清洗、统计、图表、经营建议和 PDF 报告。提交后生成方案，确认报价前不收费。</p>
<label>任务名称<input required v-model.trim="title" placeholder="例如，季度销售分析"></label>
<label>分析目标<textarea required v-model.trim="description" placeholder="描述数据范围、分析维度和预期用途"/></label>
<small>说明想解决什么问题；不需要的服务也可以直接写明。</small>
<label>交付要求 · 每行一项<textarea required v-model.trim="requirements" placeholder="例如，按月汇总销售额并生成趋势图"/></label>
<small>列出需要的文件和可检查的要求，供规划和验收使用。</small>
<label>销售明细 · 一份 CSV / XLSX，不超过 20 MB<input type="file" accept=".csv,.xlsx" @change="files=Array.from(($event.target as HTMLInputElement).files||[])"></label>
<p>{{files.map(f=>f.name).join('、')}}</p>
<button :disabled="busy">提交任务</button></form>
<AgentManager v-else-if="page==='我的智能体'&&user.role==='PROVIDER'" :org="user.org_id" :agents="rows" :busy="busy" @saved="agentSaved"/>
<template v-else-if="page==='积分钱包'">
<div class="grid"><section class="panel">{{user.role==='PROVIDER'?'组织可用积分':'可用积分'}}<h1>{{wallet.available_balance??'—'}}</h1></section><section v-if="user.role==='CLIENT'" class="panel">冻结积分<h1>{{wallet.frozen_balance??'—'}}</h1></section></div>
<p>{{user.role==='PROVIDER'?'这是本组织的收益账户，验收通过后收到服务收入。':'可用积分可用于新订单；冻结积分正在托管，结算时从冻结积分支付，不会再次扣款。'}}</p>
<template v-if="user.role==='CLIENT'"><h2>正在托管的订单</h2><p v-if="!escrow.length&&!busy&&!error">当前没有尚未释放的订单托管。</p><article v-for="a in escrow" :key="a.order_id" class="panel row"><div><b>{{walletTask(a.order_id)?.title||'订单托管'}}</b><details><summary>查看订单编号</summary><CodeId :value="a.order_id" title="订单编号"/></details></div><b>{{a.escrow_amount}} 积分</b><Status kind="order" :value="a.status"/><button v-if="walletTask(a.order_id)" class="lite" @click="go('任务详情',walletTask(a.order_id)!.task_id)">查看任务</button></article></template>
<h2>积分流水</h2><p>按入账时间从新到旧显示，最新记录在最上方。</p><p v-if="!rows.length&&!busy&&!error">暂无已确认的积分流水。</p><article class="panel row" v-for="r in rows" :key="r.id||r.tx_id"><div class="record-copy"><b>{{label('type',r.type||r.tx_type)}}<template v-if="walletTask(r.order_id)"> · {{walletTask(r.order_id)!.title}}</template></b><small>{{walletExplanation(r.type||r.tx_type)}}</small><small>{{time(r.created_at)}}</small><details><summary>查看关联订单编号</summary><CodeId :value="r.order_id" title="订单编号"/></details></div><div class="wallet-changes"><b v-for="change in walletChanges(r.type||r.tx_type,r.amount)" :key="change.account" :class="change.tone">{{change.text}}</b></div><button v-if="r.tx_id" @click="go('交易查询',r.tx_id)">查看链上凭证</button></article></template>
<template v-else-if="page==='交易查询'">
<p>查看一笔操作是否已被区块链确认。交易编号是这笔操作的唯一凭证，通常从订单或积分流水直接进入即可。</p>
<details :key="'query-'+queryPageKey" class="panel" :open="!transaction"><summary>按交易编号查询</summary>
<form @submit.prevent="run(query)"><label>链上交易编号<input required v-model.trim="tx"></label><button :disabled="busy">查询交易</button></form></details>
<section class="panel" v-if="transaction">
<div class="row"><h2>{{transactionTitle(transaction)}}</h2><Status kind="tx" :value="transactionStatus(transaction)"/></div>
<p>{{transactionExplanation(transaction)}}</p>
<p v-if="transactionStatus(transaction)==='VALID'">这笔交易已通过链上验证。</p>
<p v-else-if="transactionStatus(transaction)==='INVALID'">这笔交易未通过链上验证，不能据此认定业务操作成功。</p>
<p v-else>链上确认结果尚未明确，请稍后刷新核验。</p>
<p v-if="transaction.block_number!==undefined&&transaction.block_number!==null">所在区块：第 {{transaction.block_number}} 块</p>
<p v-if="transaction.confirmed_at">确认时间：{{time(transaction.confirmed_at)}}</p>
<details><summary>查看链上凭证与原始字段</summary><CodeId :value="transaction.tx_id||tx" title="交易编号"/><pre>{{JSON.stringify(transaction,null,2)}}</pre></details>
</section>
<details v-if="!sample" :key="'block-'+queryPageKey" class="panel"><summary>查询区块（高级）</summary>
<p>区块用于按顺序保存链上交易。日常查看订单时无需手动查询。</p>
<form @submit.prevent="run(lookupBlock)">
<label>区块编号<input required inputmode="numeric" pattern="[0-9]+" v-model.trim="height"></label><button :disabled="busy">查询区块</button>
<template v-if="block"><p>区块 {{block.number??block.block_number??height}}　交易数 {{block.transaction_count??block.transactions?.length??'—'}}</p>
<details><summary>原始区块字段</summary><pre>{{JSON.stringify(block,null,2)}}</pre></details></template></form></details>
</template>
<template v-else><button class="panel row entry" v-for="r in rows" :key="page==='验收中心'?r.review_id:r.task_id" @click="page==='验收中心'?go('验收详情',r.review_id):go('任务详情',r.task_id)">
<span><b>{{r.title||r.task_title||(page==='验收中心'?'任务名称暂不可用':'分析任务')}}</b><small>{{r.round?'第 '+r.round+' 轮验收 · ':''}}{{r.created_at?time(r.created_at):'点击查看详情'}}</small></span><Status :kind="page==='验收中心'?'review':'task'" :value="r.status"/></button></template>
<p v-if="nav.includes(page)&&!['交易查询','工作台'].includes(page)&&!busy&&!error&&!rows.length">暂无记录</p>
</Shell>
<dialog ref="transactionDialog" class="escrow transaction-dialog" aria-labelledby="transaction-dialog-title" @close="detailId=''">
<div class="row"><h2 id="transaction-dialog-title">交易详情</h2><button class="lite" type="button" @click="closeTransaction">关闭</button></div>
<p>关闭后继续查看当前页面。</p>
<TransactionDetails v-if="detailId" :id="detailId"/>
</dialog>
</div></template>



