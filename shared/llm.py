"""共享 OpenAI 兼容 JSON 调用封装。仅传文本，不运行模型代码或工具。"""
import asyncio
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import ValidationError


class ModelError(Exception):
    def __init__(self, message, *, http_status=None, validation_errors=()):
        super().__init__(message)
        self.http_status = http_status
        self.validation_errors = tuple(validation_errors)


def validation_summary(exc, schema):
    # 不输出 input/msg/任意 extra 键：这些位置可能含模型原文或凭证。
    names = set()
    def collect(value):
        if isinstance(value, dict):
            names.update(value.get('properties', {}))
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    collect(schema.model_json_schema())
    reasons = {'missing': '缺少字段', 'extra_forbidden': '多余字段',
               'literal_error': '枚举值不符合约定', 'string_too_long': '文本过长',
               'string_too_short': '文本为空或过短', 'int_parsing': '应为整数',
               'int_type': '应为整数', 'less_than_equal': '超过数值上限',
               'greater_than_equal': '低于数值下限', 'too_long': '项目过多',
               'too_short': '项目不足'}
    result = []
    for error in exc.errors(include_input=False, include_url=False)[:5]:
        path = '.'.join(str(p) if isinstance(p, int) or p in names else '<extra>'
                        for p in error['loc']) or '<root>'
        result.append(path + ': ' + reasons.get(error['type'], '类型或结构不符合约定'))
    return result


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

    async def generate(self, system, content, schema, *, max_tokens=1000):
        if not all((self.base_url, self.model, self.api_key)):
            raise ModelError("请配置 LLM_BASE_URL、LLM_MODEL、LLM_API_KEY")
        response = await asyncio.to_thread(
            json_request, self.base_url + "/chat/completions", token=self.api_key, method="POST", timeout=self.timeout,
            body={"model": self.model, "temperature": 0, "max_tokens": max_tokens,
                  "response_format": {"type": "json_object"}, "messages": [
                      {"role": "system", "content": system + "\nJSON Schema: " + json.dumps(schema.model_json_schema())},
                      {"role": "user", "content": json.dumps(content, ensure_ascii=False)}]},
        )
        try:
            choice = response['choices'][0]
            if choice.get('finish_reason') == 'length':
                raise ModelError('模型输出不符合结构化协议', validation_errors=['response: 输出达到 token 上限，内容被截断'])
            raw = choice['message']['content']
            result = schema.model_validate(json.loads(raw))
            usage = response.get("usage", {})
            return result, {"model": self.model, "temperature": 0, "usage": usage}
        except ValidationError as exc:
            raise ModelError('模型输出不符合结构化协议', validation_errors=validation_summary(exc, schema)) from None
        except json.JSONDecodeError as exc:
            raise ModelError('模型输出不符合结构化协议', validation_errors=[f'response: 非法 JSON（行 {exc.lineno}，列 {exc.colno}）']) from None
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError('模型输出不符合结构化协议', validation_errors=['response: 缺少有效的模型文本响应']) from None
