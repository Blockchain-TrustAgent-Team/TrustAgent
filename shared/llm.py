"""共享 OpenAI 兼容 JSON 调用封装。仅传文本，不运行模型代码或工具。"""
import asyncio
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class ModelError(Exception):
    def __init__(self, message, *, http_status=None):
        super().__init__(message)
        self.http_status = http_status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def json_request(url, *, token, method="GET", body=None, key=None, timeout=20, limit=2_000_000):
    parsed = urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password
            or (parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"))):
        raise ModelError("服务地址必须为 HTTPS 或本机 HTTP，且不得包含凭证")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf8")
        headers["Content-Type"] = "application/json"
    if key:
        headers["Idempotency-Key"] = key
        headers["X-Request-ID"] = key
    # 禁止跨地址重定向携带凭证；内网服务不读取系统代理。
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(Request(url, data=data, headers=headers, method=method), timeout=timeout) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ModelError("响应超过大小限制")
        return json.loads(raw)
    except HTTPError as exc:
        raise ModelError(f"远端 HTTP {exc.code}", http_status=exc.code) from None
    except (URLError, OSError, ValueError) as exc:
        raise ModelError("服务超时、不可达或返回非法 JSON") from None


class JsonModel:
    def __init__(self, base_url=None, model=None, api_key=None, timeout=45):
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "")).rstrip("/")
        self.model = model or os.getenv("LLM_MODEL", "")
        self.api_key = api_key or os.getenv("LLM_API_KEY", "")
        self.timeout = timeout

    async def generate(self, system, content, schema):
        if not all((self.base_url, self.model, self.api_key)):
            raise ModelError("请配置 LLM_BASE_URL、LLM_MODEL、LLM_API_KEY")
        response = await asyncio.to_thread(
            json_request, self.base_url + "/chat/completions", token=self.api_key, method="POST", timeout=self.timeout,
            body={"model": self.model, "temperature": 0, "max_tokens": 1000,
                  "response_format": {"type": "json_object"}, "messages": [
                      {"role": "system", "content": system + "\nJSON Schema: " + json.dumps(schema.model_json_schema())},
                      {"role": "user", "content": json.dumps(content, ensure_ascii=False)}]},
        )
        try:
            result = schema.model_validate(json.loads(response["choices"][0]["message"]["content"]))
            usage = response.get("usage", {})
            return result, {"model": self.model, "temperature": 0, "usage": usage}
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError("模型输出不符合结构化协议") from None
