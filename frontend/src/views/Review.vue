<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {api,list,segment,sample,type Row} from '../api/client'
import {artifactKey,artifactName,matchArtifact,label,unresolved} from '../display'
import Artifact from './Artifact.vue'
import CodeId from './CodeId.vue'
import Status from './Status.vue'
import RequirementsReview from './RequirementsReview.vue'
const props=defineProps<{id:string,user:Row,context?:string}>()
const emit=defineEmits<{trace:[id:string],changed:[]}>()
const path='/reviews/'+segment(props.id)
const review=ref<Row>({}), task=ref<Row>({}), order=ref<Row>({})
const files=ref<Row[]>([]), marked=ref<string[]>([]), comment=ref('')
const history=ref<Row[]>([])
const busy=ref(false),error=ref(''),message=ref(''),ready=ref(false),aiNotice=ref('')
const dialog=ref<HTMLDialogElement>(),decision=ref('')
const pending=ref(false)
const simple=computed(()=>review.value.review_policy==='BUYER_V1')
const parties=computed(()=>{
 const names:Record<string,string>={CLIENT:'买家验收',SUPERVISOR:'争议处理'}
 if(!simple.value)names.AI_REVIEWER='独立 AI 评审（旧规则）'
 return names
})
const vote=(role:string)=>review.value.votes?.find((v:Row)=>v.role===role)
const items=computed<Row[]>(()=>review.value.manifest?.map((a:Row)=>matchArtifact(a,files.value))||[])
const chosen=computed(()=>items.value.filter(a=>marked.value.includes(artifactKey(a))))
const signature=(r:Row)=>[r.review_id,r.round,r.artifact_manifest_hash].join(':')
const slot=(r:Row)=>['vote',props.user.user_id,props.user.role,signature(r)].join(':')
const reason=computed(()=>{
 const r=review.value,t=task.value,o=order.value,u=props.user
 if(!ready.value)return '正在核对本轮资料'
 if(['REJECTED','APPROVED'].includes(r.status))return '本轮已结束'
 if(t.status!=='REVIEWING'||o.status!=='REVIEWING'||o.order_id!==r.order_id||t.task_id!==o.task_id||
    (t.order_id&&t.order_id!==o.order_id)||[t,o].some(x=>(x.review_id&&x.review_id!==r.review_id)||(x.current_review_id&&x.current_review_id!==r.review_id)||(x.current_round&&x.current_round!==r.round)||(x.review_round&&x.review_round!==r.round))||
    r.review_id!==props.id||![1,2].includes(r.round)||!r.artifact_manifest_hash||!items.value.length||items.value.some(a=>!a.version||!a.artifact_id)||new Set(items.value.map(a=>a.artifact_id)).size!==items.value.length||!Array.isArray(r.votes))
    return '当前订单、任务或轮次不匹配，暂停投票，请刷新核验'
 if([t,o,r,...r.votes].some(unresolved)||pending.value)return '投票或交易结果待核验，请刷新查看'
 if(vote(u.role))return '本轮已投票'
 if(u.role==='CLIENT'&&r.status==='OPEN'&&u.user_id&&o.user_id===u.user_id&&(!t.user_id||t.user_id===u.user_id))return ''
 const decisions=[vote('CLIENT')?.decision,vote('AI_REVIEWER')?.decision]
 if(u.role==='SUPERVISOR'&&r.status==='DISPUTED'&&(simple.value?(r.round===2&&vote('CLIENT')?.decision==='REJECT'):(decisions.includes('APPROVE')&&decisions.includes('REJECT'))))return ''
 return '当前身份或轮次不满足投票条件'
})
function toggle(a:Row){
 const key=artifactKey(a)
 marked.value=marked.value.includes(key)?marked.value.filter(k=>k!==key):[...marked.value,key]
}
let stopped=false
onUnmounted(()=>{stopped=true})
async function sync(){
 ready.value=false
 const r=await api(path)
 const context=props.user.role==='SUPERVISOR'&&!sample?await api(path+'/context'):null
 const o=context?.order||await api('/orders/'+segment(r.order_id))
 const base='/tasks/'+segment(o.task_id)
 const t=context?.task||await api(base)
 if(!r.ai_report&&!sample){
   aiNotice.value=''
   try{r.ai_report=await api(path+'/ai-report')}catch(e){
    const notice=(e as Error).message
    if(r.review_policy==='BUYER_V1')aiNotice.value=notice.startsWith('尚未获取 AI 参考意见')||notice.startsWith('AI 参考意见：尚未生成')?'':notice
    else error.value=notice
   }
 }
 if(!Array.isArray(r.votes))r.votes=await list(path+'/votes')
 if(!t.review_id&&!o.review_id&&!t.current_review_id&&!o.current_review_id&&r.status!=='REJECTED'&&r.status!=='APPROVED'){
  const rounds=(await list('/reviews')).filter(item=>item.order_id===r.order_id)
  if(rounds.some(item=>item.round>r.round))throw Error('该轮次已过期，请从验收中心打开最新记录')
 }
 if(signature(r)!==signature(review.value)){
  marked.value=[]
  comment.value=''
  message.value=''
 }
 review.value=r
 order.value=o
 task.value=t
 history.value=context?.history||[]
 files.value=[]
 if(!sample&&(vote(props.user.role)||['REJECTED','APPROVED'].includes(r.status)))sessionStorage.removeItem(slot(r))
 pending.value=!sample&&sessionStorage.getItem(slot(r))==='1'
 ready.value=true
 try{files.value=context?.artifacts||await list(base+'/artifacts')}catch(e){error.value='成果元数据加载失败 · '+(e as Error).message}
}
async function load(){
 if(busy.value)return
 busy.value=true
 error.value=''
 try{await sync()}catch(e){error.value=(e as Error).message}
 finally{busy.value=false}
}
onMounted(load)
watch(()=>props.context,load)
function confirm(value:string){
 if(reason.value||busy.value)return
 decision.value=value
 dialog.value?.showModal()
}
async function submit(){
 if(busy.value||reason.value)return
 const before=signature(review.value)
 const keys=[...marked.value]
 busy.value=true
 dialog.value?.close()
 error.value=''
 try{
  await sync()
  if(stopped||reason.value||signature(review.value)!==before||keys.some(k=>!chosen.value.some(a=>artifactKey(a)===k)))
    throw Error('验收状态或清单已变化，请重新核对')
  const {round,artifact_manifest_hash}=review.value
  const ids=chosen.value.map(a=>a.artifact_id)
  if(decision.value==='APPROVE'&&ids.length)throw Error('请先清除问题标记')
  await api(path+'/votes',{round,artifact_manifest_hash,decision:decision.value,comment:comment.value,
    ...(decision.value==='REJECT'&&ids.length?{rejected_artifact_ids:ids}:{})})
  if(!sample)sessionStorage.setItem(slot(review.value),'1')
  pending.value=true
  message.value=sample?'样例投票已提交':'投票已受理，以链上核验结果为准'
  marked.value=[]
  comment.value=''
  emit('changed')
  await sync()
 }catch(e){error.value=(e as Error).message}
 finally{busy.value=false}
}
async function retryAI(){
 if(busy.value)return
 busy.value=true
 error.value=''
 try{
  await api(path+'/ai-retry',{})
  message.value='已重新请求 AI 参考意见。'
  await sync()
 }catch(e){error.value=(e as Error).message}
 finally{busy.value=false}
}
async function requestAdvice(){
 if(busy.value)return
 busy.value=true
 error.value=''
 try{
  await api(path+'/ai-advice',{})
  message.value='已请求 AI 参考意见。'
  await sync()
 }catch(e){error.value=(e as Error).message}
 finally{busy.value=false}
}
</script>
<template>
<section class="panel">
 <div class="row"><h2>{{review.round?'第 '+review.round+' 轮验收':'验收记录'}} <Status kind="review" :value="review.status"/></h2>
 <button class="lite" :disabled="busy" @click="load">刷新验收</button></div>
 <p v-if="task.title"><b>{{task.title}}</b></p>
 <details><summary>查看验收关联编号</summary><CodeId title="订单编号" :value="review.order_id"/><CodeId title="验收编号" :value="review.review_id"/></details>
 <p v-if="error" role="alert">{{error}}</p>
 <p v-if="simple&&aiNotice" class="muted">{{aiNotice}}</p>
 <button v-if="user.role==='CLIENT'&&['OPEN','DISPUTED'].includes(review.status)&&(error+aiNotice).includes('格式纠正已达上限')" class="lite" :disabled="busy" @click="retryAI">重试 AI 参考意见</button>
 <button v-else-if="simple&&user.role==='CLIENT'&&['OPEN','DISPUTED'].includes(review.status)&&!review.ai_report" class="lite" :disabled="busy" @click="requestAdvice">获取 AI 参考意见</button>
 <p role="status">{{busy?'正在处理…':message}}</p>
 <template v-if="ready">
 <section v-if="user.role==='SUPERVISOR'">
 <h3>原始约定</h3>
 <p>{{task.description}}</p>
 <b>交付要求</b><ul><li v-for="(requirement,index) in task.requirements||[]" :key="index">{{requirement}}</li></ul>
 <p>订单金额：{{order.total_amount}} 积分 · 当前托管：{{order.escrow_amount}} 积分</p>
 <p v-for="item in order.items||[]" :key="item.subtask_id">{{label('capability',item.capability)}} · {{item.price}} 积分</p>
 <h3>争议经过</h3>
 <article v-for="round in history" :key="round.review_id">
 <h4>第 {{round.round}} 轮{{round.round===1?'验收':'验收（重做后）'}} <Status kind="review" :value="round.status"/></h4>
 <p v-if="!round.votes?.length">本轮暂无已确认意见。</p>
 <div v-for="v in round.votes||[]" :key="v.vote_id||v.role">
 <p><b>{{v.role==='CLIENT'?'买家':v.role==='SUPERVISOR'?'监督员':'AI 评审'}} · {{label('vote',v.decision)}}</b></p>
 <p>{{v.comment||'未填写文字意见'}}</p>
 <p v-if="v.rejected_artifact_ids?.length">标记的问题成果：{{(round.artifacts||[]).filter((a:Row)=>v.rejected_artifact_ids.includes(a.artifact_id)).map((a:Row)=>artifactName(a)+'（第 '+a.version+' 版）').join('、')||'成果信息暂未加载'}}</p>
 <p v-else-if="v.role==='CLIENT'&&v.decision==='REJECT'">未单独标记问题成果。</p>
 </div>
 <p>本轮成果：{{(round.artifacts||[]).map((a:Row)=>artifactName(a)+'（第 '+a.version+' 版）').join('、')||'暂无成果记录'}}</p>
 <details v-if="round.round<review.round"><summary>查看第 {{round.round}} 轮交付文件</summary>
 <Artifact v-for="a in round.artifacts||[]" :key="artifactKey(a)" :a="a" @trace="emit('trace',$event)"/>
 </details>
 </article>
 </section>
 <div class="grid">
  <div class="metric" v-for="(name,role) in parties" :key="role">{{name}}
   <b>{{vote(role)?unresolved(vote(role))?'交易待核验':label('vote',vote(role).decision):role==='SUPERVISOR'&&review.status!=='DISPUTED'?'无需介入':'待投票'}}</b>
   <small>{{vote(role)?.comment}}</small>
   <button class="link" v-if="vote(role)?.tx_id" @click="emit('trace',vote(role).tx_id)">查看投票凭证</button>
  </div>
 </div>
 <details v-if="review.ai_report" open><summary>{{simple?'AI 参考意见':'独立 AI 评审'}} · {{simple?(review.ai_report.decision==='APPROVE'?'建议通过':'建议检查问题'):label('vote',review.ai_report.decision)}}</summary>
 <p>{{review.ai_report.comment||review.ai_report.opinion||review.ai_report.reason||review.ai_report.summary||'暂无文字意见'}}</p>
 <RequirementsReview v-if="review.ai_report.requirement_reviews" :results="review.ai_report.requirement_reviews"/>
 </details>
 <p v-if="reason" class="warning">{{reason}}</p>
 <h3>{{reason?'本轮成果清单':'标记存在问题的成果（可选）'}}</h3>
 <Artifact v-for="a in items" :key="artifactKey(a)" :a="a" :checkable="!reason&&!busy" :checked="marked.includes(artifactKey(a))" @toggle="toggle(a)" @trace="emit('trace',$event)"/>
 <template v-if="!reason">
 <label>{{user.role==='SUPERVISOR'?'裁决说明':'验收意见'}}<textarea v-model.trim="comment" :disabled="busy" :placeholder="user.role==='SUPERVISOR'?'请根据交付要求、买家意见和重做成果说明裁决依据':'请描述问题或验收依据'"/></label>
 <p v-if="marked.length">已标记 {{marked.length}} 项问题，清除后才可同意验收。<button class="link" @click="marked=[]">清除标记</button></p>
 <div class="actions"><button class="danger" :disabled="busy" @click="confirm('REJECT')">{{simple?(user.role==='SUPERVISOR'?'裁决退款':review.round===1?'提出问题并重做':'提交争议'):'反对验收'}}</button>
 <button :disabled="busy||!!marked.length" @click="confirm('APPROVE')">{{simple&&user.role==='SUPERVISOR'?'裁决结算':'同意验收'}}</button></div>
 </template>
 </template>
 <dialog class="escrow" ref="dialog" aria-label="确认验收投票">
 <form @submit.prevent="submit"><h2>确认{{label('vote',decision)}}验收？</h2>
 <p>第 {{review.round}} 轮 · 提交后不可修改。</p>
 <p v-if="simple&&decision==='APPROVE'">确认后结算本单积分。</p>
 <p v-if="simple&&decision==='REJECT'">{{user.role==='SUPERVISOR'?'确认后全额退款。':review.round===1?'确认后提交重做。':'确认后提交争议。'}}</p>
 <p v-if="decision==='REJECT'">已标记 {{chosen.length}} 项问题。</p>
 <p>{{comment}}</p>
 <footer><button type="button" class="lite" autofocus @click="dialog?.close()">取消</button><button :disabled="busy||!!reason">确认投票</button></footer></form>
 </dialog>
</section>
</template>
