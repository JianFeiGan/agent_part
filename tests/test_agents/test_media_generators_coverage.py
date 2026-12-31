"""
图片与视频生成 Agent 行为级覆盖率测试。

Description:
    通过公开入口 execute(state) 与公开方法覆盖 ImageGeneratorAgent /
    VideoGeneratorAgent 的剩余行为分支：
    - 缺失输入、非法图片类型、宽高比解析
    - Provider 获取异常 / 不可用 / 调用失败时的降级与 fail-closed 行为
    - 租户解析顺序：state → generation_request → product_info → system
    - LLM 提示词优化成功与模板缺失降级
    - 视频时长超限裁剪、空场景默认视频提示词
    - 图片结果入库知识库的质量阈值与写入失败降级
@author ganjianfei
@version 1.0.0
2026-12-31
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from src.agents.image_generator import ImageGeneratorAgent
from src.agents.video_generator import VideoGeneratorAgent
from src.clients.provider_factory import ProviderFactory
from src.clients.provider_result import (
    ImageGenerationResult,
    ProviderUnavailableError,
    SingleImageResult,
    VideoGenerationResult,
)
from src.graph.state import AgentState, GenerationRequest
from src.models.product import Product, ProductCategory
from src.models.storyboard import Scene, SceneType, ShotType, Storyboard
from src.storage.local import LocalStorageBackend

IMAGE_PROMPT: dict[str, Any] = {
    "prompt": "A beautiful product photo",
    "image_type": "main",
    "style_keywords": ["studio lighting"],
    "aspect_ratio": "1:1",
}

PRODUCT_DESCRIPTION = "这是一款用于测试的智能手表商品描述"


# --------------------------------------------------------------------------- #
# 夹具与假对象
# --------------------------------------------------------------------------- #


def _image_settings(**kwargs: Any) -> SimpleNamespace:
    """构造 ImageGeneratorAgent 用到的 Settings 子集。"""
    defaults: dict[str, Any] = {
        "max_concurrent_generations": 5,
        "default_image_width": 1024,
        "default_image_height": 1024,
        "allow_mock_assets": True,
        "image_model": "test-image-model",
        "image_rag_quality_threshold": 0.7,
        "llm_provider": "qwen",
        "llm_retry_attempts": 0,
        "llm_retry_initial_backoff": 0.01,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _video_settings(**kwargs: Any) -> SimpleNamespace:
    """构造 VideoGeneratorAgent 用到的 Settings 子集。"""
    defaults: dict[str, Any] = {
        "default_video_fps": 30,
        "allow_mock_assets": True,
        "video_model": "test-video-model",
        "llm_provider": "qwen",
        "llm_retry_attempts": 0,
        "llm_retry_initial_backoff": 0.01,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _image_state(**kwargs: Any) -> AgentState:
    """构造带默认图片提示词的状态。"""
    defaults: dict[str, Any] = {"generation_prompts": [dict(IMAGE_PROMPT)]}
    defaults.update(kwargs)
    return AgentState(**defaults)


def _storyboard(
    *,
    total_duration: float = 5.0,
    scenes: list[Scene] | None = None,
) -> Storyboard:
    """构造测试用分镜脚本。"""
    if scenes is None:
        scenes = [
            Scene(
                scene_id=1,
                scene_type=SceneType.PRODUCT_INTRO,
                duration=5.0,
                shot_type=ShotType.MEDIUM,
                description="产品正面展示",
                visual_prompt="Product hero shot",
            )
        ]
    return Storyboard(
        storyboard_id="sb_test",
        title="测试分镜",
        description="测试用分镜脚本",
        total_duration=total_duration,
        resolution="1080p",
        visual_style="科技感",
        scenes=scenes,
    )


def _video_state(storyboard: Storyboard | None = None, **kwargs: Any) -> AgentState:
    """构造带默认分镜脚本的状态。"""
    defaults: dict[str, Any] = {"storyboard": storyboard or _storyboard()}
    defaults.update(kwargs)
    return AgentState(**defaults)


class _FakeImageProvider:
    """可配置成功/失败的图片 Provider 假实现。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def is_available(self) -> bool:
        """始终可用，由 generate 决定是否失败。"""
        return True

    async def generate(self, prompt: str, **kwargs: Any) -> ImageGenerationResult:
        """返回固定图片字节或抛 ProviderUnavailableError。"""
        if self.fail:
            raise ProviderUnavailableError("上游图片服务失败")
        return ImageGenerationResult(
            images=[SingleImageResult(data=b"REALIMG", url="https://remote/img.png", seed=7)]
        )


class _FakeVideoProvider:
    """可配置成功/失败的视频 Provider 假实现。"""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def is_available(self) -> bool:
        """始终可用，由 generate 决定是否失败。"""
        return True

    async def generate(self, prompt: str, **kwargs: Any) -> VideoGenerationResult:
        """返回固定视频字节或抛 ProviderUnavailableError。"""
        if self.fail:
            raise ProviderUnavailableError("上游视频服务失败")
        return VideoGenerationResult(
            data=b"REALVID", url="https://remote/v.mp4", duration=5.0, task_id="task-1"
        )


class _FailingStorage:
    """写入即失败的存储后端。"""

    async def save(
        self,
        data: bytes,
        key: str,
        content_type: str = "application/octet-stream",
    ) -> str:
        """模拟存储不可用。"""
        raise RuntimeError("storage unavailable")


class _TenantProduct(Product):
    """携带 tenant_id 的商品（兼容旧路径 product_info.tenant_id）。"""

    tenant_id: str = ""


@pytest.fixture
def storage_backend(tmp_path: Path) -> LocalStorageBackend:
    """指向临时目录的本地存储后端。"""
    return LocalStorageBackend(base_path=str(tmp_path))


@pytest.fixture
def noop_recorder(monkeypatch: pytest.MonkeyPatch) -> None:
    """屏蔽会话落库，避免调用 LLM 时访问真实数据库。"""

    async def _noop(**_kwargs: Any) -> Any:
        return None

    monkeypatch.setattr("src.api.service.conversation_recorder.record_conversation", _noop)


# --------------------------------------------------------------------------- #
# ImageGeneratorAgent
# --------------------------------------------------------------------------- #


class TestImageGeneratorBehavior:
    """ImageGeneratorAgent.execute 行为。"""

    async def test_missing_prompts_returns_failure(self) -> None:
        """无图片提示词时返回失败结果。"""
        agent = ImageGeneratorAgent(settings=_image_settings())

        result = await agent.execute(AgentState())

        assert result.success is False
        assert result.error is not None and "缺少图片提示词" in result.error

    async def test_invalid_image_type_and_unknown_ratio_fall_back_to_defaults(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """非法图片类型回落 main，未知宽高比使用配置默认尺寸，空风格不加关键词。"""
        agent = ImageGeneratorAgent(
            storage_backend=storage_backend,
            settings=_image_settings(default_image_width=800, default_image_height=600),
        )
        state = _image_state(
            generation_prompts=[
                {
                    "prompt": "简洁商品图",
                    "image_type": "unsupported_type",
                    "aspect_ratio": "7:5",
                }
            ]
        )

        result = await agent.execute(state)

        assert result.success is True
        image = result.data["generated_images"][0]
        assert image["image_type"] == "main"
        assert image["width"] == 800
        assert image["height"] == 600
        assert image["prompt"].startswith("简洁商品图")
        assert "professional photography" in image["prompt"]

    @pytest.mark.parametrize(
        ("ratio", "expected_width", "expected_height"),
        [("16:9", 1920, 1080), ("9:16", 1080, 1920)],
    )
    async def test_aspect_ratio_maps_to_dimensions(
        self,
        storage_backend: LocalStorageBackend,
        ratio: str,
        expected_width: int,
        expected_height: int,
    ) -> None:
        """已知宽高比映射到对应像素尺寸。"""
        agent = ImageGeneratorAgent(
            storage_backend=storage_backend,
            settings=_image_settings(),
        )
        state = _image_state(
            generation_prompts=[{**IMAGE_PROMPT, "aspect_ratio": ratio}],
        )

        result = await agent.execute(state)

        assert result.success is True
        image = result.data["generated_images"][0]
        assert image["width"] == expected_width
        assert image["height"] == expected_height

    async def test_provider_unavailable_with_mock_disabled_fails(self) -> None:
        """Provider 不可用且禁用 mock 占位时 fail-closed。"""
        agent = ImageGeneratorAgent(settings=_image_settings(allow_mock_assets=False))

        result = await agent.execute(_image_state())

        assert result.success is False
        assert result.error is not None and "图片生成失败" in result.error
        assert result.data == {}

    async def test_provider_failure_with_mock_disabled_fails(self) -> None:
        """Provider 调用抛 ProviderUnavailableError 且禁用 mock 时向上失败。"""
        agent = ImageGeneratorAgent(settings=_image_settings(allow_mock_assets=False))
        failing = _FakeImageProvider(fail=True)

        with patch.object(
            ProviderFactory, "get_image_provider", new=AsyncMock(return_value=failing)
        ):
            result = await agent.execute(_image_state())

        assert result.success is False
        assert result.error is not None and "图片生成失败" in result.error

    async def test_provider_failure_with_mock_enabled_falls_back_to_placeholder(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """Provider 调用抛 ProviderUnavailableError 且允许 mock 时回落占位图。"""
        agent = ImageGeneratorAgent(
            storage_backend=storage_backend,
            settings=_image_settings(),
        )
        failing = _FakeImageProvider(fail=True)

        with patch.object(
            ProviderFactory, "get_image_provider", new=AsyncMock(return_value=failing)
        ):
            result = await agent.execute(_image_state())

        assert result.success is True
        image = result.data["generated_images"][0]
        assert image["metadata"]["is_mock"] is True
        assert image["metadata"]["provider"] == "mock"

    async def test_provider_lookup_exception_falls_back_to_placeholder(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """获取 Provider 时抛异常仍可回落 mock 占位路径。"""
        agent = ImageGeneratorAgent(
            storage_backend=storage_backend,
            settings=_image_settings(),
        )

        with patch.object(
            ProviderFactory,
            "get_image_provider",
            new=AsyncMock(side_effect=RuntimeError("db down")),
        ):
            result = await agent.execute(_image_state())

        assert result.success is True
        image = result.data["generated_images"][0]
        assert image["metadata"]["is_mock"] is True

    async def test_storage_failure_wrapped_as_failure_result(self) -> None:
        """存储写入失败时异常包装为失败结果。"""
        agent = ImageGeneratorAgent(
            storage_backend=_FailingStorage(),  # type: ignore[arg-type]
            settings=_image_settings(),
        )

        result = await agent.execute(_image_state())

        assert result.success is False
        assert result.error is not None and "图片生成失败" in result.error

    async def test_tenant_resolved_from_generation_request(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """state.tenant_id 为空时使用 generation_request 的租户。"""
        agent = ImageGeneratorAgent(storage_backend=storage_backend)
        state = _image_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id="tenant-req"),
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_images"][0]["url"]
        assert "/images/tenant-req/" in url

    async def test_tenant_resolved_from_product_info(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """请求租户为空时回退到 product_info 上的租户。"""
        agent = ImageGeneratorAgent(storage_backend=storage_backend)
        product = _TenantProduct(
            product_id="prod_001",
            name="智能手表",
            category=ProductCategory.DIGITAL,
            description=PRODUCT_DESCRIPTION,
            tenant_id="tenant-prod",
        )
        state = _image_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id=""),
            product_info=product,
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_images"][0]["url"]
        assert "/images/tenant-prod/" in url

    async def test_tenant_falls_back_to_system(self, storage_backend: LocalStorageBackend) -> None:
        """所有租户来源为空时回退到 system。"""
        agent = ImageGeneratorAgent(storage_backend=storage_backend)
        state = _image_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id=""),
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_images"][0]["url"]
        assert "/images/system/" in url

    async def test_llm_optimized_prompt_used_for_generation(
        self,
        storage_backend: LocalStorageBackend,
        noop_recorder: None,
    ) -> None:
        """LLM 优化成功时使用 LLM 返回的提示词。"""
        llm = FakeListChatModel(responses=["LLM 优化后的提示词"])
        agent = ImageGeneratorAgent(
            storage_backend=storage_backend,
            settings=_image_settings(),
            llm=llm,
        )

        result = await agent.execute(_image_state())

        assert result.success is True
        image = result.data["generated_images"][0]
        assert image["prompt"] == "LLM 优化后的提示词"

    async def test_prompt_template_missing_uses_default_optimization(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """未注册优化模板时使用内置默认优化拼接提示词。"""
        agent = ImageGeneratorAgent(storage_backend=storage_backend)
        state = _image_state(
            generation_prompts=[
                {
                    "prompt": "原始提示词",
                    "image_type": "main",
                    "style_keywords": ["极简风格"],
                    "aspect_ratio": "1:1",
                }
            ]
        )

        with patch.object(agent, "get_prompt", return_value=None):
            result = await agent.execute(state)

        assert result.success is True
        prompt = result.data["generated_images"][0]["prompt"]
        assert "原始提示词" in prompt
        assert "极简风格" in prompt
        assert "professional photography" in prompt

    async def test_ingest_result_to_knowledge_below_threshold_returns_none(self) -> None:
        """质量分低于阈值时跳过入库并返回 None。"""
        agent = ImageGeneratorAgent(settings=_image_settings())

        doc_id = await agent.ingest_result_to_knowledge(
            MagicMock(),
            prompt="原始提示词",
            enhanced_prompt="增强提示词",
            image_url="/static/images/tenant-a/img.png",
            category="digital",
            quality_score=0.3,
            tenant_id="tenant-a",
        )

        assert doc_id is None

    async def test_ingest_result_to_knowledge_write_failure_returns_none(self) -> None:
        """入库写入失败时降级返回 None。"""
        agent = ImageGeneratorAgent(settings=_image_settings())
        session = MagicMock()
        session.add = MagicMock()
        session.flush = AsyncMock(side_effect=RuntimeError("db unavailable"))

        doc_id = await agent.ingest_result_to_knowledge(
            session,
            prompt="原始提示词",
            enhanced_prompt="增强提示词",
            image_url="/static/images/tenant-a/img.png",
            category="digital",
            quality_score=0.95,
            tenant_id="tenant-a",
        )

        assert doc_id is None


# --------------------------------------------------------------------------- #
# VideoGeneratorAgent
# --------------------------------------------------------------------------- #


class TestVideoGeneratorBehavior:
    """VideoGeneratorAgent.execute 行为。"""

    async def test_missing_storyboard_returns_failure(self) -> None:
        """无分镜脚本时返回失败结果。"""
        agent = VideoGeneratorAgent(settings=_video_settings())

        result = await agent.execute(AgentState())

        assert result.success is False
        assert result.error is not None and "缺少分镜脚本" in result.error

    async def test_prompt_template_missing_uses_scene_visual_prompt(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """未注册场景模板时直接使用场景自带 visual_prompt。"""
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
        )

        with patch.object(agent, "get_prompt", return_value=None):
            result = await agent.execute(_video_state())

        assert result.success is True
        video = result.data["generated_video"]
        assert "Product hero shot" in video["visual_prompt"]

    async def test_llm_optimized_scene_prompt_used(
        self,
        storage_backend: LocalStorageBackend,
        noop_recorder: None,
    ) -> None:
        """LLM 优化成功时视频提示词采用 LLM 返回内容。"""
        llm = FakeListChatModel(responses=["LLM 视频提示词"])
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
            llm=llm,
        )
        provider = _FakeVideoProvider()

        with patch.object(
            ProviderFactory, "get_video_provider", new=AsyncMock(return_value=provider)
        ):
            result = await agent.execute(_video_state())

        assert result.success is True
        video = result.data["generated_video"]
        assert video["visual_prompt"] == "LLM 视频提示词"

    async def test_provider_lookup_exception_falls_back_to_placeholder(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """获取 Provider 抛异常时回落 mock 占位视频。"""
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
        )

        with patch.object(
            ProviderFactory,
            "get_video_provider",
            new=AsyncMock(side_effect=RuntimeError("db down")),
        ):
            result = await agent.execute(_video_state())

        assert result.success is True
        video = result.data["generated_video"]
        assert video["metadata"]["is_mock"] is True

    async def test_duration_over_limit_clipped_to_ten_seconds(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """分镜总时长超过 10 秒时裁剪为 10 秒。"""
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
        )

        result = await agent.execute(_video_state(_storyboard(total_duration=15.0)))

        assert result.success is True
        assert result.data["generated_video"]["duration"] == 10.0

    async def test_provider_failure_with_mock_enabled_falls_back_to_placeholder(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """Provider 调用抛 ProviderUnavailableError 且允许 mock 时回落占位视频。"""
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
        )
        failing = _FakeVideoProvider(fail=True)

        with patch.object(
            ProviderFactory, "get_video_provider", new=AsyncMock(return_value=failing)
        ):
            result = await agent.execute(_video_state())

        assert result.success is True
        video = result.data["generated_video"]
        assert video["metadata"]["is_mock"] is True
        assert video["metadata"]["provider"] == "mock"

    async def test_provider_failure_with_mock_disabled_fails(self) -> None:
        """Provider 调用失败且禁用 mock 时向上失败。"""
        agent = VideoGeneratorAgent(settings=_video_settings(allow_mock_assets=False))
        failing = _FakeVideoProvider(fail=True)

        with patch.object(
            ProviderFactory, "get_video_provider", new=AsyncMock(return_value=failing)
        ):
            result = await agent.execute(_video_state())

        assert result.success is False
        assert result.error is not None and "视频生成失败" in result.error

    async def test_provider_unavailable_with_mock_disabled_fails(self) -> None:
        """Provider 不可用且禁用 mock 时 fail-closed。"""
        agent = VideoGeneratorAgent(settings=_video_settings(allow_mock_assets=False))

        result = await agent.execute(_video_state())

        assert result.success is False
        assert result.error is not None and "视频生成失败" in result.error
        assert result.data == {}

    async def test_storage_failure_wrapped_as_failure_result(self) -> None:
        """存储写入失败时异常包装为失败结果。"""
        agent = VideoGeneratorAgent(
            storage_backend=_FailingStorage(),  # type: ignore[arg-type]
            settings=_video_settings(),
        )

        result = await agent.execute(_video_state())

        assert result.success is False
        assert result.error is not None and "视频生成失败" in result.error

    async def test_tenant_resolved_from_generation_request(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """state.tenant_id 为空时使用 generation_request 的租户。"""
        agent = VideoGeneratorAgent(storage_backend=storage_backend)
        state = _video_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id="tenant-req"),
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_video"]["url"]
        assert "/videos/tenant-req/" in url

    async def test_tenant_resolved_from_product_info(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """请求租户为空时回退到 product_info 上的租户。"""
        agent = VideoGeneratorAgent(storage_backend=storage_backend)
        product = _TenantProduct(
            product_id="prod_001",
            name="智能手表",
            category=ProductCategory.DIGITAL,
            description=PRODUCT_DESCRIPTION,
            tenant_id="tenant-prod",
        )
        state = _video_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id=""),
            product_info=product,
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_video"]["url"]
        assert "/videos/tenant-prod/" in url

    async def test_tenant_falls_back_to_system(self, storage_backend: LocalStorageBackend) -> None:
        """所有租户来源为空时回退到 system。"""
        agent = VideoGeneratorAgent(storage_backend=storage_backend)
        state = _video_state(
            tenant_id="",
            generation_request=GenerationRequest(tenant_id=""),
        )

        result = await agent.execute(state)

        assert result.success is True
        url = result.data["generated_video"]["url"]
        assert "/videos/system/" in url

    async def test_empty_scenes_uses_default_video_prompt(
        self, storage_backend: LocalStorageBackend
    ) -> None:
        """分镜场景为空时使用默认视频生成提示词。"""
        agent = VideoGeneratorAgent(
            storage_backend=storage_backend,
            settings=_video_settings(),
        )
        provider = _FakeVideoProvider()

        with patch.object(
            ProviderFactory, "get_video_provider", new=AsyncMock(return_value=provider)
        ):
            result = await agent.execute(_video_state(_storyboard(scenes=[])))

        assert result.success is True
        video = result.data["generated_video"]
        assert video["visual_prompt"] == "A high-quality product promotional video"
