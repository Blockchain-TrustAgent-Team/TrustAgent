<script setup lang="ts">
import {ref,onMounted,onUnmounted,computed} from 'vue'
import {api,list,segment,sample,type Row} from '../api/client'
import CodeId from './CodeId.vue'
import Status from './Status.vue'
import Artifact from './Artifact.vue'
import Workflow from './Workflow.vue'
import {time,artifactKey,matchArtifact,revising,unresolved,label,transactionTitle,transactionStatus,transactionExplanation,executionTiming} from '../display'
import {organizationName} from '../organizations'
import Review from './Review.vue'
import RequirementsReview from './RequirementsReview.vue'
import {attachmentAccept,uploadInputs} from '../uploads'
const props=defineProps<{id:string,user:Row}>()
defineEmits<{trace:[id:string],reviews:[]}>()
const base='/tasks/'+segment(props.id)
const task=ref<Row>({}), plan=ref<Row>(), order=ref<Row>(), settlement=ref<Row>()
const artifacts=ref<Row[]>([]), logs=ref<Row[]>([]), steps=ref<Row[]>([]), trace=ref<Row[]>([])
const agents=ref<Row[]>([])
let catalogLoaded=false
const error=ref(''), notice=ref(''), busy=ref(false), editing=ref(false)
const description=ref(''),requirements=ref(''),reason=ref('')
const revision=ref(0)
const keptInputs=ref<Row[]>([]), newInputs=ref<File[]>([])
const inputUploads=new WeakMap<File,string>()
const buyer=computed(()=>props.user.role==='CLIENT'&&props.user.user_id&&props.user.user_id===task.value.user_id)
const editable=computed(()=>buyer.value&&['DRAFT','QUOTED'].includes(task.value.status))
const pendingKey='order:'+props.user.user_id+':'+props.id
const pending=ref(sample?'':sessionStorage.getItem(pendingKey)||'')
const valid=computed(()=>{
  const p=plan.value
  return p && p.plan_hash && p.plan_id && p.subtasks?.length && p.subtasks.every((s:Row)=>s.accepted===true&&Number.isSafeInteger(s.price)&&s.price>=0)
    && p.total_amount>0 && p.subtasks.reduce((n:number,s:Row)=>n+s.price,0)===p.total_amount
})
let seq=0, stopped=false, socket:WebSocket|undefined, timer:number
const seen=new Set<string>()
function append(e:Row){
  if(e.task_id!==props.id||e.seq!==seq+1)return
  seq=e.seq
  if(!seen.has(e.event_id)){seen.add(e.event_id);logs.value.push(e)}
}
async function refresh(){
  const t=await api(base)
  if(stopped)return
  task.value=t
  if(!['CONFIRMING','QUOTED'].includes(t.status))notice.value=''
  if(t.status!=='QUOTED')plan.value=undefined
  if(t.status==='QUOTED'){
    try{
      const offers=await list(base+'/plans')
      plan.value=offers.find(p=>p.task_revision===t.revision&&p.status==='QUOTED')
    }catch(e){plan.value=undefined;throw e}
  }
  if(['PLANNING','CANCELLED'].includes(t.status)){
    pending.value=''
    if(!sample)sessionStorage.removeItem(pendingKey)
  }
  const oid=t.order_id||pending.value
  const requests:Promise<void>[]=[
    list(base+'/logs?after_seq='+seq).then(items=>items.sort((a,b)=>a.seq-b.seq).forEach(append))
  ]
  if(!catalogLoaded)requests.push(list('/agents').then(rows=>{agents.value=rows;catalogLoaded=true}))
  if(!oid){
    order.value=undefined
    settlement.value=undefined
    locked.value=undefined
    plans.value=[]
  }
  if(['DRAFT','QUOTED','PLANNING','CANCELLED'].includes(t.status)){
    artifacts.value=[]
    steps.value=[]
    trace.value=[]
  }
  if(oid&&order.value?.order_id!==oid){order.value=undefined;locked.value=undefined;settlement.value=undefined}
  if(oid)requests.push((async()=>{
    const path='/orders/'+segment(oid)
    const o=await api(path).catch(e=>{order.value=undefined;settlement.value=undefined;throw e})
    if(o.task_id&&o.task_id!==props.id)throw Error('订单与任务不匹配')
    order.value=o
    if(o.status!=='SETTLED')settlement.value=undefined
    if(order.value?.status==='SETTLED')settlement.value=await api(path+'/settlement')
  })())
  if(!['DRAFT','PLANNING','QUOTED','CANCELLED','CONFIRMING'].includes(t.status)){
    requests.push(list(base+'/artifacts').then(r=>{artifacts.value=r}),list(base+'/subtasks').then(r=>{steps.value=r}),list(base+'/trace').then(r=>{trace.value=r}))
  }
  if(oid&&!locked.value)requests.push(list(base+'/plans').then(rows=>{
    plans.value=rows
  }))
  const results=await Promise.allSettled(requests)
  if(!locked.value&&order.value)locked.value=plans.value.find(p=>order.value?.plan_id?p.plan_id===order.value.plan_id:p.status==='CONFIRMED')
  const rid=t.current_review_id||t.review_id||order.value?.current_review_id||order.value?.review_id
  if(!rid||current.value?.review_id!==rid)current.value=undefined
  if(rid){
    try{current.value=await api('/reviews/'+segment(rid))}
    catch(e){current.value=undefined;error.value=(e as Error).message;return}
  }
  error.value=results.flatMap(r=>r.status==='rejected'?[r.reason.message]:[]).join(' · ')
}
async function run(action?:()=>Promise<void>){
  if(busy.value||stopped)return
  busy.value=true
  error.value=''
  try{if(action)await action();await refresh()}
  catch(e){error.value=(e as Error).message}
  finally{busy.value=false}
}
function subscribe(){
  if(sample||stopped)return
  // 浏览器 WebSocket 通过同源会话 Cookie 鉴权，JWT 不放在 URL 中。
  socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/api/v1/ws/tasks/'+segment(props.id))
  socket.onmessage=({data})=>{
    try{const e=JSON.parse(data);append(e.data||e)}finally{void run()}
  }
  socket.onclose=()=>{if(!stopped)void run()}
}
onMounted(()=>{
  void run()
  subscribe()
  timer=window.setInterval(()=>{
    if(document.hidden||editing.value||stopped)return
    if(socket?.readyState===WebSocket.CLOSED)subscribe()
    if(mismatch.value||waiting.value||!['COMPLETED','CANCELLED','REFUNDED'].includes(task.value.status))void run()
  },10000)
})
onUnmounted(()=>{stopped=true;clearInterval(timer);socket?.close()})
function edit(){
  description.value=task.value.description
  requirements.value=task.value.requirements.join('\n')
  revision.value=task.value.revision
  keptInputs.value=[...(task.value.input_files||[])]
  newInputs.value=[]
  editing.value=true
}
async function save(){
  if(keptInputs.value.length+newInputs.value.length>10)throw Error('每个任务最多保留 10 份附件')
  const added=await uploadInputs(newInputs.value,inputUploads)
  await api(base,{revision:revision.value,description:description.value,requirements:requirements.value.split('\n').map(s=>s.trim()).filter(Boolean),
    input_files:[...keptInputs.value.map(f=>({file_id:f.file_id})),...added]},'PATCH')
  editing.value=false
}
const escrowDialog=ref<HTMLDialogElement>()
async function accept(){
  const {plan_id,plan_hash,total_amount}=plan.value!
  const dialog=escrowDialog.value!
  dialog.returnValue=''
  dialog.showModal()
  // 等待选择期间保持 busy，避免定时刷新替换正在核对的报价。
  await new Promise<void>(resolve=>dialog.addEventListener('close',()=>resolve(),{once:true}))
  if(stopped||dialog.returnValue!=='confirm')return
  const result=await api(base+'/confirm',{plan_id,plan_hash,total_amount})
  if(!result.order_id)throw Error('订单结果待核实，请刷新')
  pending.value=result.order_id
  if(!sample)sessionStorage.setItem(pendingKey,result.order_id)
  notice.value='已提交托管申请，等待核验'
}
const tab=ref('任务概览')
const plans=ref<Row[]>([]),locked=ref<Row>(),current=ref<Row>()
const redo=computed(()=>revising(task.value,order.value))
const delayed=computed(()=>{
  const w=task.value.revision_wait
  return redo.value&&w&&Date.parse(w.checked_at)-Date.parse(w.since)>=10000
})
const mismatch=computed(()=>{
 const allowed:Record<string,string[]>={RUNNING:['ESCROWED','REVISING'],ESCROWED:['ESCROWED'],REVIEWING:['REVIEWING'],REVISING:['REVISING'],COMPLETED:['SETTLED'],REFUNDED:['REFUNDED']}
 const expected=allowed[task.value.status]
 return expected&&(!expected.includes(order.value?.status)||(redo.value&&['OPEN','DISPUTED'].includes(current.value?.status)))
})
const waiting=computed(()=>unresolved(task.value)||task.value.status==='CONFIRMING'||unresolved(order.value)||unresolved(current.value)||!!(pending.value&&!order.value))
const stage=computed(()=>[['DRAFT','CANCELLED'],['PLANNING','QUOTED'],['CONFIRMING','ESCROWED'],['RUNNING','REVISING'],['REVIEWING'],['COMPLETED','REFUNDED']].findIndex(v=>v.includes(task.value.status)))
const nodes=computed<Row[]>(()=>{
 const base:Row[]=plan.value?.subtasks||locked.value?.subtasks||order.value?.items||[]
 const ids=new Set([...base,...steps.value].map(s=>s.subtask_id))
 return [...ids].map(id=>{
   const candidates=steps.value.filter(s=>s.subtask_id===id).sort((a,b)=>b.round-a.round||b.attempt-a.attempt)
   const node={...base.find(s=>s.subtask_id===id),...candidates[0]}
   const agent=agents.value.find(a=>a.agent_id===node.agent_id)
   return {...node,...executionTiming(node,logs.value),agent_name:agent?.name||node.agent_name}
 })
})
const history=computed(()=>redo.value&&!nodes.value.some(s=>s.round===2))
const transactions=computed(()=>{
 const map=new Map<string,Row>()
 const o=order.value
 for(const [tx_id,name] of [[o?.escrow_tx_id,'托管'],[o?.refund_tx_id,'退款'],[settlement.value?.settlement_tx_id||o?.settlement_tx_id,'结算']]){
   if(tx_id)map.set(tx_id,{tx_id,name})
 }
 for(const t of trace.value)if(t.tx_id)map.set(t.tx_id,{...map.get(t.tx_id),...t})
 return [...map.values()]
})
const files=computed<Row[]>(()=>{
 if(reviewId.value&&!current.value)return []
 if(current.value?.manifest)return current.value.manifest.map((a:Row)=>matchArtifact(a,artifacts.value))
 return artifacts.value
})
const otherFiles=computed(()=>artifacts.value.filter(a=>!files.value.some(f=>artifactKey(a)===artifactKey(f))))
const reviewId=computed(()=>task.value.current_review_id||task.value.review_id||order.value?.current_review_id||order.value?.review_id)
</script>
<template>
<p role="alert" v-if="error">{{error}}</p>
<p v-if="notice||(!task.task_id&&busy)">{{notice||'正在加载任务…'}}</p>
<section class="panel">
<div class="row"><h2>{{task.title||'任务信息'}} <Status kind="task" :value="task.status"/></h2>
<div class="actions"><button class="lite" :disabled="busy" @click="run()">刷新状态</button>
<button v-if="task.status==='REVIEWING'&&reviewId" @click="tab='验收记录'">{{current?.status==='DISPUTED'?'查看监督进度':'前往验收'}}</button><button v-else-if="task.status==='REVIEWING'" @click="$emit('reviews')">前往验收中心</button></div></div>
<p>{{task.description}}</p>
<small>创建于 {{time(task.created_at)}}　需求版本 {{task.revision??'—'}}</small>
<details><summary>查看任务与订单编号</summary><CodeId :value="id" title="任务编号"/> <CodeId :value="order?.order_id||pending" title="订单编号"/></details>
<div class="flow"><span v-for="(name,i) in ['发布','报价','托管','执行','验收','结算']" :key="name"
 :class="{active:stage===i,done:stage>i&&task.status!=='REFUNDED'||task.status==='COMPLETED'&&!mismatch&&!waiting,exception:stage===i&&(redo||waiting||mismatch||['REFUNDED','CANCELLED'].includes(task.status)||current?.status==='DISPUTED')}">{{name}}</span></div>
<p v-if="mismatch" class="warning">任务、订单或验收状态尚未同步，请刷新核验。</p>
<p v-if="waiting" class="warning">交易结果待核验，请勿重复提交。</p>
<p v-if="delayed" class="warning" role="alert">返工启动待核验，{{task.revision_wait.code==='CONFLICT'?'调度状态冲突':'尚未收到执行确认'}}。{{order?.escrow_amount??'订单'}}积分仍在托管，请勿重复提交。系统会自动重试，最近核验于 {{time(task.revision_wait.checked_at)}}。</p>
<p v-else-if="redo" class="warning">当前正在免费重做，托管保留。上一轮验收已关闭，等待新的交付清单。</p>
<p v-else-if="current?.status==='DISPUTED'">验收存在争议，等待人工监督员裁决。</p>
<p v-if="task.status==='REFUNDED'">已退款 · {{label('refund',order?.refund_reason)}}</p>
</section>
<div class="tabs"><button v-for="n in ['任务概览','协作进度','交付成果','验收记录','交易记录']" :key="n" :class="{lite:tab!==n}" @click="tab=n">{{n}}</button></div>
<template v-if="tab==='任务概览'">
<section v-if="order" class="panel">
<div class="row"><h2>订单信息</h2><Status kind="order" :value="order.status"/></div>
<div class="grid"><div class="metric">订单总价<b>{{order.total_amount??'—'}} 积分</b></div><div class="metric">托管积分<b>{{order.escrow_amount??'—'}}</b></div>
<div class="metric">结算结果<b>{{order.status==='SETTLED'?'已结算':order.status==='REFUNDED'?'已退款':'未结算'}}</b></div></div>
<p v-for="d in settlement?.distributions" :key="d.org_id">{{organizationName(d)}} 获得 {{d.amount}} 积分</p>
<button class="link" @click="tab='交易记录'">查看交易记录 →</button>
</section>
<section class="panel"><h2>交付要求</h2><ul><li v-for="s in task.requirements" :key="s">{{s}}</li></ul>
<p v-if="task.planning_reason" class="warning">{{task.planning_reason}}</p>
<h3>任务附件</h3><p v-if="!task.input_files?.length">暂无附件，可通过“修改需求 / 补充附件”添加。</p>
<p v-for="f in task.input_files||[]" :key="f.file_id">{{f.filename}}</p>
<p>{{task.reason||task.rejection_reason}}</p>
<template v-if="editable&&!pending&&!waiting&&!order">
<form v-if="editing" @submit.prevent="run(save)">
<label>任务目标<textarea required v-model.trim="description"/></label><label>交付要求<textarea required v-model.trim="requirements"/></label>
<p v-for="f in keptInputs" :key="f.file_id">{{f.filename}} <button type="button" class="link" @click="keptInputs=keptInputs.filter(x=>x.file_id!==f.file_id)">从本次输入移除</button></p>
<label>补充附件（可选）<input type="file" multiple :accept="attachmentAccept" @change="newInputs=Array.from(($event.target as HTMLInputElement).files||[])"/></label>
<small>合计最多 10 份，每份 16 MiB。保存后原报价失效，需重新规划；已托管任务不能更换输入。</small>
<p>{{newInputs.map(f=>f.name).join('、')}}</p><button :disabled="busy">保存并废止旧方案</button> <button type="button" class="lite" @click="editing=false">取消修改</button></form>
<div v-else class="row"><button class="lite" @click="edit">修改需求 / 补充附件</button><button :disabled="busy" @click="run(()=>api(base+'/plan',{revision:task.revision}))">{{task.status==='QUOTED'?'重新规划':'生成方案'}}</button>
<form class="row" @submit.prevent="run(()=>api(base+'/cancel',{reason}))"><input required v-model.trim="reason" placeholder="取消原因"><button class="lite" :disabled="busy">取消任务</button></form></div></template>
</section>
<section v-if="plan&&!editing" class="panel"><h2>方案报价 · {{plan.total_amount}} 积分</h2>
<RequirementsReview :requirements="plan.requirements"/>
<p v-if="plan.total_amount===0" class="warning">订单总价须大于 0 积分，请调整报价后重新规划。</p>
<article class="row" v-for="s in plan.subtasks" :key="s.subtask_id"><div><b>{{s.name}}</b><small>{{organizationName(s)}} · {{s.accepted?'已接单':s.reason||'未接单'}}</small></div><span>前置步骤：{{s.dependencies?.map((d:string)=>plan?.subtasks.find((x:Row)=>x.subtask_id===d)?.name||d).join('、')||'无'}}</span><b>{{s.price}} 积分</b></article>
<p>AI 评审免费</p><details><summary>查看方案凭证与服务编号</summary><CodeId :value="plan.plan_hash" title="方案摘要"/><div v-for="s in plan.subtasks" :key="s.subtask_id">{{s.name}} <CodeId :value="s.agent_id" title="智能体编号"/></div></details><button v-if="buyer&&!pending&&!waiting&&!order" :disabled="busy||!valid" @click="run(accept)">确认报价并托管</button>
<dialog ref="escrowDialog" class="escrow" aria-labelledby="escrow-title" @click.self="escrowDialog?.close()">
  <form method="dialog">
    <div class="row">
      <h2 id="escrow-title">确认积分托管</h2>
      <button class="lite close" value="cancel" aria-label="关闭">×</button>
    </div>
    <p>{{task.title}} · {{plan.subtasks.length}} 项服务</p>
    <p>同时确认本页列出的交付要求，交付后按这些要求验收。</p>
    <div class="amount row">托管总额 <b>{{plan.total_amount.toLocaleString('zh-CN')}} 积分</b></div>
    <p>确认后将按当前报价提交订单。托管生效后无法自行取消，验收通过后自动结算。</p>
    <small v-if="sample">本地样例，不会扣除真实积分。</small>
    <footer><button class="lite" autofocus value="cancel">取消</button><button value="confirm">确认托管</button></footer>
  </form>
</dialog></section>
</template>
<Workflow v-if="tab==='协作进度'" :delayed="delayed" :nodes="nodes" :logs="logs" :history="history"/>
<section v-if="tab==='交付成果'" class="panel"><h2>{{redo?'历史交付 · 不可用于新一轮验收':current?'本轮交付':'已返回的成果'}}</h2>
<p v-if="!files.length">暂无成果</p>
<Artifact v-for="a in files" :key="artifactKey(a)" :a="a" @trace="$emit('trace',$event)"/>
<details v-if="otherFiles.length"><summary>其他版本与中间成果 · 不属于当前清单</summary>
<Artifact v-for="a in otherFiles" :key="artifactKey(a)" :a="a" @trace="$emit('trace',$event)"/></details>
</section>
<template v-if="tab==='验收记录'">
<Review v-if="reviewId" :key="reviewId" :id="reviewId" :context="[task.status,order?.status,current?.status,current?.votes?.length].join(':')" :user="user" @trace="$emit('trace',$event)" @changed="run()"/>
<p v-else>暂无关联验收记录。<button class="link" @click="$emit('reviews')">前往验收中心</button></p>
</template>
<section class="panel" v-if="tab==='交易记录'">
<h2>订单的链上记录</h2><p>查看托管、交付存证和验收的记录。每笔记录可展开查看编号，也可进入交易详情核验。</p>
<p v-if="!transactions.length">暂无交易记录</p>
<article class="row" v-for="r in transactions" :key="r.tx_id">
<div class="record-copy"><b>{{transactionTitle(r)}}</b><small>{{transactionExplanation(r)}}</small>
<small v-if="r.created_at">{{time(r.created_at)}}</small>
<details><summary>查看链上凭证</summary><CodeId :value="r.tx_id" title="交易编号"/></details></div>
<Status kind="tx" :value="transactionStatus(r)"/>
<button class="lite" @click="$emit('trace',r.tx_id)">查看核验详情</button></article>
</section></template>
