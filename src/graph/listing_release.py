"""
刊登放行模块。

Description:
    刊登推送的**唯一入口**。把「任务状态校验 + 合规阻断平台解析 + 人工放行」
    这条不变量收敛在一处，避免各端点各自判断而产生绕过合规的路径。
    推送执行本身委托给 ListingWorkflow（重试、结果持久化、累计终态）。
@author ganjianfei
@version 1.0.0
2026-12-06
"""

from typing import Any

from src.agents.adapter_config import AdapterConfigManager
from src.db.listing_models import ListingTaskPO
from src.db.postgres import get_db_session
from src.graph.listing_persistence import load_blocked_platforms
from src.graph.listing_workflow import ListingWorkflow
from src.models.listing import Platform, TaskStatus


class ReleaseRejected(Exception):
    """放行被拒绝。

    Attributes:
        code: 供调用方映射的 HTTP 状态码。
        message: 面向用户的拒绝原因。
    """

    def __init__(self, code: int, message: str) -> None:
        """初始化拒绝异常。

        Args:
            code: 供调用方映射的 HTTP 状态码。
            message: 面向用户的拒绝原因。
        """
        super().__init__(message)
        self.code = code
        self.message = message


class ListingRelease:
    """刊登放行。

    接口语义（调用方必须知道的，不只是类型签名）：

    1. 任务处于 ``reviewing`` 且 ``human_approved=False`` → 拒绝（409），
       不推送任何平台、不产生任何推送副作用。
    2. ``human_approved=True`` → 允许推送显式列出的平台（含被合规阻断的平台），
       这是人工放行动作。
    3. 非 ``reviewing`` 任务仅在 ``human_approved=False`` 时可放行；人工放行
       只对 ``reviewing`` 任务有意义。
    4. 未显式指定平台时，推送所有未被合规阻断的目标平台；显式指定平台时，
       未人工放行的阻断平台同样被过滤。
    5. 所有路径的推送结果与任务终态由同一处持久化，行为一致。
    """

    def __init__(self, config_manager: AdapterConfigManager | None = None) -> None:
        """初始化放行模块。

        Args:
            config_manager: 平台凭证配置管理器，默认使用全局单例。
        """
        self._config_manager = config_manager or AdapterConfigManager()

    async def release(
        self,
        *,
        task_id: int,
        tenant_id: str,
        platforms: list[Platform] | None = None,
        human_approved: bool = False,
    ) -> dict[str, object]:
        """放行刊登任务并推送到平台。

        Args:
            task_id: 刊登任务 ID。
            tenant_id: 租户 ID。
            platforms: 本次要推送的平台；None 表示所有未被阻断的目标平台。
            human_approved: 是否为人工审核放行。True 时允许推送被合规阻断的平台。

        Returns:
            ``{"push_results": dict[str, PushResult], "final_status": str}``。

        Raises:
            ReleaseRejected: 任务或关联商品不存在（404）、状态不允许（409）、
                人工放行用于非 reviewing 任务（409）或无可推送平台（400）。
        """
        async with get_db_session() as session:
            task_po = await session.get(ListingTaskPO, task_id)
            if not task_po or task_po.tenant_id != tenant_id:
                raise ReleaseRejected(404, f"任务 {task_id} 不存在")
            target = [Platform(p) for p in task_po.target_platforms]
            status = task_po.status

        reviewing = status == TaskStatus.REVIEWING.value

        if reviewing and not human_approved:
            raise ReleaseRejected(
                409,
                f"任务状态为 {status}，存在合规阻断平台，需人工审核放行后才能推送",
            )
        if human_approved and not reviewing:
            raise ReleaseRejected(
                409,
                f"任务状态为 {status}，仅 reviewing 状态可人工放行",
            )

        blocked = await load_blocked_platforms(task_id, tenant_id)
        if platforms:
            push_platforms = [
                p for p in platforms if p in target and (human_approved or p not in blocked)
            ]
        else:
            push_platforms = [p for p in target if p not in blocked]

        if not push_platforms:
            raise ReleaseRejected(400, "无可推送平台")

        adapter_configs = await self._load_adapter_configs(push_platforms, tenant_id)
        try:
            outcome = await ListingWorkflow().resume_push(
                task_id=task_id,
                tenant_id=tenant_id,
                platforms=push_platforms,
                adapter_configs=adapter_configs,
            )
        except ValueError as e:
            raise ReleaseRejected(404, str(e)) from e
        return {
            "push_results": outcome["push_results"],
            "final_status": outcome["final_status"],
        }

    async def _load_adapter_configs(
        self, platforms: list[Platform], tenant_id: str
    ) -> dict[Platform, dict[str, Any] | None]:
        """按租户加载各平台凭证。

        凭证交给工作流按推送调用构造一次性适配器，不写入全局注册表，
        避免并发请求间复用其他租户的凭证。

        Args:
            platforms: 本次要推送的平台。
            tenant_id: 租户 ID。

        Returns:
            平台到凭证配置的映射。
        """
        return {
            platform: await self._config_manager.get_config(platform, tenant_id=tenant_id)
            for platform in platforms
        }
