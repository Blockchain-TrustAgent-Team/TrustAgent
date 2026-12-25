import { ref } from 'vue'

export type Row = Record<string, any>
export const sample = import.meta.env.DEV && location.search === '?sample'
export const token = ref(sessionStorage.getItem('jwt') || '')
export const segment = (value: string) => {
  if (!value || /^\.{1,2}$/.test(value)) throw Error('缺少有效编号')
  return encodeURIComponent(value)
}
export function clearSession() {
  token.value = ''
  sessionStorage.removeItem('jwt')
}

export async function api(path: string, body?: Row | FormData, method = body ? 'POST' : 'GET', download = false): Promise<any> {
  if (import.meta.env.DEV && sample) return (await import('./sample')).respond(path, body)
  const headers = new Headers({'X-Request-ID':crypto.randomUUID()})
  if (token.value && path !== '/auth/login') headers.set('Authorization','Bearer '+token.value)
  let payload: BodyInit | undefined
  let slot = ''
  if (body) {
    if (body instanceof FormData) payload = body
    else {
      headers.set('Content-Type','application/json')
      payload = JSON.stringify(body)
    }
    // 对同一会话中结果未知的写入复用原键，包括刷新页面后的重试。
    const signature = body instanceof FormData ? await Promise.all([...body].map(async ([k,v]) =>
      [k, typeof v === 'string' ? v : [v.name, Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await v.arrayBuffer())))]])) : payload
    if (path !== '/auth/login') {
      const bytes = new TextEncoder().encode(JSON.stringify([token.value,method,path,signature]))
      slot = 'retry:'+new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)).join('-')
    }
    const key = (slot && sessionStorage.getItem(slot)) || crypto.randomUUID()
    if (slot) sessionStorage.setItem(slot,key)
    headers.set('Idempotency-Key',key)
  }
  const res = await fetch('/api/v1'+path,{method,headers,body:payload,cache:'no-store',signal:AbortSignal.timeout(45000)})
  if (res.status === 401 && path !== '/auth/login') clearSession()
  if (download && res.ok) return res.blob()
  const obj = await res.json().catch(()=>null)
  if (slot && ((res.ok && obj?.code === 0 && res.status !== 202) || [400,403,404,422].includes(res.status))) sessionStorage.removeItem(slot)
  if (!res.ok || obj?.code !== 0) throw Error(res.status===403?'当前账户无权执行此操作':res.status===401?'请检查登录信息或重新登录':res.status === 409 ? obj?.message || '数据已变化，请刷新并重新核对方案或验收轮次' :
    obj?.message || (res.status===404 ? '业务接口尚未接入或资源不存在' : '请求失败 · HTTP '+res.status))
  return obj.data
}

export async function list(path:string):Promise<Row[]> {
  const rows:Row[]=[]
  let cursor=''
  do {
    const query='limit=50'+(cursor?'&cursor='+encodeURIComponent(cursor):'')
    const page = await api(path+(path.includes('?')?'&':'?')+query)
    rows.push(...(Array.isArray(page)?page:page.items))
    if (page.next_cursor && page.next_cursor===cursor) throw Error('分页游标重复')
    cursor=page.next_cursor
  } while(cursor)
  return rows
}
