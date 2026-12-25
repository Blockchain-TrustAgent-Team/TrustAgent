"""流程控制只在依赖服务就绪后启动。"""
from unittest.mock import Mock

import pytest

import dev


def test_workflow_waits_for_every_service(monkeypatch):
    checked = []
    def healthy(client, url, name):
        checked.append(name)
        return True
    monkeypatch.setattr(dev, "health_ok", healthy)
    dev.wait_for_workflow([Mock(poll=lambda: None)])
    assert set(checked) == set(dev.PORTS)


def test_workflow_rejects_exited_process():
    with pytest.raises(SystemExit, match="exited"):
        dev.wait_for_workflow([Mock(poll=lambda: 1)])


def test_workflow_rejects_unavailable_dependency(monkeypatch):
    ticks = iter([0, 46])
    monkeypatch.setattr(dev.time, "monotonic", lambda: next(ticks))
    with pytest.raises(SystemExit, match="unavailable"):
        dev.wait_for_workflow([Mock(poll=lambda: None)])
