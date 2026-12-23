"""10 号两个服务的 HTTP 边界。共享协议，分别加载服务身份与本地执行日志。"""
import asyncio
import hmac
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr

from shared.config import ROOT
from shared.agent_bindings import auto_bindings
from shared.service import create_service

from .data import Strict
from .jobs import Journal
from .transport import ID_PATTERN, Pending, Remote

ID = Annotated[str, Field(pattern=ID_PATTERN)]
Requirements = Annotated[list[Annotated[str, Field(max_length=2000)]], Field(max_length=50)]


class AuthorizedFiles(Strict):
    task_id: ID
    order_id: ID
    round: int = Field(ge=1, le=2)
    requirements: Requirements
    file_token: SecretStr | None = Field(default=None, exclude=True, max_length=4096)

    def grant(self, scope, identity):
        token = self.file_token.get_secret_value() if self.file_token else None
        if token and token.startswith("file1.") and not token.startswith(f"file1.{scope}.{identity}."):
            raise HTTPException(403, "文件授权不属于本次操作")
        return token


def key(request: Request):
    keys = request.headers.getlist("Idempotency-Key")
    if len(keys) != 1 or not re.fullmatch(r"[!-~]{1,128}", keys[0]):
        raise HTTPException(400, "请提供唯一的 Idempotency-Key")
    return keys[0]


def authorize(request: Request):
    tokens = [os.getenv(request.app.state.token_setting)]
    if request.method == "GET" and request.app.state.org == "ORG3":
        tokens.append(os.getenv("ORG3_AGENTS_TOKEN"))
    if not any(tokens):
        raise HTTPException(503, "尚未配置服务间调用令牌")
    auth = request.headers.getlist("Authorization")
    if len(auth) != 1 or not any(t and hmac.compare_digest(auth[0].encode(), ("Bearer " + t).encode())
                                 for t in tokens):
        raise HTTPException(401, "服务认证失败")
    if getattr(request.app.state.worker, "bindings_ready", True) is False:
        raise HTTPException(503, "等待平台登记目录同步")
    return request.app.state.worker


def response(request, data, status=200, code=0, message="success"):
    return JSONResponse({"code": code, "message": message, "data": data,
                         "request_id": request.state.request_id}, status_code=status)


def application(name, org, token_setting, worker_type, worker=None):
    app = create_service(name)
    app.state.org = org
    app.state.token_setting = token_setting
    code = 3001 if org == "ORG3" else 6001

    @app.middleware("http")
    async def limit_json(request, call_next):
        # 只接收有界 JSON 元数据，文件内容另走 04 的授权下载。
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if (not re.fullmatch("[0-9]{1,7}", length) or int(length) > 512 * 1024
                    or "transfer-encoding" in request.headers):
                request.state.request_id = str(uuid4())
                return response(request, None, 413, code, "请提交带长度且不超过 512 KiB 的 JSON")
        return await call_next(request)

    @asynccontextmanager
    async def lifespan(instance):
        root = Path(os.getenv(org + "_STORAGE_DIR") or ROOT / "storage" / org.lower())
        runner = worker or worker_type(Journal(root / "jobs.sqlite3"), Remote(org))
        instance.state.worker = runner

        async def recover():
            # 进程中止时仍是 RUNNING 的请求先恢复。已发交易仅查询，不重投。
            if getattr(runner, "bindings_ready", True):
                for identity in runner.store.active():
                    await asyncio.to_thread(runner.run, identity)
            while True:
                await asyncio.sleep(15)
                for identity in runner.store.active():
                    if getattr(runner, "bindings_ready", True) and runner.store.get(identity).get("submitted"):
                        await asyncio.to_thread(runner.run, identity)

        async with auto_bindings(runner):
            task = asyncio.create_task(recover())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if not worker:
                    runner.remote.close()

    app.router.lifespan_context = lifespan

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return response(request, None, 422, code, "请求字段、类型或范围不符合规范")

    @app.exception_handler(HTTPException)
    async def error(request, exc):
        return response(request, None, exc.status_code, code, str(exc.detail))

    @app.exception_handler(Pending)
    async def pending(request, exc):
        return response(request, None, 503, code, str(exc))

    return app
