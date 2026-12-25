from sqlalchemy import select

from backend.app.domain.common import Error
from backend.app.models import File


class InputBinding:
    def __init__(self, session):
        self.session = session

    def bind_inputs(self, task_id: str, owner_id: str, file_ids: list[str]) -> None:
        files = self.session.scalars(
            select(File).where(File.file_id.in_(file_ids))
            .order_by(File.file_id).with_for_update()
        ).all()
        if len(files) != len(file_ids):
            raise Error(404, "输入文件不存在", 7002)
        for file in files:
            if file.owner_id != owner_id:
                raise Error(403, "无权使用此文件", 7003)
            if file.task_id is not None and file.task_id != task_id:
                raise Error(409, "输入文件已关联任务", 7004)
        for file in files:
            file.task_id = task_id
        self.session.flush()
