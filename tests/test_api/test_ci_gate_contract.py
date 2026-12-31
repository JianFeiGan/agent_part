"""CI 质量门禁契约测试。

Description:
    断言交付门禁配置（`.github/workflows/ci.yml` 与 `pyproject.toml`）符合
    开发规范的门禁语义：后端四道质量门（格式化、静态检查、类型检查、
    测试与覆盖率）均存在且为阻塞式，门禁配置中不得出现 continue-on-error
    这类非阻塞标记；覆盖率门槛不得低于规范要求的 80%，且流水线与本地
    配置两处保持一致。任何人把门槛下调或把某道门改成非阻塞式，本文件
    都会立即失败。
@author ganjianfei
@version 1.0.0
2026-12-31
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CI_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "ci.yml"
_PYPROJECT_PATH = _REPO_ROOT / "pyproject.toml"

# 开发规范（AGENTS.md 7.2 测试规范 / CONTRIBUTING.md 测试规范）要求覆盖率 >= 80%。
SPEC_MIN_COVERAGE = 80.0

# 后端四道质量门的命令识别特征：命令片段 -> 门禁名称。
_BACKEND_GATES: dict[str, str] = {
    "ruff format --check": "格式化检查",
    "ruff check": "静态检查",
    "mypy src/": "类型检查",
    "--cov": "测试与覆盖率",
}

_COV_FAIL_UNDER_RE = re.compile(r"--cov-fail-under=(\d+(?:\.\d+)?)")


def _load_ci_workflow() -> dict[str, Any]:
    """读取并解析 CI 流水线配置。"""
    parsed: dict[str, Any] = yaml.safe_load(_CI_WORKFLOW_PATH.read_text(encoding="utf-8"))
    return parsed


def _backend_steps() -> list[dict[str, Any]]:
    """返回 backend job 的步骤列表。"""
    workflow = _load_ci_workflow()
    steps: list[dict[str, Any]] = workflow["jobs"]["backend"]["steps"]
    return steps


def _find_backend_gate_step(marker: str, gate_name: str) -> dict[str, Any]:
    """按命令特征在 backend job 中定位唯一一道质量门。"""
    matched = [step for step in _backend_steps() if marker in str(step.get("run", ""))]
    assert len(matched) == 1, (
        f"backend job 中应恰好有一道「{gate_name}」门（命令含 {marker!r}），"
        f"实际匹配 {len(matched)} 处"
    )
    return matched[0]


def _pyproject_fail_under() -> float:
    """读取 pyproject.toml 中的本地覆盖率门槛。"""
    config = tomllib.loads(_PYPROJECT_PATH.read_text(encoding="utf-8"))
    report: dict[str, Any] = config["tool"]["coverage"]["report"]
    value = report.get("fail_under")
    assert value is not None, "pyproject.toml 缺少 [tool.coverage.report] fail_under"
    return float(value)


def _ci_fail_under() -> float:
    """读取 CI 流水线 pytest 门上的覆盖率门槛。"""
    step = _find_backend_gate_step("pytest", "测试与覆盖率")
    match = _COV_FAIL_UNDER_RE.search(str(step.get("run", "")))
    assert match is not None, "CI pytest 门缺少 --cov-fail-under 门槛，覆盖率门不完整"
    return float(match.group(1))


class TestBackendQualityGates:
    """后端四道质量门的形态契约。"""

    def test_all_four_gates_present_in_backend_job(self) -> None:
        """后端四道质量门在 backend job 中都必须存在。"""
        for marker, gate_name in _BACKEND_GATES.items():
            _find_backend_gate_step(marker, gate_name)

    def test_no_continue_on_error_marker_anywhere(self) -> None:
        """门禁配置中任何 continue-on-error 非阻塞标记都视为缺陷。"""
        workflow = _load_ci_workflow()
        offenders: list[str] = []
        for job_id, job in workflow["jobs"].items():
            if job.get("continue-on-error") not in (None, False):
                offenders.append(f"jobs.{job_id}.continue-on-error")
            for index, step in enumerate(job.get("steps", [])):
                if step.get("continue-on-error") not in (None, False):
                    label = step.get("name", step.get("uses", "?"))
                    offenders.append(
                        f"jobs.{job_id}.steps[{index}] ({label}) 标记了 continue-on-error"
                    )
        assert offenders == [], f"存在非阻塞门禁标记：{offenders}"

    def test_backend_gates_are_blocking_steps(self) -> None:
        """后端四道质量门均不得被显式标记为非阻塞。"""
        for marker, gate_name in _BACKEND_GATES.items():
            step = _find_backend_gate_step(marker, gate_name)
            assert step.get("continue-on-error") in (None, False), (
                f"「{gate_name}」门不得标记 continue-on-error"
            )


class TestCoverageThreshold:
    """覆盖率门槛的数值契约。"""

    def test_pyproject_threshold_not_below_spec(self) -> None:
        """本地覆盖率门槛不得低于规范值。"""
        threshold = _pyproject_fail_under()
        assert threshold >= SPEC_MIN_COVERAGE, (
            f"pyproject.toml fail_under={threshold} 低于规范要求 {SPEC_MIN_COVERAGE}"
        )

    def test_ci_threshold_not_below_spec(self) -> None:
        """流水线覆盖率门槛不得低于规范值。"""
        threshold = _ci_fail_under()
        assert threshold >= SPEC_MIN_COVERAGE, (
            f"CI --cov-fail-under={threshold} 低于规范要求 {SPEC_MIN_COVERAGE}"
        )

    def test_ci_and_pyproject_thresholds_match(self) -> None:
        """流水线与本地配置的覆盖率门槛保持一致。"""
        assert _ci_fail_under() == _pyproject_fail_under(), (
            "CI --cov-fail-under 与 pyproject.toml fail_under 不一致"
        )
