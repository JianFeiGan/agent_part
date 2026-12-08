"""P0 主路径端到端集成测试（真实 Postgres + Redis，外部厂商桩化）。

Description:
    覆盖 #57 验收口径要求的「一条主路径集成测试」：
    创建商品 → 上传商品原图 → 创建生成任务（桩化 Provider 产出资产）
    → 一键刊登（选平台）→ 合规检查 FAIL → 任务停 reviewing
    → 人工放行 → 推送（桩化平台适配器）→ 终态 published。

    外部调用隔离：
    - 生成侧 ProviderFactory 由 tests/conftest.py 统一置空，走 mock 占位资产；
    - 推送侧平台适配器在本文件的 fixture 中替换 AdapterRegistry 映射，
      不发起任何真实平台调用。

    底座依赖环境变量 TEST_DATABASE_URL / TEST_REDIS_URL 指向独立测试库；
    未提供时整文件跳过，保证无底座的 CI 仍为全绿。
@author ganjianfei
@version 1.0.0
2026-12-08
"""

import asyncio
import os
import sys
import time
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.agents.listing_platform_adapter import (
    AdapterRegistry,
    BasePlatformAdapter,
    PushResult,
)
from src.db.listing_models import (
    ComplianceReportPO,
    CopywritingPackagePO,
    GeneratedAssetPO,
    ListingTaskPO,
    TaskResultPO,
)
from src.models.listing import (
    AssetPackage,
    CopywritingPackage,
    ListingProduct,
    ListingTask,
    Platform,
)

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not (TEST_DATABASE_URL and TEST_REDIS_URL),
        reason="需要 TEST_DATABASE_URL/TEST_REDIS_URL 指向真实 Postgres 与 Redis",
    ),
]

# 90 个汉字组成单个无空格词：Amazon 搜索词按整词计入，UTF-8 共 270 字节，
# 超过 TXT-003 的 249 字节上限 → amazon 判 FAIL；eBay 无该规则不受影响。
_BLOCKED_TITLE = "智能运动手表" * 15

# 记录桩化适配器的推送调用，用于断言副作用
_PUSH_CALLS: list[tuple[str, str]] = []


class _StubAdapter(BasePlatformAdapter):
    """桩化平台适配器：只记录调用并返回成功，不做任何网络请求。"""

    PLATFORM: Platform

    async def authenticate(self) -> str:
        """返回占位令牌。"""
        return "stub-token"

    async def transform_assets(
        self, product: ListingProduct, asset_package: AssetPackage
    ) -> dict[str, Any]:
        """素材转换占位。"""
        return {}

    async def transform_copywriting(self, copywriting: CopywritingPackage) -> dict[str, Any]:
        """文案转换占位。"""
        return {}

    async def push_listing(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        task: ListingTask,
    ) -> PushResult:
        """记录推送并返回成功。"""
        _PUSH_CALLS.append((self.PLATFORM.value, product.sku))
        return PushResult(
            success=True,
            platform=self.PLATFORM,
            listing_id=f"L-{self.PLATFORM.value}",
            url=f"https://example.invalid/{self.PLATFORM.value}",
        )

    async def update_listing(
        self,
        listing_id: str,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> PushResult:
        """更新占位。"""
        return PushResult(success=True, platform=self.PLATFORM, listing_id=listing_id)

    async def delete_listing(self, listing_id: str) -> PushResult:
        """删除占位。"""
        return PushResult(success=True, platform=self.PLATFORM, listing_id=listing_id)


def _stub_adapters() -> dict[Platform, type[BasePlatformAdapter]]:
    """按平台生成桩化适配器类，使适配器知道自己的平台。"""
    return {
        platform: type(
            f"Stub{platform.value.title()}Adapter",
            (_StubAdapter,),
            {"PLATFORM": platform},
        )
        for platform in Platform
    }


@pytest.fixture
async def engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> AsyncGenerator[AsyncEngine]:
    """把应用配置指向测试库，重建 schema，并重置进程级连接单例。"""
    from src.api.service.redis_client import close_redis
    from src.config.settings import get_settings
    from src.db import get_db_session

    assert TEST_DATABASE_URL is not None
    url = make_url(TEST_DATABASE_URL)
    monkeypatch.setenv("POSTGRES_HOST", url.host or "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", str(url.port or 5432))
    monkeypatch.setenv("POSTGRES_USER", url.username or "postgres")
    monkeypatch.setenv("POSTGRES_PASSWORD", url.password or "")
    monkeypatch.setenv("POSTGRES_DB", url.database or "postgres")
    monkeypatch.setenv("REDIS_URL", TEST_REDIS_URL or "")
    monkeypatch.setenv("DB_AUTO_CREATE", "false")
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path / "storage"))
    get_settings.cache_clear()
    get_settings()

    # 重置可能由其他测试初始化的全局连接
    db_module = sys.modules[get_db_session.__module__]
    await db_module.close_db()
    await close_redis()

    test_engine = create_async_engine(TEST_DATABASE_URL or "")
    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(ListingTaskPO.metadata.drop_all)
        await conn.run_sync(ListingTaskPO.metadata.create_all)

    yield test_engine

    await db_module.close_db()
    await close_redis()
    await test_engine.dispose()


@pytest.fixture
async def client(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncClient]:
    """清空测试 Redis、桩化平台适配器，并提供 ASGI 客户端。"""
    import redis.asyncio as aioredis

    redis_client = aioredis.from_url(TEST_REDIS_URL or "", decode_responses=True)
    await redis_client.flushdb()
    await redis_client.aclose()

    _PUSH_CALLS.clear()
    registry = AdapterRegistry()
    monkeypatch.setattr(registry, "_adapters", _stub_adapters())
    monkeypatch.setattr(registry, "_instances", {})

    # LLM 边界桩化：返回非 JSON 文本，各 Agent 走规则化兜底，
    # 不发起任何外部模型调用（conftest 默认让 _create_llm 抛错）。
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from src.agents.base import BaseAgent

    monkeypatch.setattr(
        BaseAgent, "_create_llm", lambda _self: FakeListChatModel(responses=["stub"])
    )

    from main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as api:
        yield api


async def _create_product(client: AsyncClient) -> dict[str, Any]:
    """创建视觉商品并返回响应数据。"""
    resp = await client.post(
        "/api/v1/products",
        json={
            "name": _BLOCKED_TITLE,
            "brand": "TechFit",
            "category": "digital",
            "description": "用于 P0 主路径集成测试的商品，支持心率监测与运动追踪。",
        },
    )
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()["data"]
    assert data["product_id"]
    return data


async def _upload_source_image(client: AsyncClient, product_id: str) -> str:
    """上传商品原图并返回存储 URL。"""
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    resp = await client.post(
        f"/api/v1/products/{product_id}/images",
        files={"file": ("source.png", png, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    url: str = resp.json()["data"]["url"]
    assert url
    return url


async def _wait_for(
    client: AsyncClient, path: str, predicate: Any, *, timeout: float = 30.0
) -> Any:
    """轮询直到 predicate(data) 为真，超时则带最后一次响应失败。"""
    deadline = time.monotonic() + timeout
    data: Any = None
    while time.monotonic() < deadline:
        resp = await client.get(path)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        if predicate(data):
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"等待 {path} 超时，最后状态: {data}")


async def test_p0_main_path_review_and_human_release(
    client: AsyncClient, engine: AsyncEngine
) -> None:
    """P0 主路径：生成 → 一键刊登 → 合规阻断 → 人工放行 → published。"""
    # 1. 创建商品并上传原图（原图是生成输入，落 generated_assets）
    product = await _create_product(client)
    product_id = product["product_id"]
    image_url = await _upload_source_image(client, product_id)
    resp = await client.put(f"/api/v1/products/{product_id}", json={"existing_images": [image_url]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["existing_images"] == [image_url]

    # 2. 创建生成任务，等待工作流产出资产
    resp = await client.post(
        "/api/v1/tasks",
        json={"product_id": product_id, "task_type": "image_only", "image_types": ["main"]},
    )
    assert resp.status_code == 201, resp.text
    generation_task_id = resp.json()["data"]["task_id"]

    status = await _wait_for(
        client,
        f"/api/v1/tasks/{generation_task_id}/status",
        lambda d: d["status"] in {"completed", "failed"},
    )
    assert status["status"] == "completed", status

    async with engine.connect() as conn:
        asset_rows = (
            await conn.execute(
                select(GeneratedAssetPO.provider, GeneratedAssetPO.asset_type).where(
                    GeneratedAssetPO.tenant_id == "dev",
                    GeneratedAssetPO.product_id == product_id,
                )
            )
        ).all()
    assert asset_rows, "生成任务完成后应落库资产"
    assert any(provider != "user_upload" for provider, _ in asset_rows), asset_rows

    # 3. 一键刊登：目标平台由调用方当场选择
    resp = await client.post(
        "/api/v1/listing/tasks/from-visual",
        json={"product_id": product_id, "target_platforms": ["amazon", "ebay"]},
    )
    assert resp.status_code == 201, resp.text
    listing_task_id = resp.json()["data"]["task_id"]
    assert resp.json()["data"]["reused"] is False

    task_row = await _wait_for(
        client,
        "/api/v1/listing/tasks",
        lambda tasks: any(
            t["task_id"] == listing_task_id and t["status"] in {"reviewing", "failed"}
            for t in tasks
        ),
    )
    assert next(t for t in task_row if t["task_id"] == listing_task_id)["status"] == "reviewing"

    async with engine.connect() as conn:
        reports = (
            await conn.execute(
                select(ComplianceReportPO.platform, ComplianceReportPO.report_data).where(
                    ComplianceReportPO.task_id == listing_task_id
                )
            )
        ).all()
    overall = {platform: data.get("overall") for platform, data in reports}
    assert overall.get("amazon") == "fail", overall
    assert overall.get("ebay") == "pass", overall

    # 4. 反向断言：reviewing 状态下普通推送被拒绝，且无任何平台副作用
    resp = await client.post(f"/api/v1/listing/tasks/{listing_task_id}/push")
    assert resp.status_code == 200
    assert resp.json()["code"] == 409, resp.json()
    assert _PUSH_CALLS == []

    async with engine.connect() as conn:
        pushed = (
            await conn.execute(
                select(func.count())
                .select_from(TaskResultPO)
                .where(TaskResultPO.task_id == listing_task_id)
            )
        ).scalar_one()
        task_status = (
            await conn.execute(
                select(ListingTaskPO.status).where(ListingTaskPO.id == listing_task_id)
            )
        ).scalar_one()
    assert pushed == 0
    assert task_status == "reviewing"

    # 5. 人工放行被阻断平台并推送
    resp = await client.post(
        f"/api/v1/listing/tasks/{listing_task_id}/resume-push",
        json={"platforms": ["amazon", "ebay"]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 200, body
    assert body["data"]["status"] == "published", body

    assert sorted(platform for platform, _ in _PUSH_CALLS) == ["amazon", "ebay"]

    async with engine.connect() as conn:
        results = (
            await conn.execute(
                select(TaskResultPO.platform, TaskResultPO.success).where(
                    TaskResultPO.task_id == listing_task_id
                )
            )
        ).all()
        final_status = (
            await conn.execute(
                select(ListingTaskPO.status).where(ListingTaskPO.id == listing_task_id)
            )
        ).scalar_one()
        copy_count = (
            await conn.execute(
                select(func.count())
                .select_from(CopywritingPackagePO)
                .where(CopywritingPackagePO.task_id == listing_task_id)
            )
        ).scalar_one()

    assert {str(row[0]): bool(row[1]) for row in results} == {"amazon": True, "ebay": True}
    assert final_status == "published"
    assert copy_count == 2, "刊登文案应由刊登工作流按平台生成并持久化"
