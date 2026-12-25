"""独立 Org4 接口，评审委托只来自已认证平台服务。"""
from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import Field, model_validator

from ai.org3_agents.api import (
    ID,
    AuthorizedFiles,
    application,
    authorize,
    key,
    response,
)
from ai.org3_agents.data import Digest, Strict, canonical, sha256

from .service import Reviewer, public

caller = Depends(authorize)


class Original(Strict):
    file_id: ID
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\:\x00-\x1f]+$")
    sha256: Digest


class Entry(Strict):
    artifact_id: ID
    version: int = Field(ge=1, le=2**31)
    sha256: Digest


class Review(AuthorizedFiles):
    review_id: ID
    description: str = Field(min_length=1, max_length=8000)
    requirements_hash: Digest
    input_files: list[Original] = Field(min_length=1, max_length=1)
    manifest: list[Entry] = Field(min_length=1, max_length=6)
    artifact_manifest_hash: Digest
    file_ids: dict[ID, ID] = Field(max_length=6)

    @model_validator(mode="after")
    def verify_inputs(self):
        ids = [row.artifact_id for row in self.manifest]
        file_ids = set(self.file_ids.values())
        if (len(set(ids)) != len(ids) or set(ids) != self.file_ids.keys()
                or len(file_ids) != len(ids) or self.input_files[0].file_id in file_ids):
            raise ValueError("清单、原件和文件映射不匹配")
        self.manifest.sort(key=lambda row: (row.artifact_id, row.version))
        if sha256(canonical([row.model_dump() for row in self.manifest])) != self.artifact_manifest_hash:
            raise ValueError("验收清单摘要错误")
        if sha256(canonical({"description": self.description, "requirements": self.requirements})) != self.requirements_hash:
            raise ValueError("需求摘要错误")
        return self


def create_app(service=None):
    app = application("ai-reviewer", "ORG4", "AI_REVIEWER_TOKEN", Reviewer, service)
    router = APIRouter(prefix="/api/v1")

    @router.post("/reviews", status_code=202)
    def submit(request: Request, body: Review, background: BackgroundTasks, service=caller):
        token = body.grant("review", body.review_id)
        job = service.accept(body.model_dump(), key(request))
        if job["status"] == "COMPLETED":
            return response(request, public(job))
        background.add_task(service.run, body.review_id, token)
        return response(request, public(job), 202)

    @router.get("/reviews/{review_id}")
    def get_review(request: Request, review_id: ID, background: BackgroundTasks, service=caller):
        job = service.store.get(review_id)
        if job.get("submitted") and job["status"] == "PENDING":
            background.add_task(service.run, review_id)
        return response(request, public(job))

    @router.post('/reviews/{review_id}/retry')
    def retry(request: Request, review_id: ID, service=caller):
        # 仅解除格式失败暂停；后端仍沿用原请求、幂等键和新文件授权发起处理。
        return response(request, public(service.retry_format(review_id)))

    app.include_router(router)
    return app


app = create_app()
