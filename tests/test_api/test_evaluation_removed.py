"""
RAG 评测模块下线契约测试。

Description:
    断言已下线的 /api/v1/evaluation/* 路由不再注册于应用路由与 OpenAPI，
    同时知识库等真实业务路由不受影响。
@author ganjianfei
@version 1.0.0
2026-12-31
"""

from fastapi.testclient import TestClient
from main import app

# 已下线的评测端点（方法, 路径）
_REMOVED_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/v1/evaluation/hit-rate"),
    ("POST", "/api/v1/evaluation/compare"),
    ("GET", "/api/v1/evaluation/report"),
    ("GET", "/api/v1/evaluation/optimize-suggestions"),
)

# 必须保持注册的真实业务路径
_KEPT_PATHS: tuple[str, ...] = (
    "/api/v1/knowledge/documents",
    "/api/v1/knowledge/search",
)


def test_evaluation_paths_absent_from_openapi() -> None:
    """OpenAPI 文档中不出现任何 /api/v1/evaluation/* 路径。"""
    paths = app.openapi()["paths"]

    assert not [p for p in paths if p.startswith("/api/v1/evaluation")]
    for _method, path in _REMOVED_ENDPOINTS:
        assert path not in paths


def test_evaluation_paths_absent_from_app_routes() -> None:
    """应用已注册路由中不出现任何 /api/v1/evaluation/* 路径。"""
    route_paths = {getattr(route, "path", "") for route in app.routes}

    assert not [p for p in route_paths if p.startswith("/api/v1/evaluation")]


def test_evaluation_endpoints_return_404() -> None:
    """访问已下线的评测端点返回 404。"""
    client = TestClient(app)

    for method, path in _REMOVED_ENDPOINTS:
        response = client.request(method, path)
        assert response.status_code == 404, f"{method} {path} 应返回 404"


def test_knowledge_paths_still_registered() -> None:
    """知识库真实路径仍注册在路由与 OpenAPI 中。"""
    paths = app.openapi()["paths"]
    route_paths = {getattr(route, "path", "") for route in app.routes}

    for path in _KEPT_PATHS:
        assert path in paths
        assert path in route_paths
