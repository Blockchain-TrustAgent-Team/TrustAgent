<script setup lang="ts">
import {ref,computed} from 'vue'
import {api,segment,type Row} from '../api/client'
import Status from './Status.vue'
import CodeId from './CodeId.vue'

const props=defineProps<{agents:Row[],org:string,busy:boolean}>()
const emit=defineEmits<{saved:[message:string]}>()
const box=ref<HTMLDialogElement>()
const selected=ref<Row>()
const saving=ref(false),error=ref('')
const blank=()=>({name:'',description:'',capabilities:'',service_key:'',price:0})
const draft=ref(blank())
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
    emit('saved',a?'调价':'注册')
  }catch(e){error.value=(e as Error).message}
  finally{saving.value=false}
}
</script>
<template>
<section class="panel">
 <div class="row"><h2>本组织服务 · {{agents.length}}</h2>
 <button :disabled="busy||!org" @click="edit()">＋ 注册智能体</button></div>
 <p>报价单位为积分。已托管订单沿用确认时的价格。登记确认后，服务按标识自动关联编号；显示离线时请检查服务接入状态。</p>
 <div class="agent-row agent-head"><span>智能体名称</span><span>服务能力</span><span>当前报价</span><span>运行状态</span><span>操作</span></div>
 <article v-for="a in agents" :key="a.agent_id" class="agent-row">
  <b>{{a.name}}</b><span>{{a.description}}</span><b>{{a.price}} 积分</b>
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
   <label>名称<input required v-model.trim="draft.name"></label>
   <label>服务说明<input required v-model.trim="draft.description"></label>
   <label>能力代码（逗号分隔）<input required v-model.trim="draft.capabilities" placeholder="例如 data_analysis"></label>
   <label>服务标识<input required v-model.trim="draft.service_key" placeholder="例如 org2-analysis"></label>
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
