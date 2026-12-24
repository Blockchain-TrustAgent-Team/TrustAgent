// 仅由 Vite 开发模式动态加载。所有数据随刷新重置。
import task from '../../../docs/examples/task.json'
import plan from '../../../docs/examples/plan.json'
import order from '../../../docs/examples/order.json'
import review from '../../../docs/examples/review.json'
import settlement from '../../../docs/examples/settlement.json'
import execution from '../../../docs/examples/execution.json'
import event from '../../../docs/examples/execution_event.json'
import agent from '../../../docs/examples/agent.json'
import type { Row } from './client'

let role=''
const tasks:Row[]=[{...task,status:'QUOTED'}]
const agents:Row[]=[{...agent}]
const orders:Row[]=[], reviews:Row[]=[]
const uid=()=>crypto.randomUUID()
// 样例传输层只接收 DTO。递归解包嵌套的 Vue Proxy，避免请求、响应与样例库共享引用。
import {toRaw} from 'vue'
function dto(value:unknown):any{
 if(!value||typeof value!=='object'||value instanceof FormData)return value
 const raw=toRaw(value)
 if(Array.isArray(raw))return raw.map(dto)
 return Object.fromEntries(Object.entries(raw).map(([k,v])=>[k,dto(v)]))
}
export async function respond(url:string,body?:Row){
 return structuredClone(await dispatch(url,dto(body)))
}
// 每个任务持有独立方案。只有显式重新规划才读取服务目录中的新价格。
const quotes=new Map<string,Row>([[task.task_id,{...plan,items:order.items,input_hashes:order.input_hashes,requirements_hash:order.requirements_hash}]])
const uploads=new Map<string,string>()
async function hash(bytes:ArrayBuffer|Uint8Array<ArrayBuffer>){
 const digest=await crypto.subtle.digest('SHA-256',bytes)
 return Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('')
}
function digest(data:Row){
 const json=JSON.stringify(data,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)
   ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v)
 return hash(new TextEncoder().encode(json))
}
const priceOf=(s:Row)=>agents.find(a=>a.agent_id===s.agent_id&&a.org_id===s.org_id)?.price??s.price
async function replan(t:Row){
 const subtasks=plan.subtasks.map(s=>({...s,price:priceOf(s)}))
 const items=subtasks.map(({subtask_id,agent_id,org_id,capability,price,dependencies})=>
   ({subtask_id,agent_id,org_id,capability,price,dependencies}))
 const total_amount=items.reduce((n,i)=>n+i.price,0)
 if(!Number.isSafeInteger(total_amount))throw Error('报价总额超出安全整数范围')
 const input_hashes=t.input_files.map((f:Row)=>f.sha256||uploads.get(f.file_id))
 const requirements_hash=await digest({description:t.description,requirements:t.requirements})
 const snapshot={task_id:t.task_id,task_revision:t.revision,plan_id:uid(),input_hashes,requirements_hash,items,total_amount}
 const quote={...snapshot,subtasks,version:(quotes.get(t.task_id)?.version||0)+1,status:'QUOTED',plan_hash:await digest(snapshot)}
 quotes.set(t.task_id,quote)
 t.status='QUOTED'
 return quote
}
function split(items:Row[]){
 const amounts=new Map<string,number>()
 for(const item of items)amounts.set(item.org_id,(amounts.get(item.org_id)||0)+item.price)
 return Array.from(amounts,([org_id,amount])=>({org_id,amount}))
}
function available(){
 return 10000-orders.reduce((n,o)=>n+o.total_amount,0)
}
async function dispatch(url:string,body?:Row){
  const path=url.split('?')[0]
  const [,resource,id,action]=path.split('/')
  if(path==='/auth/login'){
    role=body!.username
    return {}
  }
  if(path==='/auth/me')return {username:'样例用户',role,user_id:role==='CLIENT'?task.user_id:role,org_id:role==='PROVIDER'?agent.org_id:role==='SUPERVISOR'?'ORG-004':'ORG-001'}
  if(resource==='organizations')return ['需求方企业','智数科技','智析科技','联盟监督中心'].map((name,i)=>({org_id:'ORG-00'+(i+1),name}))
  if(path==='/auth/logout')return {}
  if(resource==='files'&&body instanceof FormData){
    const file=body.get('file')
    if(!(file instanceof File))throw Error('请选择文件')
    const file_id=uid()
    uploads.set(file_id,await hash(await file.arrayBuffer()))
    return {file_id}
  }
  if(resource==='files')return new Blob(['仅用于演示下载交互，未生成真实成果。'])
  if(path==='/blockchain/overview')return {}
  if(resource==='agents'){
    if(action==='history')return {completed_count:0,success_count:0}
    if(!body)return agents
    if(role!=='PROVIDER')throw Error('只有服务提供方可以维护报价')
    if(!Number.isSafeInteger(body.price)||body.price<0)throw Error('报价必须为非负安全整数')
    if(!id)agents.push({...body,org_id:agent.org_id,agent_id:uid(),status:'AVAILABLE'})
    else {
      const own=agents.find(a=>a.agent_id===id&&a.org_id===agent.org_id)
      if(!own||action!=='price')throw Error('只能调整本组织的服务报价')
      own.price=body.price
    }
    return {}
  }
  if(resource==='tasks'){
    if(!id){
      if(!body)return tasks
      const created={...body,task_id:uid(),revision:1,status:'DRAFT',user_id:task.user_id}
      tasks.unshift(created)
      return created
    }
    const t=tasks.find(x=>x.task_id===id)!
    if(body&&(role!=='CLIENT'||t.order_id||!['DRAFT','QUOTED'].includes(t.status)))throw Error('当前任务不可修改')
    const q=quotes.get(id)
    if(!action){
      if(body)Object.assign(t,body,{revision:t.revision+1,status:'DRAFT'})
      return {...t}
    }
    switch(action){
      case 'plan':
        if(body?.revision!==t.revision)throw Error('任务版本已变化')
        return replan(t)
      case 'plans':return q?.task_revision===t.revision?[q]:[]
      case 'cancel':t.status='CANCELLED';return {}
      case 'confirm':{
        if(!q||q.status!=='QUOTED'||t.status!=='QUOTED'||q.task_revision!==t.revision||
           q.plan_id!==body?.plan_id||q.plan_hash!==body?.plan_hash||q.total_amount!==body?.total_amount||
           q.items.some((item:Row)=>priceOf(item)!==item.price))
          throw Error('报价已变化，请点击“重新规划”并核对新报价')
        if(q.total_amount>available())throw Error('可用积分不足')
        q.status='CONFIRMED'
        const oid=uid()
        Object.assign(t,{status:'REVIEWING',order_id:oid,review_id:uid()})
        orders.push({...order,task_id:id,order_id:oid,status:'REVIEWING',plan_id:q.plan_id,plan_hash:q.plan_hash,
          task_revision:q.task_revision,input_hashes:q.input_hashes,requirements_hash:q.requirements_hash,
          items:structuredClone(q.items),total_amount:q.total_amount,escrow_amount:q.total_amount})
        reviews.push({...review,task_id:id,task_title:t.title,order_id:oid,review_id:t.review_id,status:'OPEN',votes:[review.votes[0]]})
        return {order_id:oid}
      }
      case 'logs':return t.order_id?[{...event,task_id:id,seq:1}]:[]
      case 'subtasks':return execution.children
      case 'artifacts':return execution.children.flatMap(c=>c.outputs.map(a=>({...a,agent_id:c.agent_id})))
      case 'trace':return []
    }
  }
  if(resource==='reviews'){
    if(!id)return reviews
    const r=reviews.find(x=>x.review_id===id)!
    if(body){
      const current=orders.find(o=>o.order_id===r.order_id)
      if(current?.status!=='REVIEWING'||body.round!==r.round||body.artifact_manifest_hash!==r.artifact_manifest_hash||
         r.votes.some((v:Row)=>v.role===role)||!((role==='CLIENT'&&r.status==='OPEN')||(role==='SUPERVISOR'&&r.status==='DISPUTED')))
        throw Error('本轮不可重复投票或当前身份无权投票')
      r.votes.push({...body,role,voter_id:role})
      r.status=r.votes.filter((v:Row)=>v.decision===body.decision).length===2?
        (body.decision==='APPROVE'?'APPROVED':'REJECTED'):'DISPUTED'
      const t=tasks.find(x=>x.review_id===id)
      if(t&&r.status==='APPROVED'){
        t.status='COMPLETED'
        Object.assign(current,{status:'SETTLED',escrow_amount:0,review_id:id,
          settlement_tx_id:settlement.settlement_tx_id,distributions:split(current.items)})
      }
      if(t&&r.status==='REJECTED'&&r.round===1){
        // 首轮结束后只展示历史交付。样例没有调度器，不能自行产生第二轮清单。
        t.status='REVISING'
        current.status='REVISING'
      }
    }
    return r
  }
  if(resource==='orders')return orders.find(o=>o.order_id===id)
  if(resource==='wallet'&&role==='SUPERVISOR')throw Error('监督员没有积分账户')
  if(resource==='wallet'&&role==='PROVIDER'){
    const income=orders.flatMap(o=>(o.distributions||[]).filter((d:Row)=>d.org_id===agent.org_id)
      .map((d:Row)=>({tx_type:'INCOME',amount:d.amount,order_id:o.order_id,tx_id:o.settlement_tx_id})))
    if(id==='transactions')return income
    if(id==='escrows')return []
    return {available_balance:income.reduce((n,r)=>n+r.amount,0),frozen_balance:0}
  }
  if(path==='/wallet/escrows')return orders.filter(o=>o.escrow_amount)
  if(path==='/wallet/transactions')return orders.map(o=>({tx_type:o.status,amount:o.total_amount,tx_id:o.settlement_tx_id||o.escrow_tx_id}))
  if(path==='/wallet')return {available_balance:available(),frozen_balance:orders.reduce((n,o)=>n+o.escrow_amount,0)}
  if(resource==='blockchain')return {tx_id:action,status:'本地样例，未上链'}
  throw Error('暂无此样例')
}
