<script setup lang="ts">
import {computed} from 'vue'
import type {Row} from '../api/client'
import {label,time,artifactName} from '../display'
import {organizationName} from '../organizations'
import Status from './Status.vue'
import CodeId from './CodeId.vue'
const props=defineProps<{nodes:Row[],logs:Row[],history:boolean,delayed?:boolean}>()
const title=(s:Row)=>s.name||s.subtask_name||(s.capability?label('capability',s.capability):s.agent_name)||'执行步骤'
const completed=computed(()=>props.nodes.filter(n=>n.status==='COMPLETED').length)
const waiting=(s:Row)=>{
 if(props.delayed)return '返工启动待核验'
 const dependencies=props.nodes.filter(n=>(s.dependencies||[]).includes(n.subtask_id)&&n.status!=='COMPLETED')
 return dependencies.length?'等待“'+dependencies.map(title).join('、')+'”完成':'等待调度启动'
}
const outputs=(s:Row)=>{
 const kinds:Record<string,string[]>={data_cleaning:['cleaned_table','change_log'],data_analysis:['analysis'],
  visualization:['chart'],insight:['insight'],report:['report']}
 return (kinds[s.capability]||[]).map(kind=>artifactName({kind})).join('、')
}
const agentName=(s:Row)=>s.agent_name||(s.capability?label('capability',s.capability)+'智能体':'执行智能体')
const eventTarget=(e:Row)=>{
 const node=props.nodes.find(n=>n.subtask_id===e.payload?.subtask_id||e.payload?.agent_id&&n.agent_id===e.payload.agent_id)
 return node?title(node):''
}
const graph=computed(()=>{
 const remaining=new Set(props.nodes)
 const placed=new Map<string,{x:number,y:number}>()
 const layers:Row[][]=[]
 while(remaining.size){
  const next=[...remaining].filter(n=>(n.dependencies||[]).every((id:string)=>placed.has(id)))
  if(!next.length)return null
  next.forEach((node,y)=>{
    remaining.delete(node)
    placed.set(node.subtask_id,{x:layers.length,y})
  })
  layers.push(next)
 }
 const rows=Math.max(1,...layers.map(l=>l.length))
 const boxes=props.nodes.map(n=>{
  const {x,y}=placed.get(n.subtask_id)!
  return {n,x:x*228+12,y:(y+(rows-layers[x].length)/2)*92+12}
 })
 const paths:string[]=[]
 for(const b of boxes)for(const dep of b.n.dependencies||[]){
  const a=boxes.find(v=>v.n.subtask_id===dep)!
  const x=a.x+166,y=a.y+30,end=b.y+30
  paths.push(b.x-x>80?
    'M'+x+' '+y+' h18 V'+(rows*92+10)+' H'+(b.x-20)+' V'+end+' H'+(b.x-4):
    'M'+x+' '+y+' C'+(x+30)+' '+y+' '+(b.x-30)+' '+end+' '+(b.x-4)+' '+end)
 }
 return {boxes,paths,width:layers.length*228-36,height:rows*92+24}
})
</script>
<template>
<section class="panel"><h2>{{history?'上轮执行记录':'协作流程'}}</h2>
<p v-if="nodes.length">已完成 {{completed}} / {{nodes.length}} 个步骤。步骤完成表示已执行交付，验收及结算结果请查看对应标签页。</p>
<p v-if="!nodes.length">暂未收到执行步骤</p>
<template v-else-if="nodes.some(n=>n.dependencies?.length)">
<p>箭头表示先后依赖；同一列的步骤可并行安排。</p>
<div class="diagram" v-if="graph">
<svg :width="graph.width" :height="graph.height" aria-label="按依赖关系排列的子任务流程图">
<defs><marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="#8592c6"/></marker></defs>
<path v-for="(d,i) in graph.paths" :key="i" :d="d" stroke="#8592c6" stroke-width="1.6" fill="none" marker-end="url(#arrow)"/>
<g v-for="b in graph.boxes" :key="b.n.subtask_id" :transform="'translate('+b.x+' '+b.y+')'">
<rect width="166" height="60" rx="9" :fill="b.n.status==='COMPLETED'?'#f0fdf4':'white'" :stroke="b.n.status==='COMPLETED'?'#86cfa2':'#abb9f0'"/>
<text x="12" y="24" fill="#25304a">{{title(b.n).slice(0,10)}}</text>
<text x="12" y="46" :fill="b.n.status==='COMPLETED'?'#13783b':'#4f46e5'">{{b.n.status?label('step',b.n.status):'规划步骤'}}</text>
</g></svg></div>
<p v-else role="alert">依赖缺失或存在循环，无法绘制完整流程</p></template>
<article v-for="(s,index) in nodes" :key="s.subtask_id" class="workflow-step">
<div class="row"><h3>步骤 {{index+1}} · {{title(s)}}</h3><Status v-if="s.status" kind="step" :value="s.status"/></div>
<div class="workflow-facts"><div><small>负责智能体</small><b>{{agentName(s)}}</b></div>
<div><small>服务提供方</small>{{organizationName(s)}}</div>
<div v-if="outputs(s)"><small>应交付成果</small>{{outputs(s)}}</div></div>
<p v-if="['PENDING','ACCEPTED'].includes(s.status)">{{waiting(s)}}</p>
<p v-if="s.round">{{s.round===2?'免费重做':'首次交付'}} · 第 {{s.attempt||1}} 次执行</p>
<small v-if="s.started_at||s.ended_at||s.completed_at||s.finished_at">启动记录：{{s.started_at?time(s.started_at):'时间未记录'}}<template v-if="s.ended_at||s.completed_at||s.finished_at">　结束记录：{{time(s.ended_at||s.completed_at||s.finished_at)}}</template><template v-else-if="s.status==='COMPLETED'">　结束记录待同步</template></small>
<small v-else>{{['PENDING','ACCEPTED'].includes(s.status)?'尚未开始执行':'暂无可显示的执行时间'}}</small>
<span role="alert">{{s.failure_reason||s.error_message}}</span>
<details><summary>查看步骤编号</summary><div class="proof-fields"><CodeId :value="s.subtask_id" title="子任务编号"/><CodeId :value="s.agent_id" title="智能体编号"/><CodeId :value="s.execution_id" title="执行编号"/></div></details>
</article>
<details><summary>查看执行过程记录 · {{logs.length}} 条</summary>
<ol class="workflow-events"><li v-for="e in logs" :key="e.event_id"><b>{{label('event',e.event_type)}}</b><template v-if="eventTarget(e)"> · {{eventTarget(e)}}</template><small>{{time(e.occurred_at)}}</small></li></ol></details>
</section></template>
