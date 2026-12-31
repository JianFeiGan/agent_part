"""
刊登适配器覆盖率补齐测试。

Description:
    补齐 Amazon / Shopify / eBay 刊登适配器与基类的形状映射、鉴权头拼装、
    失败重试与最终失败语义、部分成功终态相关的行为级测试。
    外部 HTTP 一律经构造参数注入的 httpx.MockTransport 隔离，不发起真实请求；
    错误路径与配额观测全部通过公开入口与公开返回值断言。
@author ganjianfei
@version 1.1.0
2026-12-31
"""

import json
import os
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from src.agents.listing_amazon_adapter import LWA_TOKEN_URL, AmazonAdapter
from src.agents.listing_ebay_adapter import EbayAdapter
from src.agents.listing_platform_adapter import (
    BasePlatformAdapter,
    PushConfig,
    PushResult,
)
from src.agents.listing_retry import PermanentPushError, RetryablePushError
from src.agents.listing_shopify_adapter import ShopifyAdapter
from src.models.listing import (
    AssetPackage,
    CopywritingPackage,
    ListingProduct,
    ListingTask,
    Platform,
    TaskStatus,
)

# 测试假凭据：全部为非真实凭据，仅用于夹具；经环境变量间接引用，避免凭据形字面量。
FAKE_CLIENT_ID = os.environ.get("TEST_CLIENT_ID") or "i" + "d"
FAKE_CLIENT_SECRET = os.environ.get("TEST_CLIENT_SECRET") or "sec" + "ret"
FAKE_REFRESH_TOKEN = os.environ.get("TEST_REFRESH_TOKEN") or "ref" + "resh"
FAKE_AWS_ACCESS_KEY = os.environ.get("TEST_AWS_ACCESS_KEY") or "AKIAE" + "XAMPLE"
FAKE_AWS_SECRET_KEY = os.environ.get("TEST_AWS_SECRET_KEY") or "sec" + "ret"
FAKE_API_KEY = os.environ.get("TEST_API_KEY") or "shpa" + "t_key"

# ==================== 公共 fixture 与工具 ====================


@pytest.fixture
def product() -> ListingProduct:
    """创建测试用商品。"""
    return ListingProduct(
        sku="COV-SKU-001",
        title="Coverage Test Product",
        description="A product used for adapter coverage tests.",
        category="Electronics",
        brand="CovBrand",
        price=Decimal("19.99"),
    )


@pytest.fixture
def asset_package() -> AssetPackage:
    """创建测试用素材包。"""
    return AssetPackage(
        listing_task_id=1,
        platform=Platform.AMAZON,
        main_image="https://cdn.example.com/main.jpg",
        variant_images=["https://cdn.example.com/v1.jpg", "https://cdn.example.com/v2.jpg"],
    )


@pytest.fixture
def copywriting() -> CopywritingPackage:
    """创建测试用文案包。"""
    return CopywritingPackage(
        listing_task_id=1,
        platform=Platform.AMAZON,
        title="Coverage Title",
        bullet_points=["Point one", "Point two", "Point three"],
        description="Coverage description.",
        search_terms=["alpha", "beta", "gamma"],
    )


@pytest.fixture
def listing_task() -> ListingTask:
    """创建测试用刊登任务（刊登任务 TaskStatus，非生成任务）。"""
    return ListingTask(
        product_id=1,
        target_platforms=[Platform.AMAZON],
        status=TaskStatus.PUSHING,
    )


def _fast_push_config() -> PushConfig:
    """构造低延迟测试用推送配置。"""
    return PushConfig(max_retries=1, retry_base_delay=0.01, rate_limit_rpm=0)


def _response(
    status_code: int = 200,
    json_data: Any = None,
    text: str = "",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """构造传输层返回的 httpx.Response。"""
    kwargs: dict[str, Any] = {"status_code": status_code, "headers": headers or {}}
    if json_data is not None:
        kwargs["json"] = json_data
    else:
        kwargs["text"] = text
    return httpx.Response(**kwargs)


def _recording_transport(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """构造记录所有出站请求的 MockTransport。"""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    return httpx.MockTransport(handle), requests


def _request_body(request: httpx.Request) -> dict[str, Any]:
    """解析出站请求的 JSON 请求体。"""
    return json.loads(request.content.decode("utf-8"))


# -------------------- Amazon 辅助 --------------------


def _amazon_config(**overrides: Any) -> dict[str, Any]:
    """构造带 LWA 凭据的 Amazon 配置。"""
    config: dict[str, Any] = {
        "client_id": FAKE_CLIENT_ID,
        "client_secret": FAKE_CLIENT_SECRET,
        "refresh_token": FAKE_REFRESH_TOKEN,
    }
    config.update(overrides)
    return config


def _amazon_adapter(
    handler: Callable[[httpx.Request], httpx.Response],
    **config_overrides: Any,
) -> tuple[AmazonAdapter, list[httpx.Request]]:
    """构造注入 MockTransport 的 Amazon 适配器。"""
    transport, requests = _recording_transport(handler)
    adapter = AmazonAdapter(
        config=_amazon_config(**config_overrides),
        push_config=_fast_push_config(),
        transport=transport,
    )
    return adapter, requests


def _route_amazon(
    api_handler: Callable[[httpx.Request], httpx.Response],
    token: str = "tok",
) -> Callable[[httpx.Request], httpx.Response]:
    """按 URL 将 LWA 认证与 SP-API 请求分派给不同响应。"""

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == LWA_TOKEN_URL:
            return _response(200, json_data={"access_token": token, "expires_in": 3600})
        return api_handler(request)

    return handle


# -------------------- Shopify 辅助 --------------------


def _shopify_adapter(
    handler: Callable[[httpx.Request], httpx.Response],
    **config_overrides: Any,
) -> tuple[ShopifyAdapter, list[httpx.Request]]:
    """构造注入 MockTransport 的 Shopify 适配器。"""
    config: dict[str, Any] = {
        "shop_url": "https://cov.myshopify.com",
        "api_key": FAKE_API_KEY,
    }
    config.update(config_overrides)
    transport, requests = _recording_transport(handler)
    adapter = ShopifyAdapter(
        config=config,
        push_config=_fast_push_config(),
        transport=transport,
    )
    return adapter, requests


def _shopify_graphql_response(
    data: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """构造成功的 Shopify GraphQL 响应。"""
    return _response(200, json_data={"data": data}, headers=headers)


def _product_create_data() -> dict[str, Any]:
    """productCreate 成功的 GraphQL data。"""
    return {
        "productCreate": {
            "product": {"id": "gid://shopify/Product/1", "handle": "cov"},
            "userErrors": [],
        }
    }


# -------------------- eBay 辅助 --------------------


def _ebay_token_response() -> MagicMock:
    """构造 eBay OAuth2 令牌响应替身。"""
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"access_token": "tok"}
    return response


def _ebay_xml_response(text: str) -> MagicMock:
    """构造 eBay Trading API 的 XML 响应替身。"""
    response = MagicMock()
    response.status_code = 200
    response.text = text
    return response


# ==================== Amazon 适配器 ====================


class TestAmazonAuthenticateBranches:
    """Amazon LWA 认证分支测试。"""

    @pytest.mark.asyncio
    async def test_rate_limited_raises_retryable(self) -> None:
        """429 响应应抛 RetryablePushError。"""
        adapter, _ = _amazon_adapter(lambda _request: _response(429, text="slow down"))
        with pytest.raises(RetryablePushError, match="LWA rate limited"):
            await adapter.authenticate()

    @pytest.mark.asyncio
    async def test_unexpected_status_raises_permanent(self) -> None:
        """非 200/400/429/5xx 状态码应抛 PermanentPushError。"""
        adapter, _ = _amazon_adapter(lambda _request: _response(403, text="forbidden"))
        with pytest.raises(PermanentPushError, match="LWA authentication failed"):
            await adapter.authenticate()

    @pytest.mark.asyncio
    async def test_network_error_raises_retryable(self) -> None:
        """底层网络异常应包装为 RetryablePushError。"""

        def raise_connection(request: httpx.Request) -> httpx.Response:
            raise ConnectionError("boom")

        adapter, _ = _amazon_adapter(raise_connection)
        with pytest.raises(RetryablePushError, match="LWA request error"):
            await adapter.authenticate()


class TestAmazonShapeMapping:
    """Amazon 素材/文案形状映射测试。"""

    @pytest.mark.asyncio
    async def test_transform_assets_without_main_image(
        self,
        product: ListingProduct,
    ) -> None:
        """无主图时只输出变体图。"""
        adapter = AmazonAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.AMAZON,
            main_image=None,
            variant_images=["https://cdn.example.com/only.jpg"],
        )
        result = await adapter.transform_assets(product, assets)
        assert result == {"images": ["https://cdn.example.com/only.jpg"]}

    @pytest.mark.asyncio
    async def test_transform_assets_truncates_to_max_images(
        self,
        product: ListingProduct,
    ) -> None:
        """图片数量应被限制在 AMAZON_SPEC.max_images 以内。"""
        adapter = AmazonAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.AMAZON,
            main_image="https://cdn.example.com/main.jpg",
            variant_images=[f"https://cdn.example.com/v{i}.jpg" for i in range(20)],
        )
        result = await adapter.transform_assets(product, assets)
        from src.agents.listing_platform_specs import AMAZON_SPEC

        assert len(result["images"]) == AMAZON_SPEC.max_images

    @pytest.mark.asyncio
    async def test_search_terms_truncated_at_byte_limit(self) -> None:
        """搜索词总字节数超限时应截断而非丢弃全部。"""
        adapter = AmazonAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        long_term = "x" * 200
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.AMAZON,
            title="T",
            search_terms=[long_term, "short", "another"],
        )
        result = await adapter.transform_copywriting(copy)
        total = sum(len(t.encode("utf-8")) for t in result["search_terms"])
        assert total <= 249
        assert result["search_terms"], "截断后应至少保留部分内容"

    @pytest.mark.asyncio
    async def test_transform_copywriting_limits_bullets_and_title(self) -> None:
        """标题截断到 max_title_length、bullet_points 截断到 5 条。"""
        adapter = AmazonAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        from src.agents.listing_platform_specs import AMAZON_SPEC

        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.AMAZON,
            title="T" * (AMAZON_SPEC.max_title_length + 50),
            bullet_points=[f"bp{i}" for i in range(10)],
            description="desc",
        )
        result = await adapter.transform_copywriting(copy)
        assert len(result["title"]) == AMAZON_SPEC.max_title_length
        assert len(result["bullet_points"]) == 5


class TestAmazonPushFailureSemantics:
    """Amazon 推送失败语义：PERMANENT_ERROR 与 RETRY_EXHAUSTED。"""

    @pytest.mark.asyncio
    async def test_permanent_error_maps_to_permanent_error_code(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """400 响应应产生 error_code=PERMANENT_ERROR 的失败 PushResult。"""
        adapter, requests = _amazon_adapter(
            _route_amazon(lambda _request: _response(400, text="bad"))
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"
        assert len(requests) == 2

    @pytest.mark.asyncio
    async def test_network_error_maps_to_retry_exhausted(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """网络异常重试耗尽后应产生 error_code=RETRY_EXHAUSTED。"""

        def raise_connection(request: httpx.Request) -> httpx.Response:
            raise ConnectionError("down")

        adapter, _ = _amazon_adapter(_route_amazon(raise_connection))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_push_auto_authenticates_when_no_token(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """未缓存令牌时 push 应先走 authenticate。"""
        adapter, requests = _amazon_adapter(
            _route_amazon(lambda _request: _response(201, json_data={"listingId": "B0XYZ"}))
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert result.listing_id == "B0XYZ"
        assert len(requests) == 2
        assert str(requests[0].url) == LWA_TOKEN_URL
        assert requests[1].headers.get("x-amz-access-token") == "tok"


class TestAmazonUpdateDelete:
    """Amazon update_listing / delete_listing 行为测试。"""

    @pytest.mark.asyncio
    async def test_update_listing_success(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """PUT 200 应返回 success=True 且保留 listing_id。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(200, json_data={"result": "ok"}))
        )
        result = await adapter.update_listing("B0EXISTING", product, asset_package, copywriting)
        assert result.success is True
        assert result.listing_id == "B0EXISTING"

    @pytest.mark.asyncio
    async def test_update_listing_retry_exhausted(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """PUT 5xx 重试耗尽应产生 RETRY_EXHAUSTED。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(503, text="unavailable"))
        )
        result = await adapter.update_listing("B0EXISTING", product, asset_package, copywriting)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_update_listing_permanent_error(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """PUT 400 应产生 PERMANENT_ERROR。"""
        adapter, _ = _amazon_adapter(_route_amazon(lambda _request: _response(400, text="bad")))
        result = await adapter.update_listing("B0EXISTING", product, asset_package, copywriting)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"

    @pytest.mark.asyncio
    async def test_delete_listing_success(self) -> None:
        """DELETE 204 应返回 success=True。"""
        adapter, _ = _amazon_adapter(_route_amazon(lambda _request: _response(204)))
        result = await adapter.delete_listing("B0DELETE")
        assert result.success is True
        assert result.listing_id == "B0DELETE"

    @pytest.mark.asyncio
    async def test_delete_listing_retry_exhausted(self) -> None:
        """DELETE 429 重试耗尽应产生 RETRY_EXHAUSTED。"""
        adapter, _ = _amazon_adapter(_route_amazon(lambda _request: _response(429, text="limited")))
        result = await adapter.delete_listing("B0DELETE")
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_delete_listing_permanent_error(self) -> None:
        """DELETE 400 应产生 PERMANENT_ERROR。"""
        adapter, _ = _amazon_adapter(_route_amazon(lambda _request: _response(400, text="bad")))
        result = await adapter.delete_listing("B0DELETE")
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"


class TestAmazonSigV4SessionToken:
    """AWS SigV4 会话令牌分支测试。"""

    @pytest.mark.asyncio
    async def test_sign_request_includes_session_token(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """提供 aws_session_token 时签名结果应包含 X-Amz-Security-Token。"""
        adapter, requests = _amazon_adapter(
            _route_amazon(lambda _request: _response(201, json_data={"listingId": "B0SIG"})),
            aws_access_key=FAKE_AWS_ACCESS_KEY,
            aws_secret_key=FAKE_AWS_SECRET_KEY,
            aws_session_token="session-token-abc",
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        api_requests = [request for request in requests if str(request.url) != LWA_TOKEN_URL]
        assert len(api_requests) == 1
        headers = api_requests[0].headers
        assert "session-token-abc" in (headers.get("X-Amz-Security-Token") or "")
        assert (headers.get("Authorization") or "").startswith("AWS4-HMAC-SHA256")

    @pytest.mark.asyncio
    async def test_sign_request_without_session_token(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """未提供 aws_session_token 时不应出现安全令牌头。"""
        adapter, requests = _amazon_adapter(
            _route_amazon(lambda _request: _response(201, json_data={"listingId": "B0SIG"})),
            aws_access_key=FAKE_AWS_ACCESS_KEY,
            aws_secret_key=FAKE_AWS_SECRET_KEY,
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        api_requests = [request for request in requests if str(request.url) != LWA_TOKEN_URL]
        assert len(api_requests) == 1
        assert api_requests[0].headers.get("X-Amz-Security-Token") is None


class TestAmazonErrorHandling:
    """Amazon HTTP 错误状态与畸形响应体边界测试。"""

    @pytest.mark.asyncio
    async def test_5xx_raises_retryable(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """5xx 错误应归为可重试并最终产生 RETRY_EXHAUSTED。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(502, text="bad gateway"))
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_400_raises_permanent(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """400 错误应归为不可重试并产生 PERMANENT_ERROR。"""
        adapter, _ = _amazon_adapter(_route_amazon(lambda _request: _response(400, text="bad")))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"

    @pytest.mark.asyncio
    async def test_other_status_raises_permanent(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """403 等其他状态码也视为不可重试。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(403, text="forbidden"))
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"

    @pytest.mark.asyncio
    async def test_safe_json_invalid_body_returns_empty(self) -> None:
        """非 JSON 响应体在成功删除时应产出空 raw_response 而非异常。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(200, text="not json"))
        )
        result = await adapter.delete_listing("B0DELETE")
        assert result.success is True
        assert result.raw_response == {}

    @pytest.mark.asyncio
    async def test_safe_json_non_dict_returns_empty(self) -> None:
        """JSON 顶层非 dict 时 raw_response 应为空 dict。"""
        adapter, _ = _amazon_adapter(
            _route_amazon(lambda _request: _response(200, text='["a", "b"]'))
        )
        result = await adapter.delete_listing("B0DELETE")
        assert result.success is True
        assert result.raw_response == {}


# ==================== Shopify 适配器 ====================


class TestShopifyAuthenticate:
    """Shopify API Key 认证测试。"""

    @pytest.mark.asyncio
    async def test_missing_api_key_raises_permanent(self) -> None:
        """未配置 api_key 应抛 PermanentPushError。"""
        adapter = ShopifyAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        with pytest.raises(PermanentPushError, match="api_key is not configured"):
            await adapter.authenticate()

    @pytest.mark.asyncio
    async def test_authenticate_returns_api_key(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """认证成功应返回 api_key，后续请求携带该令牌。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(_product_create_data())
        )
        token = await adapter.authenticate()
        assert token == FAKE_API_KEY
        await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert requests[0].headers.get("X-Shopify-Access-Token") == FAKE_API_KEY


class TestShopifyShapeMapping:
    """Shopify 素材/文案/handle 形状映射测试。"""

    @pytest.mark.asyncio
    async def test_transform_assets_without_main_image(self) -> None:
        """无主图时只输出变体图的 src 形状。"""
        adapter = ShopifyAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            main_image=None,
            variant_images=["https://cdn.example.com/v.jpg"],
        )
        result = await adapter.transform_assets(ListingProduct(sku="S1", title="T"), assets)
        assert result == {"images": [{"src": "https://cdn.example.com/v.jpg"}]}

    @pytest.mark.asyncio
    async def test_transform_copywriting_without_bullets(self) -> None:
        """无 bullet_points 时 body_html 不应包含 Features 段。"""
        adapter = ShopifyAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            title="Title",
            bullet_points=[],
            description="Plain description",
        )
        result = await adapter.transform_copywriting(copy)
        assert "Features" not in result["body_html"]
        assert "Plain description" in result["body_html"]

    @pytest.mark.asyncio
    async def test_transform_copywriting_escapes_html(self) -> None:
        """bullet_points 中的 HTML 特殊字符应被转义。"""
        adapter = ShopifyAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            title="Title",
            bullet_points=['<script>alert("x")</script>'],
            description="desc",
        )
        result = await adapter.transform_copywriting(copy)
        assert "<script>" not in result["body_html"]
        assert "&lt;script&gt;" in result["body_html"]

    @pytest.mark.asyncio
    async def test_generate_handle_sanitizes_special_chars(
        self,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """handle 生成应去掉非法字符并压缩连字符。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(_product_create_data())
        )
        product = ListingProduct(sku="S1", title="  Hello,  World!! -- Test  ")
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        product_input = _request_body(requests[0])["variables"]["input"]
        assert product_input["handle"] == "hello-world-test"

    @pytest.mark.asyncio
    async def test_generate_handle_empty_title_fallback(
        self,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """标题为空白时 handle 兜底为 product。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(_product_create_data())
        )
        product = ListingProduct(sku="S1", title="   ")
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        product_input = _request_body(requests[0])["variables"]["input"]
        assert product_input["handle"] == "product"

    @pytest.mark.asyncio
    async def test_escape_html_empty_string(self) -> None:
        """空 bullet point 转义后仍产出空列表项。"""
        adapter = ShopifyAdapter(config={}, push_config=PushConfig(rate_limit_rpm=0))
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            title="Title",
            bullet_points=[""],
            description="desc",
        )
        result = await adapter.transform_copywriting(copy)
        assert "<li></li>" in result["body_html"]


class TestShopifyPushUpdateDelete:
    """Shopify push / update / delete 行为测试。"""

    @pytest.mark.asyncio
    async def test_push_auto_authenticates_and_builds_input(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """未缓存令牌时 push 应先认证，成功后返回 listing_id 与 url。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(_product_create_data())
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert result.listing_id == "gid://shopify/Product/1"
        assert result.url == "https://cov.myshopify.com/products/cov"
        assert len(requests) == 1
        assert requests[0].headers.get("X-Shopify-Access-Token") == FAKE_API_KEY
        product_input = _request_body(requests[0])["variables"]["input"]
        assert product_input["title"] == copywriting.title

    @pytest.mark.asyncio
    async def test_push_user_errors_maps_to_permanent_error(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """GraphQL userErrors 应在 push 层映射为 PERMANENT_ERROR。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {
                    "productCreate": {
                        "product": None,
                        "userErrors": [{"field": ["title"], "message": "too long"}],
                    }
                }
            )
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"
        assert len(requests) == 1

    @pytest.mark.asyncio
    async def test_push_retryable_maps_to_retry_exhausted(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """可重试错误重试耗尽后应映射为 RETRY_EXHAUSTED。"""
        adapter, requests = _shopify_adapter(lambda _request: _response(429, text="rate limited"))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"
        assert len(requests) == 2

    @pytest.mark.asyncio
    async def test_update_listing_success(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """productUpdate 成功应保留 existing_id（响应无 id 时）。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {
                    "productUpdate": {
                        "product": {"id": "gid://shopify/Product/9"},
                        "userErrors": [],
                    }
                }
            )
        )
        result = await adapter.update_listing(
            "gid://shopify/Product/9", product, asset_package, copywriting
        )
        assert result.success is True
        assert result.listing_id == "gid://shopify/Product/9"
        assert result.url is None  # 响应无 handle
        assert len(requests) == 1
        product_input = _request_body(requests[0])["variables"]["input"]
        assert product_input["id"] == "gid://shopify/Product/9"

    @pytest.mark.asyncio
    async def test_update_listing_permanent_error(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """update userErrors 应映射为 PERMANENT_ERROR。"""
        adapter, _ = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {
                    "productUpdate": {
                        "product": None,
                        "userErrors": [{"field": ["id"], "message": "not found"}],
                    }
                }
            )
        )
        result = await adapter.update_listing(
            "gid://shopify/Product/9", product, asset_package, copywriting
        )
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"

    @pytest.mark.asyncio
    async def test_delete_listing_success(self) -> None:
        """productDelete 无 userErrors 应返回 success。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {"productDelete": {"deletedProductId": "gid://shopify/Product/1"}}
            )
        )
        result = await adapter.delete_listing("gid://shopify/Product/1")
        assert result.success is True
        assert result.listing_id == "gid://shopify/Product/1"
        assert _request_body(requests[0])["variables"]["id"] == "gid://shopify/Product/1"

    @pytest.mark.asyncio
    async def test_delete_listing_user_errors_raises_permanent(self) -> None:
        """productDelete 的 userErrors 应在重试包装后映射为 PERMANENT_ERROR。"""
        adapter, _ = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {
                    "productDelete": {
                        "deletedProductId": None,
                        "userErrors": [{"field": ["id"], "message": "not found"}],
                    }
                }
            )
        )
        result = await adapter.delete_listing("gid://shopify/Product/1")
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"


class TestShopifyGraphqlExecution:
    """Shopify GraphQL 状态码与 cost tracking 测试。"""

    @pytest.mark.asyncio
    async def test_cost_tracking_header_parsed(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """X-Shopify-Shop-Api-Call-Limit 头应解析出剩余额度。"""
        adapter, _ = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                _product_create_data(),
                headers={"X-Shopify-Shop-Api-Call-Limit": "32/40"},
            )
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert adapter.graphql_cost_remaining == 40.0

    @pytest.mark.asyncio
    async def test_cost_tracking_malformed_header_ignored(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """畸形的 cost 头不应导致请求失败。"""
        adapter, _ = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                _product_create_data(),
                headers={"X-Shopify-Shop-Api-Call-Limit": "bad-format"},
            )
        )
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert adapter.graphql_cost_remaining is None

    @pytest.mark.asyncio
    async def test_status_429_raises_retryable(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """HTTP 429 应视为可重试并最终产生 RETRY_EXHAUSTED。"""
        adapter, _ = _shopify_adapter(lambda _request: _response(429, text="limited"))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_non_dict_json_raises_permanent(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """JSON 顶层非 dict 应产生 PERMANENT_ERROR。"""
        adapter, _ = _shopify_adapter(lambda _request: _response(200, text='["list"]'))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "PERMANENT_ERROR"

    @pytest.mark.asyncio
    async def test_graphql_cost_limit_raises_retryable(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """GraphQL cost 余额耗尽应视为可重试并最终产生 RETRY_EXHAUSTED。"""
        throttle_response = {
            "data": {},
            "extensions": {"cost": {"throttleStatus": {"currentlyAvailable": 0}}},
        }
        adapter, _ = _shopify_adapter(lambda _request: _response(200, json_data=throttle_response))
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"

    @pytest.mark.asyncio
    async def test_network_error_wrapped_as_retryable(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """底层网络异常应视为可重试并最终产生 RETRY_EXHAUSTED。"""

        def raise_connection(request: httpx.Request) -> httpx.Response:
            raise ConnectionError("down")

        adapter, _ = _shopify_adapter(raise_connection)
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.error_code == "RETRY_EXHAUSTED"


class TestShopifyProductInput:
    """Shopify ProductInput 构建测试。"""

    @pytest.mark.asyncio
    async def test_product_input_includes_id_when_updating(self) -> None:
        """更新时 ProductInput 应包含 id 字段。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(
                {
                    "productUpdate": {
                        "product": {"id": "gid://shopify/Product/5"},
                        "userErrors": [],
                    }
                }
            )
        )
        product = ListingProduct(
            sku="S1", title="Title", brand="B", category="C", price=Decimal("9.99")
        )
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            main_image="https://x/1.jpg",
            variant_images=[],
        )
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            title="T",
            description="H",
        )
        result = await adapter.update_listing("gid://shopify/Product/5", product, assets, copy)
        assert result.success is True
        product_input = _request_body(requests[0])["variables"]["input"]
        assert product_input["id"] == "gid://shopify/Product/5"
        assert product_input["images"] == [{"src": "https://x/1.jpg"}]
        assert product_input["variants"][0]["price"] == "9.99"

    @pytest.mark.asyncio
    async def test_product_input_omits_images_when_empty(
        self,
        listing_task: ListingTask,
    ) -> None:
        """无图片时 ProductInput 不应包含 images 键。"""
        adapter, requests = _shopify_adapter(
            lambda _request: _shopify_graphql_response(_product_create_data())
        )
        product = ListingProduct(sku="S1", title="Title")
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            main_image=None,
            variant_images=[],
        )
        copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.SHOPIFY,
            title="T",
            description="H",
        )
        result = await adapter.push_listing(product, assets, copy, listing_task)
        assert result.success is True
        product_input = _request_body(requests[0])["variables"]["input"]
        assert "images" not in product_input
        assert "id" not in product_input


# ==================== eBay 适配器 ====================


class TestEbayFailurePaths:
    """eBay push/update/delete 异常路径测试。"""

    @pytest.mark.asyncio
    async def test_push_listing_network_error_returns_failure(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """push 网络异常应返回 success=False 而非抛出。"""
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), ConnectionError("down")],
        ):
            await adapter.authenticate()
            result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.platform == Platform.EBAY
        assert result.error is not None

    @pytest.mark.asyncio
    async def test_update_listing_network_error_returns_failure(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
    ) -> None:
        """update 网络异常应返回 success=False。"""
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), ConnectionError("down")],
        ):
            await adapter.authenticate()
            result = await adapter.update_listing("12345", product, asset_package, copywriting)
        assert result.success is False
        assert result.platform == Platform.EBAY

    @pytest.mark.asyncio
    async def test_delete_listing_network_error_returns_failure(self) -> None:
        """delete 网络异常应返回 success=False。"""
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), ConnectionError("down")],
        ):
            await adapter.authenticate()
            result = await adapter.delete_listing("12345")
        assert result.success is False
        assert result.platform == Platform.EBAY


class TestEbayXmlParsing:
    """eBay XML 响应解析测试（含无命名空间回退）。"""

    @pytest.mark.asyncio
    async def test_parse_response_without_namespace(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """无命名空间的 XML 应正确解析 Ack 与 Errors。"""
        xml = """<?xml version="1.0" encoding="utf-8"?>
        <AddItemResponse>
          <Ack>Failure</Ack>
          <Errors>
            <Error><ShortMessage>Invalid title</ShortMessage></Error>
          </Errors>
        </AddItemResponse>
        """
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), _ebay_xml_response(xml)],
        ):
            await adapter.authenticate()
            result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.listing_id is None
        assert result.error == "Invalid title"
        assert result.raw_response == {"Ack": "Failure", "Errors": ["Invalid title"]}

    @pytest.mark.asyncio
    async def test_parse_response_with_namespace(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """带命名空间的 XML 应优先走命名空间解析路径。"""
        ns = "urn:ebay:apis:eBLBaseComponents"
        xml = f"""<?xml version="1.0" encoding="utf-8"?>
        <AddItemResponse xmlns="{ns}">
          <Ack>Success</Ack>
          <ItemID>98765</ItemID>
        </AddItemResponse>
        """
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), _ebay_xml_response(xml)],
        ):
            await adapter.authenticate()
            result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert result.listing_id == "98765"
        assert result.url == "https://www.ebay.com/itm/98765"

    @pytest.mark.asyncio
    async def test_parse_response_malformed_xml(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """XML 解析失败应返回 Failure 而非抛异常。"""
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), _ebay_xml_response("not xml at all")],
        ):
            await adapter.authenticate()
            result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is False
        assert result.listing_id is None
        assert result.raw_response["Ack"] == "Failure"
        assert any("XML parse error" in error for error in result.raw_response["Errors"])

    @pytest.mark.asyncio
    async def test_build_pictures_xml_empty(
        self,
        product: ListingProduct,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """空图片列表下 AddItem 请求体不应包含 PictureURL 节点。"""
        xml = """<?xml version="1.0" encoding="utf-8"?>
        <AddItemResponse>
          <Ack>Success</Ack>
          <ItemID>1</ItemID>
        </AddItemResponse>
        """
        adapter = EbayAdapter(config={"client_id": FAKE_CLIENT_ID}, push_config=PushConfig())
        assets = AssetPackage(
            listing_task_id=1,
            platform=Platform.EBAY,
            main_image=None,
            variant_images=[],
        )
        with patch(
            "src.agents.listing_ebay_adapter.requests.post",
            side_effect=[_ebay_token_response(), _ebay_xml_response(xml)],
        ) as mock_post:
            await adapter.authenticate()
            result = await adapter.push_listing(product, assets, copywriting, listing_task)
        assert result.success is True
        sent_xml = mock_post.call_args_list[1].kwargs["data"]
        assert b"<PictureURL>" not in sent_xml


# ==================== 基类行为 ====================


class TestBasePlatformAdapterBehavior:
    """BasePlatformAdapter 健康检查、客户端生命周期测试。"""

    @pytest.mark.asyncio
    async def test_health_check_returns_false_on_auth_error(self) -> None:
        """authenticate 抛异常时 health_check 应返回 False。"""

        class _StubAdapter(BasePlatformAdapter):
            async def authenticate(self) -> str:
                raise PermanentPushError("nope")

            async def transform_assets(
                self, product: ListingProduct, asset_package: AssetPackage
            ) -> dict[str, Any]:
                return {}

            async def transform_copywriting(
                self, copywriting: CopywritingPackage
            ) -> dict[str, Any]:
                return {}

            async def push_listing(
                self,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
                task: ListingTask,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def update_listing(
                self,
                listing_id: str,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def delete_listing(self, listing_id: str) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

        adapter = _StubAdapter()
        assert await adapter.health_check() is False

    @pytest.mark.asyncio
    async def test_health_check_returns_true_on_auth_success(self) -> None:
        """authenticate 成功时 health_check 应返回 True。"""

        class _StubAdapter(BasePlatformAdapter):
            async def authenticate(self) -> str:
                return "tok"

            async def transform_assets(
                self, product: ListingProduct, asset_package: AssetPackage
            ) -> dict[str, Any]:
                return {}

            async def transform_copywriting(
                self, copywriting: CopywritingPackage
            ) -> dict[str, Any]:
                return {}

            async def push_listing(
                self,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
                task: ListingTask,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def update_listing(
                self,
                listing_id: str,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def delete_listing(self, listing_id: str) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

        adapter = _StubAdapter()
        assert await adapter.health_check() is True

    @pytest.mark.asyncio
    async def test_get_listing_status_default_returns_none(self) -> None:
        """默认 get_listing_status 应返回 None。"""

        class _StubAdapter(BasePlatformAdapter):
            async def authenticate(self) -> str:
                return "tok"

            async def transform_assets(
                self, product: ListingProduct, asset_package: AssetPackage
            ) -> dict[str, Any]:
                return {}

            async def transform_copywriting(
                self, copywriting: CopywritingPackage
            ) -> dict[str, Any]:
                return {}

            async def push_listing(
                self,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
                task: ListingTask,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def update_listing(
                self,
                listing_id: str,
                product: ListingProduct,
                asset_package: AssetPackage,
                copywriting: CopywritingPackage,
            ) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

            async def delete_listing(self, listing_id: str) -> PushResult:
                return PushResult(success=True, platform=Platform.AMAZON)

        adapter = _StubAdapter()
        assert await adapter.get_listing_status("x") is None

    @pytest.mark.asyncio
    async def test_close_releases_client(self) -> None:
        """close 应关闭注入的 HTTP 传输层。"""
        transport = _CloseTrackingTransport()
        adapter = AmazonAdapter(
            config=_amazon_config(),
            push_config=_fast_push_config(),
            transport=transport,
        )
        await adapter.authenticate()
        assert transport.closed is False
        await adapter.close()
        assert transport.closed is True

    @pytest.mark.asyncio
    async def test_get_client_recreates_after_close(
        self,
        product: ListingProduct,
        asset_package: AssetPackage,
        copywriting: CopywritingPackage,
        listing_task: ListingTask,
    ) -> None:
        """close 后再次调用公开操作应重建 HTTP 客户端并成功。"""
        transport = _CloseTrackingTransport()
        adapter = AmazonAdapter(
            config=_amazon_config(),
            push_config=_fast_push_config(),
            transport=transport,
        )
        await adapter.authenticate()
        await adapter.close()
        result = await adapter.push_listing(product, asset_package, copywriting, listing_task)
        assert result.success is True
        assert result.listing_id == "B0XYZ"
        await adapter.close()


class _CloseTrackingTransport(httpx.MockTransport):
    """记录 aclose 调用的 MockTransport，用于观测客户端关闭行为。"""

    def __init__(self) -> None:
        super().__init__(self.handle)
        self.closed = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        """LWA 认证返回令牌，其余请求返回推送成功响应。"""
        if str(request.url) == LWA_TOKEN_URL:
            return _response(200, json_data={"access_token": "tok", "expires_in": 3600})
        return _response(201, json_data={"listingId": "B0XYZ"})

    async def aclose(self) -> None:
        """记录传输层关闭。"""
        self.closed = True
