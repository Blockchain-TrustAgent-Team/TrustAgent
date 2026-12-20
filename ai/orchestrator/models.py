"""08 服务边界；模型输出不得携带工具、价格、路由或签名身份。"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

MAX_POINTS = 2**53 - 1
ID = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Capability = Literal["data_cleaning", "data_analysis", "visualization", "insight", "report"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class File(Body):
    file_id: ID
    filename: str = Field(min_length=1, max_length=255)
    sha256: Hash


class PlanRequest(Body):
    task_id: ID
    plan_id: ID
    task_revision: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=8000)
    requirements: list[Annotated[str, Field(max_length=2000)]] = Field(max_length=50)
    input_files: list[File] = Field(min_length=1, max_length=10)
    file_token: SecretStr | None = Field(default=None, exclude=True, max_length=4096)


class Part(Body):
    subtask_id: ID
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=4096)
    capability: Capability
    dependencies: list[ID] = Field(max_length=5)
    accepted: bool
    agent_id: ID | None = None
    org_id: ID | None = None
    price: int | None = Field(default=None, ge=0, le=MAX_POINTS)
    reason: str | None = Field(default=None, max_length=1024)


class LockedPlan(PlanRequest):
    subtasks: list[Part] = Field(min_length=1, max_length=5)
    plan_hash: Hash
    total_amount: int = Field(ge=0, le=MAX_POINTS)


class ExecuteRequest(Body):
    execution_id: ID
    task_id: ID
    plan_id: ID
    order_id: ID
    round: Literal[1, 2]
    escrow_tx_id: ID
    plan: LockedPlan
    input_files: list[File] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def same_snapshot(self):
        if (self.task_id != self.plan.task_id or self.plan_id != self.plan.plan_id
                or self.input_files != self.plan.input_files):
            raise ValueError("任务、方案或输入文件与锁定快照不一致")
        return self


class RetryRequest(Body):
    round: Literal[1, 2]
    subtask_id: ID
    reason: str = Field(min_length=1, max_length=1024)


class ReviseRequest(Body):
    execution_id: ID | None = None
    round: Literal[2]
    subtask_id: ID | None = None
    subtask_ids: list[ID] | None = Field(default=None, min_length=1, max_length=5)
    reason: str = Field(min_length=1, max_length=1024)
    review_id: ID

    @model_validator(mode="after")
    def one_selector(self):
        if (self.subtask_id is None) == (self.subtask_ids is None):
            raise ValueError("subtask_id 与 subtask_ids 必须且只能传一个")
        return self


class Intent(Body):
    capabilities: list[Capability] = Field(min_length=1, max_length=5)


class Offer(Body):
    agent_id: ID
    subtask_id: ID
    accepted: bool
    quoted_price: int | None = Field(default=None, ge=0, le=MAX_POINTS)
    reason: str = Field(default="", max_length=1024)


class Artifact(Body):
    artifact_id: ID
    file_id: ID
    sha256: Hash
    kind: Literal["cleaned_table", "change_log", "analysis", "chart", "insight", "report"]
    version: int = Field(ge=1)
    filename: str | None = Field(default=None, max_length=255)
    tx_id: ID | None = None
