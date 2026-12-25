<script setup lang="ts">
import {ref,computed} from 'vue'
import {api,segment,type Row} from '../api/client'
import Status from './Status.vue'
import CodeId from './CodeId.vue'
import {label} from '../display'
import {organizationName} from '../organizations'

const props=defineProps<{agents:Row[],org:string,busy:boolean}>()
const emit=defineEmits<{saved:[message:string]}>()
const box=ref<HTMLDialogElement>()
const selected=ref<Row>()
const saving=ref(false),error=ref('')
const blank=()=>({name:'',description:'',capabilities:'',service_key:'',price:0})
const draft=ref(blank())
const services=[
 {org:'ORG-002',key:'org2-cleaning',capability:'data_cleaning',name:'CleanBot',description:'销售表格去重清洗，交付清洗表和变更记录'},
 {org:'ORG-002',key:'org2-analysis',capability:'data_analysis',name:'DataPro',description:'统计销售总额、月度、地区和商品销量'},
 {org:'ORG-003',key:'org3-chart',capability:'visualization',name:'ChartBot',description:'根据统计结果生成图表'},
 {org:'ORG-003',key:'org3-insight',capability:'insight',name:'InsightAI',description:'根据统计事实生成经营建议'},
 {org:'ORG-003',key:'org3-report',capability:'report',name:'ReportGPT',description:'汇总已购成果生成中文 PDF 报告'},
]
const choices=computed(()=>services.filter(s=>s.org===props.org))
const activeAgents=computed(()=>props.agents.filter(a=>a.status!=='RETIRED'))
const retiredAgents=computed(()=>props.agents.filter(a=>a.status==='RETIRED'))
const registered=(key:string)=>activeAgents.value.some(a=>a.service_key===key)
const canRegister=computed(()=>choices.value.some(s=>!registered(s.key)))
const retireBox=ref<HTMLDialogElement>(),retireTarget=ref<Row>()
function confirmRetire(a:Row){retireTarget.value=a;error.value='';retireBox.value?.showModal()}
async function retire(){
 if(saving.value||!retireTarget.value)return
 saving.value=true;error.value=''
 try{
  const result=await api('/agents/'+segment(retireTarget.value.agent_id)+'/retire',{})
  retireBox.value?.close()
  emit('saved',result.status==='VALID'?'下架已确认，历史记录保留，可重新注册该服务':'下架已受理，等待链上确认；确认前请勿重复操作')
 }catch(e){error.value=(e as Error).message}
 finally{saving.value=false}
}
function chooseService(){
 const service=choices.value.find(s=>s.key===draft.value.service_key)
 if(service)Object.assign(draft.value,{capabilities:service.capability,name:service.name,description:service.description})
}
const valid=computed(()=>Number.isSafeInteger(draft.value.price)&&draft.value.price>=0&&draft.value.price!==selected.value?.price)
function edit(a?:Row){
  selected.value=a
  draft.value={...blank(),price:a?.price??0}
  error.value=''
  box.value?.showModal()
}
async function save(){
  if(saving.value||!valid.value)return
  saving.value=true
  error.value=''
  try{
    const a=selected.value
    const {price,name,description,service_key,capabilities}=draft.value
    if(!props.org||a&&a.org_id!==props.org)throw Error('只能维护本组织的智能体')
    if(a){
      await api('/agents/'+segment(a.agent_id)+'/price',{price},'PATCH')
    }else{
      const codes=[...new Set(capabilities.split(/[,，]/).map(c=>c.trim()).filter(Boolean))]
      if(!codes.length||!name||!description||!service_key)throw Error('请完整填写服务信息和能力代码')
      const result=await api('/agents',{price,name,description,service_key,capabilities:codes})
      box.value?.close()
      emit('saved',result.status==='VALID'?'登记已确认，等待服务自动接入':'注册已受理，等待链上确认和服务自动接入')
      return
    }
    box.value?.close()
    emit('saved',a?'报价调整申请已受理，等待链上核验。':'注册申请已受理，等待链上核验。')
  }catch(e){error.value=(e as Error).message}
  finally{saving.value=false}
}
</script>
<template>
<section class="panel">
 <div class="row"><h2>我的智能体 · {{activeAgents.length}} 个在架</h2>
 <button :disabled="busy||!org||!canRegister" @click="edit()">＋ 注册智能体</button></div>
 <small v-if="!canRegister">当前支持的服务均已注册，可在下方查看状态或调整报价。</small>
 <p>服务提供方：{{organizationName({org_id:org})}}。报价单位为积分，已托管订单沿用原价。注册确认后自动接入对应执行服务。</p>
 <div class="agent-row agent-head"><span>智能体名称</span><span>服务能力</span><span>当前报价</span><span>运行状态</span><span>操作</span></div>
 <article v-for="a in activeAgents" :key="a.agent_id" class="agent-row">
  <b>{{a.name}}</b><span>{{a.capabilities?.map((c:string)=>label('capability',c)).join('、')}}<small>{{a.description}}</small></span><b>{{a.price}} 积分</b>
  <Status kind="agent" :value="a.status"/>
  <div class="agent-actions"><button class="lite" :disabled="busy||saving" @click="edit(a)">调整报价</button><button class="lite" :disabled="busy||saving" @click="confirmRetire(a)">下架</button></div>
  <details><summary>查看详情</summary><CodeId title="智能体" :value="a.agent_id"/>
   <p>能力代码　{{a.capabilities?.join('、')}}　服务标识　{{a.service_key||'—'}}</p></details>
 </article>
<template v-if="retiredAgents.length"><h3>下架历史 · {{retiredAgents.length}} 个</h3><p>历史订单和成果保留。重新注册使用新编号，不会替换旧订单中的智能体。</p><article v-for="a in retiredAgents" :key="a.agent_id" class="panel"><b>{{a.name}}</b> <Status kind="agent" value="RETIRED"/><small>原报价 {{a.price}} 积分 · {{a.description}}</small><details><summary>查看历史编号</summary><CodeId :value="a.agent_id" title="智能体编号"/></details></article></template>
</section>
<dialog ref="retireBox" class="escrow" aria-label="确认下架智能体" @cancel="saving&&$event.preventDefault()"><form @submit.prevent="retire"><h2>下架 {{retireTarget?.name}}</h2><p>下架后不再接新订单，历史登记、订单和成果均保留。链上确认后可重新注册相同服务，使用新编号。</p><p>如有关联的未结束订单或待核验变更，系统将拒绝下架。</p><p v-if="error" role="alert">{{error}}</p><footer><button type="button" class="lite" :disabled="saving" @click="retireBox?.close()">取消</button><button :disabled="saving">{{saving?'提交中…':'确认下架'}}</button></footer></form></dialog>
<dialog ref="box" class="escrow" aria-labelledby="agent-heading" @cancel="saving&&$event.preventDefault()">
 <form @submit.prevent="save">
  <h2 id="agent-heading">{{selected?'调整智能体报价':'注册智能体'}}</h2>
  <template v-if="selected">
   <p>{{selected.name}} · {{selected.description}}</p>
   <div class="amount row">当前报价<b>{{selected.price}} 积分</b></div>
   <p>新价格仅影响新订单。未确认的旧报价需要重新规划，已托管订单不受影响。</p>
  </template>
  <template v-else>
   <label>选择服务能力<select required v-model="draft.service_key" @change="chooseService"><option disabled value="">请选择本组织支持的服务</option><option v-for="s in choices" :key="s.key" :value="s.key" :disabled="registered(s.key)">{{label('capability',s.capability)}} · {{s.name}}{{registered(s.key)?'（已注册）':''}}</option></select></label>
   <small>能力代码和服务标识会自动填写，注册确认后关联现有执行器。</small>
   <label>智能体名称<input required v-model.trim="draft.name"></label>
   <label>服务说明<input required v-model.trim="draft.description"></label>
   <details><summary>查看服务接入代码</summary><p>能力代码：{{draft.capabilities||'选择服务后自动填写'}}<br>服务标识：{{draft.service_key||'选择服务后自动填写'}}</p></details>
  </template>
  <label>{{selected?'新报价':'固定报价'}}（积分）<input required type="number" min="0" step="1" v-model.number="draft.price"></label>
  <small>请输入非负整数{{selected?'，需与当前报价不同':''}}</small>
  <p v-if="error" role="alert">{{error}}</p>
  <footer><button type="button" class="lite" :disabled="saving" @click="box?.close()">取消</button>
  <button :disabled="saving||!valid">{{saving?'提交中…':selected?'确认调整':'确认注册'}}</button></footer>
 </form>
</dialog>
</template>
<style scoped>
.agent-row{display:grid;grid-template-columns:1.1fr 2fr 1fr 1fr 150px;gap:10px;align-items:center}
.agent-actions{display:flex;gap:6px;flex-wrap:wrap}
.agent-head{background:#f5f7fa;color:#64748b;padding:10px 0}
.agent-row .badge,.agent-row button{justify-self:start}
.agent-row details{grid-column:1/-1;margin:0}
@media(max-width:1000px){.agent-row{grid-template-columns:1fr 1fr}.agent-actions{display:flex;gap:6px;flex-wrap:wrap}
.agent-head{display:none}}
</style>
