"""
任务路由 WebSocket 行为测试。

Description:
    通过公开 WebSocket 入口（TestClient.websocket_connect）验证任务路由的
    鉴权失败、scope 不足、初始状态与 agent_logs 推送、终态关闭、任务不存在提示、
    订阅事件转发、畸形事件与客户端断连清理等外部可观察行为。
    Redis 与 TaskManager 用公开依赖替身隔离，不接真实 Redis/DB。
@author ganjianfei
@version 1.0.0
2026-12-31
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from main import app
from starlette.websockets import WebSocketDisconnect

from src.api import deps as api_deps
from src.api.router import tasks as tasks_router
from src.api.service import redis_client as redis_service
from src.config.settings import get_settings

WS_URL = "/api/v1/tasks/{task_id}/ws"
TASK_URL = "/api/v1/tasks/{task_id}"
TASK_STATUS_URL = "/api/v1/tasks/{task_id}/status"

WS_FAKE_TOKEN = "ws-test-token"


# --------------------------------------------------------------------------- #
# 替身
# --------------------------------------------------------------------------- #


class FakePubSub:
    """Redis PubSub 替身：按序返回预置消息并记录是否已关闭。"""

    def __init__(self, messages: list[dict[str, Any]] | None = None) -> None:
        self.messages = list(messages or [])
        self.closed = False

    async def get_message(
        self, ignore_subscribe_messages: bool = True, timeout: float = 1.0
    ) -> dict[str, Any] | None:
        if self.messages:
            return self.messages.pop(0)
        return None

    async def close(self) -> None:
        self.closed = True


class FakeRedis:
    """Redis 客户端替身：记录订阅参数并返回预置 PubSub。"""

    def __init__(self, pubsub: FakePubSub) -> None:
        self.pubsub = pubsub
        self.subscriptions: list[tuple[str, str]] = []

    async def subscribe_task_events(self, task_id: str, *, tenant_id: str) -> FakePubSub:
        self.subscriptions.append((task_id, tenant_id))
        return self.pubsub


class FakeTaskManager:
    """任务管理器替身：返回预置状态与详情，可模拟任务不存在。"""

    def __init__(
        self,
        status_data: dict[str, Any] | None = None,
        detail: dict[str, Any] | None = None,
        missing: bool = False,
    ) -> None:
        self.status_data = status_data or {}
        self.detail = detail or {}
        self.missing = missing

    async def get_task_status(
        self, task_id: str, redis: object, *, tenant_id: str
    ) -> dict[str, Any]:
        if self.missing:
            raise ValueError(f"任务不存在: {task_id}")
        return dict(self.status_data)

    async def get_task_detail(
        self, task_id: str, redis: object, *, tenant_id: str
    ) -> dict[str, Any]:
        if self.missing:
            raise ValueError(f"任务不存在: {task_id}")
        return dict(self.detail)


# --------------------------------------------------------------------------- #
# 夹具与辅助函数
# --------------------------------------------------------------------------- #


@pytest.fixture
def client() -> TestClient:
    """基于真实 FastAPI 应用的测试客户端。"""
    return TestClient(app)


@pytest.fixture
def auth_enabled(monkeypatch: pytest.MonkeyPatch) -> Generator[str, None, None]:
    """开启鉴权并注册一个仅有 products:read scope 的 token 注册表。"""
    registry = json.dumps(
        [
            {
                "token_hash": hashlib.sha256(WS_FAKE_TOKEN.encode()).hexdigest(),
                "tenant_id": "tenant-ws",
                "user_id": "user-ws",
                "scopes": ["products:read"],
            }
        ]
    )
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("AUTH_API_TOKENS_JSON", registry)
    monkeypatch.setenv("AUTH_ALLOW_WS_QUERY_TOKEN", "true")
    get_settings.cache_clear()
    yield WS_FAKE_TOKEN
    get_settings.cache_clear()


def _wire_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    *,
    task_manager: FakeTaskManager,
    pubsub: FakePubSub | None = None,
) -> FakeRedis:
    """把任务路由依赖的 Redis 与任务管理器替换为公开替身。"""
    redis = FakeRedis(pubsub or FakePubSub())
    monkeypatch.setattr(redis_service, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(api_deps, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(tasks_router, "get_task_manager", lambda: task_manager)
    return redis


def _status_payload(task_status: str = "running") -> dict[str, Any]:
    """构造任务状态响应数据。"""
    return {
        "task_id": "task-1",
        "status": task_status,
        "progress": 40.0,
        "current_step": "visual_designer",
        "completed_steps": [],
        "created_at": "2026-12-31T10:00:00",
        "updated_at": "2026-12-31T10:05:00",
    }


def _detail_payload(
    task_status: str = "running", agent_logs: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """构造任务详情响应数据。"""
    return {
        "task_id": "task-1",
        "product_id": "prod-1",
        "task_type": "image_and_video",
        "status": task_status,
        "progress": 40.0,
        "current_step": "visual_designer",
        "completed_steps": [],
        "agent_logs": agent_logs or [],
        "created_at": "2026-12-31T10:00:00",
        "updated_at": "2026-12-31T10:05:00",
    }


def _wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> bool:
    """轮询等待条件成立（客户端同步线程，不阻塞服务端事件循环）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# --------------------------------------------------------------------------- #
# 鉴权与 scope
# --------------------------------------------------------------------------- #


class TestWebSocketAccessControl:
    """WebSocket 入口鉴权与 scope 校验。"""

    def test_missing_token_closes_with_policy_violation(
        self, client: TestClient, auth_enabled: str
    ) -> None:
        """未携带 token 时以 1008 关闭且不完成握手。"""
        with (
            pytest.raises(WebSocketDisconnect) as exc_info,
            client.websocket_connect(WS_URL.format(task_id="task-1")),
        ):
            pass  # pragma: no cover - 握手阶段即被拒绝
        assert exc_info.value.code == status.WS_1008_POLICY_VIOLATION
        assert exc_info.value.reason == "鉴权失败"

    def test_insufficient_scope_closes_with_policy_violation(
        self, client: TestClient, auth_enabled: str
    ) -> None:
        """token 缺少 tasks scope 时以 1008 关闭。"""
        headers = {"Authorization": f"Bearer {auth_enabled}"}
        with (
            pytest.raises(WebSocketDisconnect) as exc_info,
            client.websocket_connect(WS_URL.format(task_id="task-1"), headers=headers),
        ):
            pass  # pragma: no cover - 握手阶段即被拒绝
        assert exc_info.value.code == status.WS_1008_POLICY_VIOLATION
        assert exc_info.value.reason == "Forbidden"


# --------------------------------------------------------------------------- #
# 初始快照与生命周期
# --------------------------------------------------------------------------- #


class TestWebSocketInitialSnapshot:
    """连接建立后的初始状态与 agent_logs 推送。"""

    def test_running_task_streams_status_and_agent_logs(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """运行中任务先推状态，再按 agent_logs 推状态变更与日志更新。"""
        logs = [
            {"step": "creative_planner", "status": "completed", "detail": "ok"},
            {"step": "visual_designer", "status": "running"},
        ]
        task_manager = FakeTaskManager(
            status_data=_status_payload("running"),
            detail=_detail_payload("running", logs),
        )
        pubsub = FakePubSub()
        redis = _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="task-1")) as ws:
            assert ws.receive_json() == _status_payload("running")
            assert ws.receive_json() == {
                "type": "agent_status_change",
                "agent_name": "creative_planner",
                "status": "completed",
            }
            assert ws.receive_json() == {"type": "agent_log_update", "agent_log": logs[0]}
            assert ws.receive_json() == {
                "type": "agent_status_change",
                "agent_name": "visual_designer",
                "status": "running",
            }

        assert redis.subscriptions == [("task-1", "dev")]
        assert pubsub.closed

    @pytest.mark.parametrize("terminal_status", ["completed", "failed", "cancelled"])
    def test_terminal_task_sends_snapshot_then_closes(
        self,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        terminal_status: str,
    ) -> None:
        """终态任务推完初始快照后主动关闭连接。"""
        logs = [{"step": "finalize", "status": terminal_status}]
        task_manager = FakeTaskManager(
            status_data=_status_payload(terminal_status),
            detail=_detail_payload(terminal_status, logs),
        )
        pubsub = FakePubSub()
        _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="task-1")) as ws:
            assert ws.receive_json() == _status_payload(terminal_status)
            assert ws.receive_json() == {
                "type": "agent_status_change",
                "agent_name": "finalize",
                "status": terminal_status,
            }
            if terminal_status in ("completed", "failed"):
                assert ws.receive_json() == {"type": "agent_log_update", "agent_log": logs[0]}
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == status.WS_1000_NORMAL_CLOSURE
        assert pubsub.closed

    def test_missing_task_sends_error_and_closes(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """任务不存在时发送错误消息并关闭连接。"""
        task_manager = FakeTaskManager(missing=True)
        pubsub = FakePubSub()
        _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="missing")) as ws:
            assert ws.receive_json() == {"error": "任务不存在"}
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == status.WS_1000_NORMAL_CLOSURE
        assert pubsub.closed


# --------------------------------------------------------------------------- #
# 事件转发与清理
# --------------------------------------------------------------------------- #


class TestWebSocketSubscriptionForwarding:
    """Redis 频道事件转发与断开清理。"""

    def test_forwards_pubsub_events_and_cleans_up_on_disconnect(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """非 message 事件被忽略，message 事件原样转发；客户端断开后关闭订阅。"""
        event = {"type": "progress_update", "task_id": "task-1", "progress": 80.0}
        pubsub = FakePubSub(
            messages=[
                {"type": "subscribe"},
                {"type": "message", "data": json.dumps(event)},
            ]
        )
        task_manager = FakeTaskManager(
            status_data=_status_payload("running"),
            detail=_detail_payload("running"),
        )
        redis = _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="task-1")) as ws:
            assert ws.receive_json() == _status_payload("running")
            assert ws.receive_json() == event
            ws.close()
            assert _wait_until(lambda: pubsub.closed)

        assert redis.subscriptions == [("task-1", "dev")]
        assert pubsub.closed

    def test_malformed_event_payload_closes_connection(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """事件负载不是合法 JSON 时连接被清理关闭，而非挂死。"""
        pubsub = FakePubSub(messages=[{"type": "message", "data": "{not-json"}])
        task_manager = FakeTaskManager(
            status_data=_status_payload("running"),
            detail=_detail_payload("running"),
        )
        _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="task-1")) as ws:
            assert ws.receive_json() == _status_payload("running")
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == status.WS_1000_NORMAL_CLOSURE
        assert pubsub.closed

    def test_pubsub_failure_closes_connection(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """订阅轮询抛异常时连接被清理关闭。"""

        class BrokenPubSub(FakePubSub):
            async def get_message(
                self, ignore_subscribe_messages: bool = True, timeout: float = 1.0
            ) -> dict[str, Any] | None:
                raise ConnectionError("redis down")

        pubsub = BrokenPubSub()
        task_manager = FakeTaskManager(
            status_data=_status_payload("running"),
            detail=_detail_payload("running"),
        )
        _wire_dependencies(monkeypatch, task_manager=task_manager, pubsub=pubsub)

        with client.websocket_connect(WS_URL.format(task_id="task-1")) as ws:
            assert ws.receive_json() == _status_payload("running")
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_json()
            assert exc_info.value.code == status.WS_1000_NORMAL_CLOSURE
        assert pubsub.closed


# --------------------------------------------------------------------------- #
# 同路由的 HTTP 成功路径（依赖 get_task_manager_dep 与 TaskManager 成功返回）
# --------------------------------------------------------------------------- #


class TestTaskHttpRoutesSuccess:
    """任务详情/状态 HTTP 成功路径。"""

    def test_get_task_detail_returns_payload(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """任务详情接口返回序列化后的任务数据。"""
        task_manager = FakeTaskManager(detail=_detail_payload("running"))
        _wire_dependencies(monkeypatch, task_manager=task_manager)

        resp = client.get(TASK_URL.format(task_id="task-1"))

        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["task_id"] == "task-1"
        assert body["data"]["product_id"] == "prod-1"
        assert body["data"]["agent_logs"] == []

    def test_get_task_status_returns_payload(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """任务状态接口返回序列化后的状态数据。"""
        task_manager = FakeTaskManager(status_data=_status_payload("running"))
        _wire_dependencies(monkeypatch, task_manager=task_manager)

        resp = client.get(TASK_STATUS_URL.format(task_id="task-1"))

        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["task_id"] == "task-1"
        assert body["data"]["status"] == "running"
        assert body["data"]["progress"] == 40.0
