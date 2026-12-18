import { check } from './errors'

export type Payload = Record<string, unknown>
export function object(value: unknown): Payload {
  check(value !== null && typeof value === 'object' && !Array.isArray(value), 'INVALID_ARGUMENT', '需要对象')
  return value as Payload
}
export function fields(p: Payload, required: string[], optional: string[] = []): void {
  check(required.every(k => Object.hasOwn(p, k)), 'INVALID_ARGUMENT', '缺少必填字段')
  check(Object.keys(p).every(k => required.includes(k) || optional.includes(k)),
    'INVALID_ARGUMENT', '包含未声明字段（签名角色不能通过请求指定）')
}
export function text(value: unknown, name: string, max = 128, allowEmpty = false): string {
  check(typeof value === 'string' && value.length <= max && (allowEmpty || value.trim().length > 0),
    'INVALID_ARGUMENT', `${name} 必须为有效字符串，最长 ${max}`)
  return value
}
export function id(value: unknown, name = 'id'): string {
  const result = text(value, name, 64)
  check(/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(result), 'INVALID_ARGUMENT', `${name} 格式错误`)
  return result
}
export function integer(value: unknown, name: string, min = 0, max = Number.MAX_SAFE_INTEGER): number {
  check(typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max,
    'INVALID_ARGUMENT', `${name} 超出整数范围`)
  return value
}
export function hash(value: unknown): string {
  check(typeof value === 'string' && /^[a-f0-9]{64}$/.test(value), 'INVALID_ARGUMENT', '摘要必须是 64 位小写十六进制')
  return value
}
export function array(value: unknown, name: string, min = 0, max = 200): unknown[] {
  check(Array.isArray(value) && value.length >= min && value.length <= max,
    'INVALID_ARGUMENT', `${name} 数量必须在 ${min} 到 ${max} 之间`)
  return value
}
export function unique<T>(values: T[], name: string): T[] {
  check(new Set(values).size === values.length, 'INVALID_ARGUMENT', `${name} 不能重复`)
  return values
}
export const REQUIRED_KINDS: Readonly<Record<string, readonly string[]>> = Object.freeze({
  data_cleaning: ['cleaned_table', 'change_log'], data_analysis: ['analysis'],
  visualization: ['chart'], insight: ['insight'], report: ['report'],
})
export function capability(value: unknown): string {
  const result = text(value, 'capability', 64)
  check(Object.hasOwn(REQUIRED_KINDS, result), 'INVALID_ARGUMENT', '未知服务能力')
  return result
}
