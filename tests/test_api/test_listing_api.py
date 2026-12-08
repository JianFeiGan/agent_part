"""刊登 API 测试（mock 数据库层）。"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from main import app
from sqlalchemy.exc import IntegrityError

from src.db.listing_models import ComplianceReportPO, ListingProductPO, ListingTaskPO
from src.models.listing import ListingProduct, Platform
from src.models.product import Product, ProductCategory


@pytest.fixture(autouse=True)
def _disable_auth() -> None:
    """禁用 auth 以便测试。"""
    from src.config.settings import get_settings

    settings = get_settings()
    settings.auth_enabled = False


@pytest.fixture
def client() -> TestClient:
    """创建测试客户端。"""
    return TestClient(app)


def _make_product_po(**kwargs) -> MagicMock:
    """构造模拟 ListingProductPO。"""
    defaults = {
        "id": 1,
        "sku": "TEST-001",
        "title": "Test Product",
        "description": "A test product",
        "category": "Electronics",
        "brand": "TestBrand",
        "price": None,
        "weight": None,
        "dimensions": None,
        "source_images": [],
        "attributes": {},
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    po = MagicMock(spec=ListingProductPO)
    for k, v in defaults.items():
        setattr(po, k, v)
    return po


def _make_task_po(**kwargs) -> MagicMock:
    """构造模拟 ListingTaskPO。"""
    defaults = {
        "id": 1,
        "product_sku": "TEST-001",
        "target_platforms": ["amazon"],
        "status": "pending",
        "workflow_state": None,
        "auto_execute": False,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    po = MagicMock(spec=ListingTaskPO)
    for k, v in defaults.items():
        setattr(po, k, v)
    return po


def _make_compliance_po(**kwargs) -> MagicMock:
    """构造模拟 ComplianceReportPO。"""
    defaults = {
        "id": 1,
        "task_id": 1,
        "platform": "amazon",
        "report_data": {
            "overall": "pass",
            "image_issues": [],
            "text_issues": [],
            "forbidden_words": [],
        },
        "created_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    po = MagicMock(spec=ComplianceReportPO)
    for k, v in defaults.items():
        setattr(po, k, v)
    return po


def _mock_get_db():
    """创建 get_db mock 上下文管理器。"""
    mock_session = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_session)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm, mock_session


class TestProductImportAPI:
    """测试商品导入 API。"""

    def test_import_product_success(self, client: TestClient) -> None:
        """测试成功导入商品。"""
        mock_po = _make_product_po(sku="API-TEST-001", title="Test Product via API")
        mock_repo = AsyncMock()
        mock_repo.create = AsyncMock(return_value=mock_po)

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", return_value=mock_repo),
            patch("src.agents.listing_importer.ImportProductAgent") as MockAgent,
        ):
            mock_agent = MagicMock()
            mock_agent.execute_manual.return_value = {
                "success": True,
                "product": ListingProduct(sku="API-TEST-001", title="Test Product via API"),
            }
            MockAgent.return_value = mock_agent

            response = client.post(
                "/api/v1/listing/import-product",
                json={
                    "sku": "API-TEST-001",
                    "title": "Test Product via API",
                    "description": "A test product",
                    "category": "Test",
                    "brand": "TestBrand",
                },
            )
            assert response.status_code == 201
            data = response.json()
            assert data["code"] == 200
            assert data["data"]["sku"] == "API-TEST-001"

    def test_import_product_missing_sku(self, client: TestClient) -> None:
        """测试缺少 SKU 返回验证错误。"""
        response = client.post(
            "/api/v1/listing/import-product",
            json={"title": "No SKU Product"},
        )
        assert response.status_code == 422

    def test_list_products(self, client: TestClient) -> None:
        """测试商品列表。"""
        mock_po = _make_product_po(sku="LIST-001")
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[mock_po])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", return_value=mock_repo),
        ):
            response = client.get("/api/v1/listing/products")
            assert response.status_code == 200
            data = response.json()
            assert data["code"] == 200
            assert len(data["data"]) == 1


class TestListingTaskAPI:
    """测试刊登任务 API。"""

    def test_create_task_product_not_found(self, client: TestClient) -> None:
        """测试创建任务时商品不存在返回业务码404。"""
        mock_product_repo = AsyncMock()
        mock_product_repo.get_by_field = AsyncMock(return_value=None)

        cm, _ = _mock_get_db()

        def repo_factory(model, session):
            if model is ListingProductPO:
                return mock_product_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
        ):
            response = client.post(
                "/api/v1/listing/tasks",
                json={
                    "product_sku": "NONEXISTENT-SKU",
                    "target_platforms": ["amazon", "ebay"],
                },
            )
            assert response.status_code == 201
            data = response.json()
            assert data["code"] == 404

    def test_list_tasks_empty(self, client: TestClient) -> None:
        """测试空任务列表。"""
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", return_value=mock_repo),
        ):
            response = client.get("/api/v1/listing/tasks")
            assert response.status_code == 200
            data = response.json()
            assert data["code"] == 200
            assert data["data"] == []

    def test_create_and_list_task(self, client: TestClient) -> None:
        """测试完整流程：创建任务（pending）→ 查询任务；后台工作流被隔离 mock。"""
        mock_product_po = _make_product_po(sku="FLOW-TEST-001", title="Flow Test Product")
        mock_task_po = _make_task_po(id=1, product_sku="FLOW-TEST-001", target_platforms=["amazon"])
        mock_product_repo = AsyncMock()
        mock_product_repo.get_by_field = AsyncMock(return_value=mock_product_po)
        mock_task_repo = AsyncMock()
        mock_task_repo.create = AsyncMock(return_value=mock_task_po)
        # 第一次为未终态任务查询（无），第二次为列表端点查询
        mock_task_repo.list = AsyncMock(side_effect=[[], [mock_task_po]])

        cm, mock_session = _mock_get_db()
        mock_session.begin_nested = MagicMock(return_value=_nested_cm())

        def repo_factory(model, session):
            if model is ListingProductPO:
                return mock_product_repo
            if model is ListingTaskPO:
                return mock_task_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch("src.graph.listing_workflow.ListingWorkflow") as mock_workflow_cls,
        ):
            mock_workflow_cls.return_value.run = AsyncMock(return_value={})

            # 创建任务：初始状态为 pending
            task_resp = client.post(
                "/api/v1/listing/tasks",
                json={
                    "product_sku": "FLOW-TEST-001",
                    "target_platforms": ["amazon"],
                },
            )
            assert task_resp.status_code == 201
            task_data = task_resp.json()
            assert task_data["data"]["product_sku"] == "FLOW-TEST-001"
            assert task_data["data"]["status"] == "pending"

            # 任务落库状态为 pending（非法的 "running" 已移除）
            assert mock_task_repo.create.call_args.kwargs["status"] == "pending"

            # 查询任务列表
            list_resp = client.get("/api/v1/listing/tasks")
            assert list_resp.status_code == 200
            tasks = list_resp.json()["data"]
            assert any(t["product_sku"] == "FLOW-TEST-001" for t in tasks)

    def test_existing_active_task_is_reused(self, client: TestClient) -> None:
        """同一商品已有未终态任务时，手工创建端点复用而不撞唯一索引。"""
        product_po = _make_product_po(sku="DUP-001", title="Dup Product")
        active = _make_task_po(id=7, product_sku="DUP-001", status="reviewing")
        product_repo = AsyncMock()
        product_repo.get_by_field = AsyncMock(return_value=product_po)
        task_repo = AsyncMock()
        task_repo.list = AsyncMock(return_value=[active])
        task_repo.create = AsyncMock()

        cm, mock_session = _mock_get_db()
        mock_session.begin_nested = MagicMock(return_value=_nested_cm())

        def repo_factory(model, session):
            if model is ListingProductPO:
                return product_repo
            if model is ListingTaskPO:
                return task_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch("src.api.router.listing.asyncio.create_task") as create_task,
        ):
            resp = client.post(
                "/api/v1/listing/tasks",
                json={"product_sku": "DUP-001", "target_platforms": ["amazon"]},
            )

        assert resp.status_code == 201
        data = resp.json()["data"]
        assert data["task_id"] == 7
        assert data["status"] == "reviewing"
        assert data["reused"] is True
        task_repo.create.assert_not_called()
        create_task.assert_not_called()

    def test_concurrent_insert_conflict_reuses_winner(self, client: TestClient) -> None:
        """并发插入违反唯一索引时回查并复用已提交任务，不返回 500。"""
        product_po = _make_product_po(sku="DUP-002", title="Dup Product 2")
        winner = _make_task_po(id=8, product_sku="DUP-002", status="pending")
        product_repo = AsyncMock()
        product_repo.get_by_field = AsyncMock(return_value=product_po)
        task_repo = AsyncMock()
        task_repo.list = AsyncMock(side_effect=[[], [winner]])
        task_repo.create = AsyncMock(
            side_effect=IntegrityError("INSERT", {}, Exception("duplicate"))
        )

        cm, mock_session = _mock_get_db()
        mock_session.begin_nested = MagicMock(return_value=_nested_cm())

        def repo_factory(model, session):
            if model is ListingProductPO:
                return product_repo
            if model is ListingTaskPO:
                return task_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch("src.api.router.listing.asyncio.create_task") as create_task,
        ):
            resp = client.post(
                "/api/v1/listing/tasks",
                json={"product_sku": "DUP-002", "target_platforms": ["amazon"]},
            )

        assert resp.status_code == 201
        data = resp.json()["data"]
        assert data["task_id"] == 8
        assert data["reused"] is True
        create_task.assert_not_called()


class TestComplianceAPI:
    """测试合规报告 API。"""

    def test_run_compliance_check(self, client: TestClient) -> None:
        """测试执行合规检查（加载已持久化的真实文案包）。"""
        mock_task_po = _make_task_po(id=1, product_sku="COMPL-001", target_platforms=["amazon"])
        mock_product_po = _make_product_po(sku="COMPL-001", title="Clean Product")

        mock_task_repo = AsyncMock()
        mock_task_repo.get = AsyncMock(return_value=mock_task_po)
        mock_product_repo = AsyncMock()
        mock_product_repo.get_by_field = AsyncMock(return_value=mock_product_po)

        cm, mock_session = _mock_get_db()

        def repo_factory(model, session):
            if model is ListingTaskPO:
                return mock_task_repo
            if model is ListingProductPO:
                return mock_product_repo
            return AsyncMock()

        from src.models.listing import (
            ComplianceReport,
            ComplianceStatus,
            CopywritingPackage,
        )

        mock_report = ComplianceReport(
            id=1,
            listing_task_id=1,
            platform=Platform.AMAZON,
            overall=ComplianceStatus.PASS,
        )
        persisted_copy = CopywritingPackage(
            listing_task_id=1,
            platform=Platform.AMAZON,
            title="Clean Product",
            description="A test product",
        )

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch(
                "src.api.router.listing.load_copywriting_packages",
                new_callable=AsyncMock,
                return_value={Platform.AMAZON: persisted_copy},
            ),
            patch(
                "src.api.router.listing.load_asset_packages",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "src.api.router.listing.save_compliance_reports",
                new_callable=AsyncMock,
            ) as mock_save_reports,
            patch("src.agents.listing_compliance_checker.ComplianceCheckerAgent") as MockAgent,
        ):
            mock_checker = MagicMock()
            mock_checker.execute_sync.return_value = {
                "compliance_reports": {Platform.AMAZON: mock_report},
            }
            MockAgent.return_value = mock_checker

            check_resp = client.post("/api/v1/listing/tasks/1/compliance")
            assert check_resp.status_code == 201
            data = check_resp.json()
            assert data["code"] == 200
            assert "amazon" in data["data"]
            mock_save_reports.assert_called_once()

    def test_run_compliance_check_without_packages_returns_409(self, client: TestClient) -> None:
        """无已生成文案包时返回 409，而非用空包假检查。"""
        mock_task_po = _make_task_po(id=1, product_sku="COMPL-001", target_platforms=["amazon"])
        mock_product_po = _make_product_po(sku="COMPL-001", title="Clean Product")

        mock_task_repo = AsyncMock()
        mock_task_repo.get = AsyncMock(return_value=mock_task_po)
        mock_product_repo = AsyncMock()
        mock_product_repo.get_by_field = AsyncMock(return_value=mock_product_po)

        cm, _ = _mock_get_db()

        def repo_factory(model, session):
            if model is ListingTaskPO:
                return mock_task_repo
            if model is ListingProductPO:
                return mock_product_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch(
                "src.api.router.listing.load_copywriting_packages",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "src.api.router.listing.load_asset_packages",
                new_callable=AsyncMock,
                return_value={},
            ),
        ):
            resp = client.post("/api/v1/listing/tasks/1/compliance")
            assert resp.json()["code"] == 409

    def test_get_compliance_report(self, client: TestClient) -> None:
        """测试查询合规报告。"""
        mock_report_po = _make_compliance_po(
            task_id=2,
            platform="ebay",
            report_data={
                "overall": "pass",
                "image_issues": [],
                "text_issues": [],
                "forbidden_words": [],
            },
        )
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[mock_report_po])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", return_value=mock_repo),
        ):
            report_resp = client.get("/api/v1/listing/compliance/2")
            assert report_resp.status_code == 200
            data = report_resp.json()
            assert data["code"] == 200
            assert "ebay" in data["data"]

    def test_get_compliance_report_not_found(self, client: TestClient) -> None:
        """测试查询不存在的合规报告。"""
        mock_repo = AsyncMock()
        mock_repo.list = AsyncMock(return_value=[])

        cm, _ = _mock_get_db()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", return_value=mock_repo),
        ):
            response = client.get("/api/v1/listing/compliance/9999")
            assert response.status_code == 200
            data = response.json()
            assert data["code"] == 404


def _make_visual_product() -> Product:
    """构造 Redis 中的视觉生成商品。"""
    return Product(
        product_id="prod_1",
        name="测试商品",
        category=ProductCategory.DIGITAL,
        description="用于测试一键刊登幂等性的商品描述",
    )


def _nested_cm() -> MagicMock:
    """模拟 session.begin_nested() 的异步上下文管理器。"""
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=None)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


class TestFromVisualIdempotency:
    """一键刊登的任务级幂等。"""

    def _post(
        self,
        client: TestClient,
        *,
        product_repo: AsyncMock,
        task_repo: AsyncMock,
        cm: AsyncMock,
    ) -> tuple[object, MagicMock]:
        """调用一键刊登端点并返回响应与 create_task 桩。"""
        redis = MagicMock()
        redis.get_product = AsyncMock(return_value=_make_visual_product())

        def repo_factory(model: object, _session: object) -> AsyncMock:
            if model is ListingProductPO:
                return product_repo
            if model is ListingTaskPO:
                return task_repo
            return AsyncMock()

        with (
            patch("src.api.router.listing.get_db_session", return_value=cm),
            patch("src.api.router.listing.BaseRepository", side_effect=repo_factory),
            patch("src.api.router.listing.get_redis", new=AsyncMock(return_value=redis)),
            patch(
                "src.api.router.listing._run_listing_workflow",
                new=MagicMock(return_value=None),
            ),
            patch("src.api.router.listing.asyncio.create_task") as create_task,
        ):
            resp = client.post(
                "/api/v1/listing/tasks/from-visual",
                json={"product_id": "prod_1", "target_platforms": ["amazon"]},
            )
        return resp, create_task

    def _setup(self) -> tuple[AsyncMock, AsyncMock, AsyncMock]:
        """构造商品仓储、任务仓储与带 savepoint 的会话 mock。"""
        product_po = _make_product_po(id=1, tenant_id="dev", sku="prod_1")
        product_repo = AsyncMock()
        product_repo.list = AsyncMock(return_value=[product_po])
        task_repo = AsyncMock()
        cm, session = _mock_get_db()
        session.begin_nested = MagicMock(return_value=_nested_cm())
        return product_repo, task_repo, cm

    def test_active_task_is_reused(self, client: TestClient) -> None:
        """同一商品已有未终态任务时复用，不新建、不重复启动工作流。"""
        active = _make_task_po(id=42, product_sku="prod_1", status="reviewing")
        product_repo, task_repo, cm = self._setup()
        task_repo.list = AsyncMock(return_value=[active])
        task_repo.create = AsyncMock()

        resp, create_task = self._post(
            client, product_repo=product_repo, task_repo=task_repo, cm=cm
        )

        assert resp.status_code == 201
        data = resp.json()["data"]
        assert data["task_id"] == 42
        assert data["status"] == "reviewing"
        assert data["reused"] is True
        task_repo.create.assert_not_called()
        create_task.assert_not_called()

    def test_terminal_tasks_allow_new_task(self, client: TestClient) -> None:
        """全部任务已终态时允许新建。"""
        published = _make_task_po(id=1, product_sku="prod_1", status="published")
        created = _make_task_po(id=43, product_sku="prod_1", status="pending")
        product_repo, task_repo, cm = self._setup()
        task_repo.list = AsyncMock(return_value=[published])
        task_repo.create = AsyncMock(return_value=created)

        resp, create_task = self._post(
            client, product_repo=product_repo, task_repo=task_repo, cm=cm
        )

        assert resp.json()["data"]["reused"] is False
        assert resp.json()["data"]["task_id"] == 43
        task_repo.create.assert_awaited_once()
        assert task_repo.create.call_args.kwargs["status"] == "pending"
        create_task.assert_called_once()

    def test_lookup_is_tenant_scoped(self, client: TestClient) -> None:
        """商品与任务查询都带当前租户。"""
        active = _make_task_po(id=42, product_sku="prod_1", status="pending")
        product_repo, task_repo, cm = self._setup()
        task_repo.list = AsyncMock(return_value=[active])
        task_repo.create = AsyncMock()

        self._post(client, product_repo=product_repo, task_repo=task_repo, cm=cm)

        assert product_repo.list.call_args.kwargs["tenant_id"] == "dev"
        assert task_repo.list.call_args.kwargs["tenant_id"] == "dev"

    def test_concurrent_insert_conflict_reuses_winner(self, client: TestClient) -> None:
        """并发插入违反唯一约束时，回查并复用已提交的任务。"""
        winner = _make_task_po(id=44, product_sku="prod_1", status="pending")
        product_repo, task_repo, cm = self._setup()
        task_repo.list = AsyncMock(side_effect=[[], [winner]])
        task_repo.create = AsyncMock(
            side_effect=IntegrityError("INSERT", {}, Exception("duplicate"))
        )

        resp, create_task = self._post(
            client, product_repo=product_repo, task_repo=task_repo, cm=cm
        )

        assert resp.json()["data"]["task_id"] == 44
        assert resp.json()["data"]["reused"] is True
        create_task.assert_not_called()
