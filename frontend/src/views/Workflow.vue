<script setup lang="ts">
import {computed} from 'vue'
import type {Row} from '../api/client'
import {label,time,short} from '../display'
import Status from './Status.vue'
const props=defineProps<{nodes:Row[],logs:Row[],history:boolean}>()
const title=(s:Row)=>s.name||s.subtask_name||(s.capability?label('capability',s.capability):s.agent_name)||'执行步骤'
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
<p v-if="!nodes.length">暂未收到执行步骤</p>
<template v-else-if="nodes.some(n=>n.dependencies?.length)">
<div class="diagram" v-if="graph">
<svg :width="graph.width" :height="graph.height" aria-label="按依赖关系排列的子任务流程图">
<defs><marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="#8592c6"/></marker></defs>
<path v-for="(d,i) in graph.paths" :key="i" :d="d" stroke="#8592c6" stroke-width="1.6" fill="none" marker-end="url(#arrow)"/>
<g v-for="b in graph.boxes" :key="b.n.subtask_id" :transform="'translate('+b.x+' '+b.y+')'">
<rect width="166" height="60" rx="9" fill="white" stroke="#abb9f0"/>
<text x="12" y="24" fill="#25304a">{{title(b.n).slice(0,10)}}</text>
<text x="12" y="46" fill="#4f46e5">{{b.n.status?label('step',b.n.status):'规划步骤'}}</text>
</g></svg></div>
<p v-else role="alert">依赖缺失或存在循环，无法绘制完整流程</p></template>
<article v-for="s in nodes" :key="s.subtask_id">
<div class="row"><b>{{title(s)}}</b><span>{{s.agent_name||short(s.agent_id)}} · {{s.org_name||s.org_id||'组织待提供'}}</span>
<span>{{s.round?'第 '+s.round+' 轮':''}} {{s.attempt?'第 '+s.attempt+' 次执行':''}}</span><Status v-if="s.status" kind="step" :value="s.status"/></div>
<small>{{short(s.subtask_id)}}　开始 {{time(s.started_at)}}　完成 {{time(s.completed_at||s.finished_at)}}</small>
<span role="alert">{{s.failure_reason||s.error_message}}</span>
</article>
<details><summary>执行事件 · {{logs.length}} 条</summary>
<ol><li v-for="e in logs" :key="e.event_id">{{time(e.occurred_at)}}　{{label('event',e.event_type)}}　{{e.payload?.agent_name||e.payload?.agent_id}} {{e.payload?.reason}}</li></ol></details>
</section></template>
