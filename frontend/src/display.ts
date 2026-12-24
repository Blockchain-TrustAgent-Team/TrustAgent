import type { Row } from './api/client'
const labels = {
 task:{DRAFT:'草稿',PLANNING:'规划中',QUOTED:'待确认报价',CONFIRMING:'托管待确认',ESCROWED:'已托管',RUNNING:'执行中',REVIEWING:'验收中',REVISING:'重做中',COMPLETED:'已完成',CANCELLED:'已取消',REFUNDED:'已退款'},
 order:{CONFIRMING:'托管待确认',INVALID:'托管未生效',ESCROWED:'已托管',REVIEWING:'验收中',REVISING:'重做中',SETTLED:'已结算',REFUNDED:'已退款',PENDING:'待确认',UNKNOWN:'等待核验'},
 step:{PENDING:'等待执行',ACCEPTED:'已接单',REJECTED:'已拒单',RUNNING:'执行中',COMPLETED:'已完成',FAILED:'执行失败'},
 review:{OPEN:'待验收',DISPUTED:'等待监督员',APPROVED:'验收通过',REJECTED:'本轮未通过'},
 vote:{APPROVE:'同意',REJECT:'反对'},
 tx:{VALID:'已确认',INVALID:'验证未通过',PENDING:'等待确认',UNKNOWN:'等待核验'},
 agent:{RETIRED:'已下架',AVAILABLE:'可接单',BUSY:'忙碌',OFFLINE:'离线',DISABLED:'已停用',ACTIVE:'可用',INACTIVE:'未启用'},
 type:{ESCROW:'积分托管',ESCROWED:'积分托管',REVIEWING:'验收中',REVISING:'重做中',SETTLEMENT:'结算',SETTLED:'已结算',PAYMENT:'订单支付',REFUND:'退款',REFUNDED:'已退款',INCOME:'服务收入',EXPENSE:'支出',VOTE:'投票',EVIDENCE:'存证'},
 refund:{EXECUTION_FAILED:'执行失败',REVIEW_REJECTED:'第二轮验收未通过',SECOND_REVIEW_REJECTED:'第二轮验收未通过'},
 event:{TASK_PLANNING:'规划任务',AGENT_ACCEPTED:'智能体接单',PLAN_CREATED:'方案生成',ORDER_ESCROWED:'订单托管',EXECUTION_STARTED:'开始执行',AGENT_STARTED:'智能体启动',AGENT_PROGRESS:'更新执行进度',AGENT_COMPLETED:'智能体完成',AGENT_FAILED:'智能体失败',ARTIFACT_CREATED:'成果生成',EVIDENCE_COMMITTED:'成果存证',AI_REVIEW_COMPLETED:'AI 评审完成',VOTE_SUBMITTED:'验收投票',ORDER_SETTLED:'订单结算',ORDER_REFUNDED:'订单退款',TASK_COMPLETED:'任务完成',REVISION_REQUIRED:'首轮未通过，进入免费重做'},
 capability:{data_cleaning:'数据清洗',data_analysis:'数据分析',visualization:'图表生成',insight:'商业洞察',report:'报告撰写'}
}
export type Domain=keyof typeof labels
export function label(group:Domain,value?:string){
 const map:Record<string,string>=labels[group]
 return value&&Object.hasOwn(map,value)?map[value]:value&&/[\u4e00-\u9fa5]/.test(value)?value:'待核实'
}
export const short=(s?:string)=>!s?'—':s.length>18?s.slice(0,8)+'…'+s.slice(-6):s
export function transactionStatus(row:Row){
 const state=row.validation_status||row.tx_status||row.transaction_status||row.status
 return ['VALID','INVALID','PENDING','UNKNOWN'].includes(state)?state:undefined
}
export function transactionTitle(row:Row){
 const actions=Array.isArray(row.actions)?row.actions:[]
 if(actions.includes('ORDER_SETTLED'))return '验收投票与自动结算'
 if(actions.includes('ORDER_REFUNDED'))return '订单自动退款'
 const names:Record<string,string>={CreateOrderAndEscrow:'订单积分托管',SubmitEvidence:'交付成果存证',
  StartReview:'开启成果验收',SubmitVote:'提交验收投票',RecordFailure:'记录执行失败',
  RetireAgent:'下架智能体服务',RegisterAgent:'登记智能体服务',UpdateAgentPrice:'更新服务报价',InitializeFinance:'初始化积分钱包'}
 const operation=row.tx_type||actions.find((a:string)=>Object.hasOwn(names,a))
 return names[operation]||row.name||'链上操作'
}
export function transactionExplanation(row:Row){
 const actions=Array.isArray(row.actions)?row.actions:[]
 if(actions.includes('ORDER_SETTLED'))return '这笔交易同时记录验收投票和订单分账，结算无需另发交易。'
 if(actions.includes('ORDER_REFUNDED'))return '满足退款条件后，由合约在本笔交易中退回订单托管积分。'
 const descriptions:Record<string,string>={RetireAgent:'停止接收新订单，保留原智能体、历史订单和成果记录。',CreateOrderAndEscrow:'锁定本次购买的服务和报价，并冻结订单积分。',
  SubmitEvidence:'把交付文件的摘要登记上链，之后可核对文件是否被修改。',
  StartReview:'锁定本轮交付清单，等待买家验收；AI 意见仅供参考，争议时由人工监督员处理。',
  SubmitVote:'记录本轮验收意见；达到通过或退款条件时，合约自动处理订单。',
  RecordFailure:'记录经核验的子任务失败，作为重试和退款判断依据。'}
 return descriptions[row.tx_type||actions[0]]||'可展开链上凭证查看交易编号和核验信息。'
}
export function organizationName(user:Row,names:Record<string,string>={}){
 return names[user.org_id]||user.org_name||user.organization?.name||'组织名称暂不可用'
}
export function walletExplanation(type:string){
 const descriptions:Record<string,string>={ESCROW:'从可用积分转入冻结积分，尚未支付给服务方。',
  PAYMENT:'使用已冻结积分完成支付，不会再次扣减可用积分。',INCOME:'订单验收通过后，按锁定报价收到的服务收入。',
  REFUND:'订单退款，托管积分退回可用余额。'}
 return descriptions[type]||'查看链上凭证了解本笔记录。'
}
export function walletChanges(type:string,amount:number){
 const changes:Record<string,{account:string,sign:string,tone:string}[]>={
  ESCROW:[{account:'可用积分',sign:'−',tone:'decrease'},{account:'冻结积分',sign:'+',tone:'increase'}],
  REFUND:[{account:'可用积分',sign:'+',tone:'increase'},{account:'冻结积分',sign:'−',tone:'decrease'}],
  PAYMENT:[{account:'冻结积分',sign:'−',tone:'decrease'}],
  INCOME:[{account:'可用积分',sign:'+',tone:'increase'}],
 }
 return (changes[type]||[{account:'流水金额',sign:'',tone:'neutral'}]).map(change=>({
  ...change,text:`${change.account} ${change.sign}${amount} 积分`,
 }))
}
export function accountName(user:Row){
 const name=user.display_name||user.username
 if(name&&!/^USR-/.test(name))return name
 return ({CLIENT:'买家用户',PROVIDER:'服务提供方',SUPERVISOR:'监督员'} as Row)[user.role]||'当前用户'
}
export function executionTiming(node:Row,logs:Row[]){
 const starts=logs.filter(e=>e.event_type==='AGENT_STARTED'&&e.payload?.subtask_id===node.subtask_id
  &&(!node.round||e.payload.round===node.round)&&(!node.attempt||e.payload.attempt===node.attempt))
 const start=starts.sort((a,b)=>b.seq-a.seq)[0]
 if(!start)return {}
 const terminal=logs.find(e=>e.execution_id===start.execution_id&&['AGENT_COMPLETED','AGENT_FAILED'].includes(e.event_type))
 return {execution_id:start.execution_id,round:start.payload.round,attempt:start.payload.attempt,
  started_at:start.occurred_at,ended_at:terminal?.occurred_at}
}
export function time(value?:string){
 if(!value||isNaN(Date.parse(value)))return '—'
 return new Date(value).toLocaleString('zh-CN',{hour12:false})
}
export function artifactName(a:Row){
 const names:Record<string,string>={cleaned_table:'清洗后的数据表',analysis:'统计分析结果',chart:'统计图表',insight:'商业洞察与经营建议',report:'综合分析报告',change_log:'数据清洗修改记录'}
 const kind=a.kind||({cleaned:'cleaned_table',changes:'change_log',monthly:'chart'} as Row)[a.filename?.split('.')[0]]||a.filename?.split('.')[0]
 return a.display_name||a.title||names[kind]||'交付成果'
}
export function matchArtifact(a:Row,files:Row[]){
 const f=files.find(x=>x.artifact_id===a.artifact_id&&x.version===a.version&&(!x.sha256||!a.sha256||x.sha256===a.sha256))
 return {...f,...a}
}
export const artifactKey=(a:Row)=>a.artifact_id+':'+a.version
export const revising=(task:Row,order?:Row)=>task.status==='REVISING'||order?.status==='REVISING'
export const unresolved=(r?:Row)=>!!r&&['PENDING','UNKNOWN','INVALID'].includes(transactionStatus(r))

