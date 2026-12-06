"""刊登放行模块测试（mock DB 会话层与工作流）。

测试对象是 ``ListingRelease.release`` 的接口行为：状态校验、平台解析与副作用。
不测试工作流内部实现。
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agents.listing_platform_adapter import PushResult
from src.graph.listing_release import ListingRelease, ReleaseRejected
from src.models.listing import Platform


def _make_task_po(**kwargs) -> MagicMock:
    """构造模拟 ListingTaskPO。"""
    from src.db.listing_models import ListingTaskPO

    defaults = {
        "id": 1,
        "tenant_id": "t1",
        "product_sku": "SKU-1",
        "target_platforms": ["amazon", "ebay"],
        "status": "reviewing",
    }
    defaults.update(kwargs)
    po = MagicMock(spec=ListingTaskPO)
    for key, value in defaults.items():
        setattr(po, key, value)
    return po


def _session_cm(mock_session: AsyncMock) -> AsyncMock:
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_session)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


@pytest.fixture
def workflow_cls() -> MagicMock:
    """替换 ListingWorkflow，避免触发真实推送。"""
    with patch("src.graph.listing_release.ListingWorkflow") as cls:
        cls.return_value.resume_push = AsyncMock(
            return_value={
                "push_results": {
                    "amazon": PushResult(success=True, platform=Platform.AMAZON, listing_id="A-1")
                },
                "final_status": "partial",
            }
        )
        yield cls


def _patch_db(task_po: MagicMock | None, blocked: set[Platform]) -> tuple:
    """同时 patch 会话与阻断平台读取。"""
    session = AsyncMock()
    session.get = AsyncMock(return_value=task_po)
    return (
        patch("src.graph.listing_release.get_db_session", return_value=_session_cm(session)),
        patch(
            "src.graph.listing_release.load_blocked_platforms",
            new_callable=AsyncMock,
            return_value=blocked,
        ),
    )


@pytest.fixture
def config_manager() -> AsyncMock:
    """返回各平台租户凭证的配置管理器。"""
    manager = AsyncMock()
    manager.get_config = AsyncMock(return_value={"client_id": "tenant-cred"})
    return manager


@pytest.fixture
def release(config_manager: AsyncMock) -> ListingRelease:
    """注入配置管理器的放行模块（不访问真实 DB 与适配器）。"""
    return ListingRelease(config_manager=config_manager)


class TestReleaseRejectsBlockedPush:
    """合规阻断不可绕过。"""

    async def test_reviewing_without_human_approval_is_rejected(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """reviewing 任务不带人工放行时拒绝，且不产生任何推送副作用。"""
        task_po = _make_task_po(status="reviewing")
        db_patch, blocked_patch = _patch_db(task_po, {Platform.EBAY})

        with db_patch, blocked_patch, pytest.raises(ReleaseRejected) as exc_info:
            await release.release(task_id=1, tenant_id="t1")

        assert exc_info.value.code == 409
        assert "reviewing" in exc_info.value.message
        workflow_cls.return_value.resume_push.assert_not_called()

    async def test_human_approval_pushes_blocked_platform(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """人工放行时可推送被合规阻断的平台。"""
        task_po = _make_task_po(status="reviewing")
        db_patch, blocked_patch = _patch_db(task_po, {Platform.EBAY})

        with db_patch, blocked_patch:
            outcome = await release.release(
                task_id=1,
                tenant_id="t1",
                platforms=[Platform.EBAY],
                human_approved=True,
            )

        called = workflow_cls.return_value.resume_push.call_args
        assert called.kwargs["platforms"] == [Platform.EBAY]
        assert outcome["final_status"] == "partial"

    async def test_non_reviewing_task_pushes_all_targets(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """非 reviewing 任务无需人工放行，推送全部目标平台。"""
        task_po = _make_task_po(status="pending")
        db_patch, blocked_patch = _patch_db(task_po, set())

        with db_patch, blocked_patch:
            await release.release(task_id=1, tenant_id="t1")

        called = workflow_cls.return_value.resume_push.call_args
        assert called.kwargs["platforms"] == [Platform.AMAZON, Platform.EBAY]

    async def test_human_approval_on_non_reviewing_is_rejected(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """人工放行只对 reviewing 任务有意义，其他状态拒绝。"""
        task_po = _make_task_po(status="pending")
        db_patch, blocked_patch = _patch_db(task_po, set())

        with db_patch, blocked_patch, pytest.raises(ReleaseRejected) as exc_info:
            await release.release(task_id=1, tenant_id="t1", human_approved=True)

        assert exc_info.value.code == 409
        workflow_cls.return_value.resume_push.assert_not_called()

    async def test_reviewing_without_platforms_excludes_blocked(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """reviewing 且人工放行但未指定平台时，仍排除被阻断平台。"""
        task_po = _make_task_po(status="reviewing")
        db_patch, blocked_patch = _patch_db(task_po, {Platform.EBAY})

        with db_patch, blocked_patch:
            await release.release(task_id=1, tenant_id="t1", human_approved=True)

        called = workflow_cls.return_value.resume_push.call_args
        assert called.kwargs["platforms"] == [Platform.AMAZON]


class TestReleaseAdapterSetup:
    """推送前按租户加载凭证并交给工作流。"""

    async def test_loads_tenant_credentials_per_platform(
        self,
        workflow_cls,
        release: ListingRelease,
        config_manager: AsyncMock,
    ) -> None:
        """每个待推送平台都按其租户凭证构造适配器，不写入全局注册表。"""
        task_po = _make_task_po(status="pending")
        db_patch, blocked_patch = _patch_db(task_po, set())

        with db_patch, blocked_patch:
            await release.release(task_id=1, tenant_id="t1")

        called = config_manager.get_config.call_args_list
        assert [c.args[0] for c in called] == [Platform.AMAZON, Platform.EBAY]
        assert all(c.kwargs["tenant_id"] == "t1" for c in called)

        adapter_configs = workflow_cls.return_value.resume_push.call_args.kwargs
        assert adapter_configs["adapter_configs"] == {
            Platform.AMAZON: {"client_id": "tenant-cred"},
            Platform.EBAY: {"client_id": "tenant-cred"},
        }

    async def test_workflow_value_error_maps_to_rejected(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """工作流判定商品不存在时，以 404 拒绝而非冒泡为 500。"""
        workflow_cls.return_value.resume_push = AsyncMock(
            side_effect=ValueError("商品 SKU-1 不存在")
        )
        task_po = _make_task_po(status="pending")
        db_patch, blocked_patch = _patch_db(task_po, set())

        with db_patch, blocked_patch, pytest.raises(ReleaseRejected) as exc_info:
            await release.release(task_id=1, tenant_id="t1")

        assert exc_info.value.code == 404
        assert "商品 SKU-1 不存在" in exc_info.value.message

    async def test_requested_blocked_platform_requires_approval(
        self, workflow_cls, release: ListingRelease
    ) -> None:
        """未人工放行时，显式指定的阻断平台同样被过滤，不能绕过合规。"""
        task_po = _make_task_po(status="pushing")
        db_patch, blocked_patch = _patch_db(task_po, {Platform.EBAY})

        with db_patch, blocked_patch, pytest.raises(ReleaseRejected) as exc_info:
            await release.release(task_id=1, tenant_id="t1", platforms=[Platform.EBAY])

        assert exc_info.value.code == 400
        workflow_cls.return_value.resume_push.assert_not_called()
