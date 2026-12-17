import type { Row } from './api/client'
const labels = {
 task:{DRAFT:'草稿',PLANNING:'规划中',QUOTED:'待确认报价',CONFIRMING:'托管待确认',ESCROWED:'已托管',RUNNING:'执行中',REVIEWING:'验收中',REVISING:'重做中',COMPLETED:'已完成',CANCELLED:'已取消',REFUNDED:'已退款'},
 order:{ESCROWED:'已托管',REVIEWING:'验收中',REVISING:'重做中',SETTLED:'已结算',REFUNDED:'已退款',PENDING:'待确认',UNKNOWN:'等待核验'},
 step:{PENDING:'等待执行',ACCEPTED:'已接单',REJECTED:'已拒单',RUNNING:'执行中',COMPLETED:'已完成',FAILED:'执行失败'},
 review:{OPEN:'待验收',DISPUTED:'等待监督员',APPROVED:'验收通过',REJECTED:'本轮未通过'},
 vote:{APPROVE:'同意',REJECT:'反对'},
 tx:{VALID:'有效',INVALID:'无效',PENDING:'等待确认',UNKNOWN:'等待核验'},
 agent:{AVAILABLE:'可接单',BUSY:'忙碌',OFFLINE:'离线',DISABLED:'已停用',ACTIVE:'可用',INACTIVE:'未启用'},
 type:{ESCROW:'积分托管',ESCROWED:'积分托管',REVIEWING:'验收中',REVISING:'重做中',SETTLEMENT:'结算',SETTLED:'已结算',REFUND:'退款',REFUNDED:'已退款',INCOME:'收入',EXPENSE:'支出',VOTE:'投票',EVIDENCE:'存证'},
 refund:{EXECUTION_FAILED:'执行失败',REVIEW_REJECTED:'第二轮验收未通过',SECOND_REVIEW_REJECTED:'第二轮验收未通过'},
 event:{TASK_PLANNING:'规划任务',AGENT_ACCEPTED:'智能体接单',PLAN_CREATED:'方案生成',ORDER_ESCROWED:'订单托管',EXECUTION_STARTED:'开始执行',AGENT_STARTED:'智能体启动',AGENT_PROGRESS:'更新执行进度',AGENT_COMPLETED:'智能体完成',AGENT_FAILED:'智能体失败',ARTIFACT_CREATED:'成果生成',EVIDENCE_COMMITTED:'成果存证',AI_REVIEW_COMPLETED:'AI 评审完成',VOTE_SUBMITTED:'验收投票',ORDER_SETTLED:'订单结算',ORDER_REFUNDED:'订单退款',TASK_COMPLETED:'任务完成'},
 capability:{data_cleaning:'数据清洗',data_analysis:'数据分析',visualization:'图表生成',insight:'商业洞察',report:'报告撰写'}
}
export type Domain=keyof typeof labels
export function label(group:Domain,value?:string){
 const map:Record<string,string>=labels[group]
 return value&&Object.hasOwn(map,value)?map[value]:value&&/[\u4e00-\u9fa5]/.test(value)?value:'待核实'
}
export const short=(s?:string)=>!s?'—':s.length>18?s.slice(0,8)+'…'+s.slice(-6):s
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
export const unresolved=(r?:Row)=>['PENDING','UNKNOWN','INVALID'].includes(r?.tx_status||r?.transaction_status||r?.status)

