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
const canRegister=computed(()=>choices.value.some(s=>!props.agents.some(a=>a.service_key===s.key)))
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
 <div class="row"><h2>我的智能体 · {{agents.length}} 个</h2>
 <button :disabled="busy||!org||!canRegister" @click="edit()">＋ 注册智能体</button></div>
 <small v-if="!canRegister">当前支持的服务均已注册，可在下方查看状态或调整报价。</small>
 <p>服务提供方：{{organizationName({org_id:org})}}。报价单位为积分，已托管订单沿用原价。注册确认后自动接入对应执行服务。</p>
 <div class="agent-row agent-head"><span>智能体名称</span><span>服务能力</span><span>当前报价</span><span>运行状态</span><span>操作</span></div>
 <article v-for="a in agents" :key="a.agent_id" class="agent-row">
  <b>{{a.name}}</b><span>{{a.capabilities?.map((c:string)=>label('capability',c)).join('、')}}<small>{{a.description}}</small></span><b>{{a.price}} 积分</b>
  <Status kind="agent" :value="a.status"/>
  <button class="lite" :disabled="busy" @click="edit(a)">调整报价</button>
  <details><summary>查看详情</summary><CodeId title="智能体" :value="a.agent_id"/>
   <p>能力代码　{{a.capabilities?.join('、')}}　服务标识　{{a.service_key||'—'}}</p></details>
 </article>
</section>
<dialog ref="box" class="escrow" aria-labelledby="agent-heading" @cancel="saving&&$event.preventDefault()">
 <form @submit.prevent="save">
  <h2 id="agent-heading">{{selected?'调整智能体报价':'注册智能体'}}</h2>
  <template v-if="selected">
   <p>{{selected.name}} · {{selected.description}}</p>
   <div class="amount row">当前报价<b>{{selected.price}} 积分</b></div>
   <p>新价格仅影响新订单。未确认的旧报价需要重新规划，已托管订单不受影响。</p>
  </template>
  <template v-else>
   <label>选择服务能力<select required v-model="draft.service_key" @change="chooseService"><option disabled value="">请选择本组织支持的服务</option><option v-for="s in choices" :key="s.key" :value="s.key" :disabled="agents.some(a=>a.service_key===s.key)">{{label('capability',s.capability)}} · {{s.name}}{{agents.some(a=>a.service_key===s.key)?'（已注册）':''}}</option></select></label>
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
.agent-row{display:grid;grid-template-columns:1.1fr 2fr 1fr 1fr 110px;gap:10px;align-items:center}
.agent-head{background:#f5f7fa;color:#64748b;padding:10px 0}
.agent-row .badge,.agent-row button{justify-self:start}
.agent-row details{grid-column:1/-1;margin:0}
@media(max-width:1000px){.agent-row{grid-template-columns:1fr 1fr}.agent-head{display:none}}
</style>
