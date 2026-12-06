"""效果评估领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

本模块同时承载"效果评估查询结果为空时的失败恢复"：
- 空查询按关联方案诊断三种原因：未安排检测 / 现场补测还没返回 / 复测不合格，
  并给出补测接续号，指引工程人员回修复进展续办竣工验收；
- 补报（携带已有补测接续号登记）不允许为同一样本产生第二个生效报告；
- 诊断函数同时供修复进展（竣工验收核验）和拆除任务（领班核验）复用。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

EFFECTIVE_STATUS = "已达标"


def _is_failed(report: dict[str, Any]) -> bool:
    return report.get("达标情况") == "未达标" or report.get("status") == "未达标"


def _is_effective(report: dict[str, Any]) -> bool:
    return report.get("status") == EFFECTIVE_STATUS


def _plot_for_plan(plan_code: str) -> str:
    for row in store.rows("remedy_plan"):
        try:
            code = f"REMEDY-{int(row['id']):03d}"
        except (KeyError, TypeError, ValueError):
            continue
        if code == plan_code:
            return str(row.get("关联地块", ""))
    return ""


def diagnose_section_retest(plan_code: str, retest_no: str) -> dict[str, Any]:
    """按补测接续号诊断某一施工段：复测合格 / 未安排检测 / 补测未返回 / 复测不合格。

    从未采样的区不得当成复测合格；已有未通过结论不得改成附件待传。
    """
    if not retest_no:
        return {
            "合格": False,
            "reason": "未安排检测",
            "message": "未安排检测：没有补测接续号，从未采样的区不得当成复测合格",
        }
    reports = [
        row for row in store.rows("effect_assess")
        if row.get("关联方案") == plan_code and str(row.get("补测接续号") or "") == retest_no
    ]
    if not reports:
        return {
            "合格": False,
            "reason": "未安排检测",
            "message": f"补测接续号{retest_no}下没有任何复测报告：未安排检测，不得当成复测合格",
        }
    if any(_is_effective(row) for row in reports):
        return {
            "合格": True,
            "reason": "复测合格",
            "message": f"补测接续号{retest_no}已有生效合格报告",
        }
    if any(_is_failed(row) for row in reports):
        return {
            "合格": False,
            "reason": "复测不合格",
            "message": f"补测接续号{retest_no}复测不合格：未通过结论不改成附件待传，须补测合格后再续办",
        }
    return {
        "合格": False,
        "reason": "补测未返回",
        "message": f"补测接续号{retest_no}的现场补测还没返回，待报告生效后再续办",
    }


def diagnose_plan_retest(plan_code: str) -> dict[str, Any]:
    """效果评估查询为空时按关联方案诊断失败原因，给出续办指引。"""
    reports = [
        row for row in store.rows("effect_assess")
        if not plan_code or row.get("关联方案") == plan_code
    ]
    failed = next((row for row in reports if _is_failed(row)), None)
    if failed:
        retest_no = str(failed.get("补测接续号") or "")
        return {
            "reason": "复测不合格",
            "message": (
                f"{plan_code or '当前范围'}已有复测不合格结论"
                f"（补测接续号{retest_no or '未登记'}）：列表为空不代表附件待传，"
                "未通过结论保持有效，可凭补测接续号回修复进展续办竣工验收"
            ),
            "补测接续号": retest_no or None,
            "续办模块": "remedy_progress",
            "续办动作": "阶段验收",
        }

    plot = _plot_for_plan(plan_code) if plan_code else ""
    points = [
        row for row in store.rows("sample_point")
        if plot and row.get("关联地块") == plot
    ]
    point_ids = {row.get("点位编号") for row in points}
    dispatches = [
        row for row in store.rows("sample_dispatch")
        if row.get("采样点位") in point_ids
    ]
    if not dispatches:
        return {
            "reason": "未安排检测",
            "message": (
                f"{plan_code or '当前范围'}从未采样：未安排检测，不能当成复测合格，"
                "请先在采样布点安排检测"
            ),
            "补测接续号": None,
            "续办模块": "sample_point",
            "续办动作": "设计方案",
        }
    sample_nos = {row.get("样品编号") for row in dispatches}
    detects = [
        row for row in store.rows("detect_result")
        if row.get("样品编号") in sample_nos
    ]
    in_transit = any(row.get("流转状态") != "已完成" for row in dispatches)
    waiting = any(str(row.get("判定结论") or "待测") in ("", "待测") for row in detects)
    if in_transit or waiting or not detects:
        return {
            "reason": "补测未返回",
            "message": "现场补测还没返回：样品在流转或检测中，待检测报告返回后再评估",
            "补测接续号": None,
            "续办模块": "sample_dispatch",
            "续办动作": "接收确认",
        }
    if any(row.get("判定结论") == "超标" for row in detects):
        return {
            "reason": "复测不合格",
            "message": "检测结论超标：复测不合格，请登记补测报告并凭补测接续号回修复进展续办竣工验收",
            "补测接续号": None,
            "续办模块": "remedy_progress",
            "续办动作": "阶段验收",
        }
    return {
        "reason": "待登记报告",
        "message": "检测数据已返回且未见超标，可登记效果评估报告",
        "补测接续号": None,
        "续办模块": "effect_assess",
        "续办动作": "开始评估",
    }


class EffectAssessService(BaseModuleService):
    MODULE = "effect_assess"
    ENTITY = "评估报告"
    OPERATION_TERM = "开始评估"
    ACTION_HOLD = None
    LIST_FIELDS = ["关联方案", "评估指标", "修复前值", "修复后值", "达标情况", "评估人", "评估日期", "补测接续号", "备注说明"]
    REQUIRED_FIELDS = ["关联方案", "评估指标", "修复前值"]
    STATUS_ORDER = ["待评估", "评估中", "已达标", "未达标", "需持续监测"]
    ACTION_RULES = {"开始评估": "评估中", "数据分析": "已达标", "达标判定": "未达标", "未达标处理": "需持续监测"}
    NEGATIVE_ACTIONS = []

    def recovery_hint(
        self,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
    ) -> dict[str, Any] | None:
        plan = str((filters or {}).get("关联方案") or keyword or "").strip()
        return diagnose_plan_retest(plan)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        plan = str(values.get("关联方案") or "").strip()
        retest_no = str(values.get("补测接续号") or "").strip()
        if plan and retest_no:
            # 补报同一个样本：已有生效报告时不允许产生第二个生效报告。
            if any(
                row.get("关联方案") == plan
                and str(row.get("补测接续号") or "") == retest_no
                and _is_effective(row)
                for row in store.rows(self.MODULE)
            ):
                return None, [
                    f"补测接续号{retest_no}已有生效报告，补报同一个样本不产生第二个生效报告"
                ]
        elif plan:
            # 未填接续号的新报告自动分配，便于凭号回修复进展续办。
            serial = sum(1 for row in store.rows(self.MODULE) if row.get("关联方案") == plan) + 1
            values = {**values, "补测接续号": f"RETEST-{plan}-{serial:02d}"}
        return super()._create_entry(values)
