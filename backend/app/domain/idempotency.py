"""后端入口与网关写请求共用的幂等键格式。"""

IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
