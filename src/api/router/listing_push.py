"""
刊登推送 API 路由。

Description:
    提供刊登推送至各平台的 REST 接口。
    推送决策（任务状态校验、合规阻断平台解析、人工放行）统一由
    ``ListingRelease`` 承载；本模块的端点只做「解析请求 → 调放行模块 →
    映射响应」，不含任何判断，避免出现绕过合规阻断的推送路径。
    推送结果持久化至 task_results 表。
@author ganjianfei
@version 2.0.0
2026-12-06
"""

from typing import cast

from fastapi import APIRouter, Depends, status

from src.agents.listing_platform_adapter import PushResult
from src.api.schema.common import ApiResponse
from src.api.schema.listing import (
    PushListingRequest,
    PushResponse,
    PushResultResponse,
    ResumePushRequest,
)
from src.auth.api_key import require_auth
from src.auth.context import AuthContext
from src.db.listing_models import TaskResultPO
from src.db.postgres import get_db_session
from src.db.repository import BaseRepository
from src.graph.listing_release import ListingRelease, ReleaseRejected

router = APIRouter()

_release = ListingRelease()


def _to_result_responses(outcome: dict[str, object]) -> list[PushResultResponse]:
    """把放行模块的推送结果映射为响应模型。

    Args:
        outcome: ``ListingRelease.release`` 的返回值。

    Returns:
        各平台推送结果列表。
    """
    push_results = cast(dict[str, PushResult], outcome["push_results"])
    return [
        PushResultResponse(
            platform=name,
            success=r.success,
            listing_id=r.listing_id,
            url=r.url,
            error=r.error,
        )
        for name, r in push_results.items()
    ]


@router.post(
    "/tasks/{task_id}/push",
    response_model=ApiResponse[PushResponse],
    status_code=status.HTTP_200_OK,
    summary="推送刊登",
)
async def push_listing(
    task_id: int,
    auth: AuthContext = Depends(require_auth),
    request: PushListingRequest | None = None,
) -> ApiResponse[PushResponse]:
    """将刊登推送至指定平台。

    任务处于 reviewing（有平台合规 FAIL）时返回 409：存在合规阻断平台，
    需人工审核放行，请改用 ``/resume-push``。

    Args:
        task_id: 任务ID。
        auth: 认证上下文。
        request: 推送请求（可选，不指定则推送全部未被阻断的目标平台）。

    Returns:
        各平台推送结果。
    """
    try:
        outcome = await _release.release(
            task_id=task_id,
            tenant_id=auth.tenant_id,
            platforms=request.platforms if request else None,
            human_approved=False,
        )
    except ReleaseRejected as e:
        return ApiResponse(code=e.code, message=e.message, data=None)

    return ApiResponse(
        code=200,
        message="推送完成",
        data=PushResponse(
            task_id=task_id,
            results=_to_result_responses(outcome),
            status=str(outcome["final_status"]),
        ),
    )


@router.get(
    "/tasks/{task_id}/push-results",
    response_model=ApiResponse[list[PushResultResponse]],
    summary="查询推送结果",
)
async def get_push_results(
    task_id: int,
    auth: AuthContext = Depends(require_auth),
) -> ApiResponse[list[PushResultResponse]]:
    """获取指定任务的推送结果。

    Args:
        task_id: 任务ID。
        auth: 认证上下文。

    Returns:
        各平台推送结果（仅当前租户）。
    """
    async with get_db_session() as session:
        repo = BaseRepository(TaskResultPO, session)
        results_po = await repo.list(task_id=task_id, tenant_id=auth.tenant_id)
        if not results_po:
            return ApiResponse(code=404, message=f"任务 {task_id} 无推送结果", data=None)

        results = [
            PushResultResponse(
                platform=r.platform,
                success=r.success,
                listing_id=r.result_data.get("listing_id"),
                url=r.result_data.get("url"),
                error=r.result_data.get("error"),
            )
            for r in results_po
        ]

        return ApiResponse(
            code=200,
            message="成功",
            data=results,
        )


@router.post(
    "/tasks/{task_id}/resume-push",
    response_model=ApiResponse[PushResponse],
    status_code=status.HTTP_200_OK,
    summary="人工审核后恢复推送",
)
async def resume_push(
    task_id: int,
    auth: AuthContext = Depends(require_auth),
    request: ResumePushRequest | None = None,
) -> ApiResponse[PushResponse]:
    """对处于 reviewing 状态的任务人工放行并推送。

    这是**人工放行**动作：显式列出的平台即使被合规阻断也允许推送。
    不指定平台时推送所有未被合规阻断的平台。

    Args:
        task_id: 任务ID。
        auth: 认证上下文。
        request: 恢复推送请求（可选）。

    Returns:
        各平台推送结果与任务最新状态。
    """
    platforms = (request.platforms or None) if request else None

    try:
        outcome = await _release.release(
            task_id=task_id,
            tenant_id=auth.tenant_id,
            platforms=platforms,
            human_approved=True,
        )
    except ReleaseRejected as e:
        return ApiResponse(code=e.code, message=e.message, data=None)

    return ApiResponse(
        code=200,
        message="恢复推送完成",
        data=PushResponse(
            task_id=task_id,
            results=_to_result_responses(outcome),
            status=str(outcome["final_status"]),
        ),
    )
