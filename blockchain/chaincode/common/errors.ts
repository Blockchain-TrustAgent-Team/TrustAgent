export type ErrorCode =
  | 'INVALID_ARGUMENT' | 'FORBIDDEN' | 'NOT_FOUND' | 'CONFLICT'
  | 'INVALID_STATE' | 'PRICE_CHANGED' | 'HASH_MISMATCH'
  | 'DEPENDENCY_UNAVAILABLE' | 'INTEGRATION_ERROR'

export class ChaincodeError extends Error {
  constructor(public readonly code: ErrorCode, message: string) {
    super(JSON.stringify({ error: code, message }))
    this.name = 'ChaincodeError'
  }
}
export function check(condition: unknown, code: ErrorCode, message: string): asserts condition {
  if (!condition) throw new ChaincodeError(code, message)
}
