import { createHash } from 'node:crypto'
import { check } from './errors'

function validUnicode(value: string): boolean {
  for (const char of value) {
    const cp = char.codePointAt(0)!
    if (cp >= 0xd800 && cp <= 0xdfff) return false
  }
  return true
}

// 直接拼接已排序的键，避免 JSON.stringify 将数字形式的键重新按数值排序。
export function canonical(value: unknown, depth = 0): string {
  check(depth <= 32, 'INVALID_ARGUMENT', 'JSON 嵌套过深')
  if (value === null) return 'null'
  if (typeof value === 'string') {
    check(validUnicode(value), 'INVALID_ARGUMENT', '字符串包含不完整的 Unicode 字符')
    return JSON.stringify(value)
  }
  if (typeof value === 'boolean') return JSON.stringify(value)
  if (typeof value === 'number') {
    check(Number.isSafeInteger(value), 'INVALID_ARGUMENT', 'JSON 数值必须是安全整数')
    return JSON.stringify(value)
  }
  if (Array.isArray(value)) return '[' + value.map(v => canonical(v, depth + 1)).join(',') + ']'
  check(typeof value === 'object' && value !== null
    && (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null),
    'INVALID_ARGUMENT', '只支持普通 JSON 对象')
  const obj = value as Record<string, unknown>
  return '{' + Object.keys(obj).sort().map(key => {
    check(/^[\x20-\x7e]+$/.test(key), 'INVALID_ARGUMENT', '字段名必须为 ASCII')
    return JSON.stringify(key) + ':' + canonical(obj[key], depth + 1)
  }).join(',') + '}'
}
export function digest(value: unknown): string {
  return createHash('sha256').update(canonical(value), 'utf8').digest('hex')
}
export function parseObject(json: string): Record<string, unknown> {
  check(typeof json === 'string' && Buffer.byteLength(json, 'utf8') <= 262144,
    'INVALID_ARGUMENT', '请求不能超过 256 KiB')
  let value: unknown
  try { value = JSON.parse(json) } catch { check(false, 'INVALID_ARGUMENT', '无效 JSON') }
  check(value !== null && typeof value === 'object' && !Array.isArray(value),
    'INVALID_ARGUMENT', '请求必须是 JSON 对象')
  canonical(value)
  return value as Record<string, unknown>
}
