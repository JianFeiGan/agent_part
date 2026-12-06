"""刊登推送 API 测试。

推送端点只做「解析请求 → 调 ListingRelease → 映射响应」，
状态校验与平台解析的判断全部在 ``ListingRelease`` 接口内（见
``tests/test_graph/test_listing_release.py``）。因此本文件在
``listing_push._release`` 这个接缝上打桩，断言端点的传参与响应映射。
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from main import app

from src.agents.listing_platform_adapter import PushResult
from src.db.listing_models import TaskResultPO
from src.graph.listing_release import ReleaseRejected
from src.models.listing import Platform


@pytest.fixture(autouse=True)
def _disable_auth() -> None:
    """禁用 auth 以便测试。"""
    from src.config.settings import get_settings

    settings = get_settings()
    settings.auth_enabled = False


def _make_result_po(**kwargs) -> MagicMock:
    """构造模拟 TaskResultPO。"""
    defaults = {
        "id": 1,
        "task_id": 1,
        "platform": "amazon",
        "success": True,
        "result_data": {
            "listing_id": "B08XYZ",
            "url": "https://amazon.com/dp/B08XYZ",
            "error": None,
        },
        "created_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    po = MagicMock(spec=TaskResultPO)
    for k, v in defaults.items():
        setattr(po, k, v)
    return po


def _mock_get_db():
    """创建 get_db_session mock 上下文管理器。"""
    mock_session = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_session)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm, mock_session


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def release() -> MagicMock:
    """替换放行模块（端点与模块之间的接缝）。"""
    with patch("src.api.router.listing_push._release") as mock_release:
        mock_release.release = AsyncMock(
            return_value={
                "push_results": {
                    "amazon": PushResult(
                        success=True,
                        platform=Platform.AMAZON,
                        listing_id="B08XYZ",
                        url="https://amazon.com/dp/B08XYZ",
                    ),
                    "ebay": PushResult(
                        success=False,
                        platform=Platform.EBAY,
                        error="eBay token expired",
                    ),
                },
                "final_status": "partial",
            }
        )
        yield mock_release


class TestPushEndpoint:
    """普通推送端点。"""

    def test_push_delegates_without_human_approval(self, client: TestClient, release) -> None:
        """普通推送以 human_approved=False 调放行模块，自身不做状态判断。"""
        resp = client.post("/api/v1/listing/tasks/1/push", json={"platforms": ["amazon"]})

        assert resp.json()["code"] == 200
        called = release.release.call_args
        assert called.kwargs["task_id"] == 1
        assert called.kwargs["platforms"] == [Platform.AMAZON]
        assert called.kwargs["human_approved"] is False

    def test_push_rejection_maps_to_response_code(self, client: TestClient, release) -> None:
        """放行模块拒绝时，端点把拒绝码映射为响应 code。"""
        release.release = AsyncMock(side_effect=ReleaseRejected(409, "需人工审核放行"))

        resp = client.post("/api/v1/listing/tasks/1/push")

        assert resp.json()["code"] == 409
        assert resp.json()["data"] is None

    def test_push_exposes_result_fields(self, client: TestClient, release) -> None:
        """推送结果的成功标志、刊登编号、链接、错误可读。"""
        resp = client.post("/api/v1/listing/tasks/1/push")

        payload = resp.json()["data"]
        assert payload["task_id"] == 1
        assert payload["status"] == "partial"
        by_platform = {r["platform"]: r for r in payload["results"]}
        assert by_platform["amazon"]["success"] is True
        assert by_platform["amazon"]["listing_id"] == "B08XYZ"
        assert by_platform["amazon"]["url"] == "https://amazon.com/dp/B08XYZ"
        assert by_platform["ebay"]["success"] is False
        assert by_platform["ebay"]["error"] == "eBay token expired"


class TestResumePushEndpoint:
    """人工放行端点。"""

    def test_resume_push_delegates_with_human_approval(self, client: TestClient, release) -> None:
        """恢复推送以 human_approved=True 调放行模块。"""
        resp = client.post("/api/v1/listing/tasks/1/resume-push", json={"platforms": ["ebay"]})

        assert resp.json()["code"] == 200
        called = release.release.call_args
        assert called.kwargs["platforms"] == [Platform.EBAY]
        assert called.kwargs["human_approved"] is True

    def test_resume_push_rejection_maps_to_response_code(self, client: TestClient, release) -> None:
        """放行模块拒绝时，端点把拒绝码映射为响应 code。"""
        release.release = AsyncMock(side_effect=ReleaseRejected(404, "任务 999 不存在"))

        resp = client.post("/api/v1/listing/tasks/999/resume-push", json={})

        assert resp.json()["code"] == 404

    def test_resume_push_exposes_result_fields(self, client: TestClient, release) -> None:
        """恢复推送后可读到各平台成功标志、刊登编号、链接与错误信息。"""
        resp = client.post("/api/v1/listing/tasks/1/resume-push", json={})

        assert resp.json()["code"] == 200
        by_platform = {r["platform"]: r for r in resp.json()["data"]["results"]}
        assert by_platform["amazon"]["success"] is True
        assert by_platform["amazon"]["listing_id"] == "B08XYZ"
        assert by_platform["ebay"]["error"] == "eBay token expired"


class TestPushResultsEndpoint:
    """推送结果查询端点（未改动）。"""

    def test_get_push_results(self, client: TestClient) -> None:
        """测试查询推送结果。"""
        mock_result_po = _make_result_po(task_id=1, platform="amazon", success=True)
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[mock_result_po])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing_push.get_db_session", return_value=cm),
            patch("src.api.router.listing_push.BaseRepository", return_value=mock_repo),
        ):
            result_resp = client.get("/api/v1/listing/tasks/1/push-results")
            assert result_resp.status_code == 200
            data = result_resp.json()
            assert data["code"] == 200
            assert len(data["data"]) == 1

    def test_get_push_results_not_found(self, client: TestClient) -> None:
        """测试查询不存在的推送结果。"""
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing_push.get_db_session", return_value=cm),
            patch("src.api.router.listing_push.BaseRepository", return_value=mock_repo),
        ):
            response = client.get("/api/v1/listing/tasks/9999/push-results")
            data = response.json()
            assert data["code"] == 404
