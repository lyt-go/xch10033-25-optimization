"""修复进展领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

竣工验收续办规则（凭补测接续号）：
- 已有效确认的施工段不要求重做验收，重复动作原样返回；
- 必须处于阶段验收阶段（施工阶段到位）才能续办竣工验收；
- 按补测接续号核验存在生效合格报告：未安排检测、补测未返回、复测不合格
  三种情况分别给出可读的阻断原因。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.effect_assess import diagnose_section_retest
from app.store import store


class RemedyProgressService(BaseModuleService):
    MODULE = "remedy_progress"
    ENTITY = "实施记录"
    OPERATION_TERM = "开工登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["关联方案", "施工阶段", "完成进度", "修复量", "阶段验收", "负责人", "记录日期", "补测接续号", "备注说明"]
    REQUIRED_FIELDS = ["关联方案", "施工阶段", "完成进度"]
    STATUS_ORDER = ["待开工", "施工中", "阶段验收", "竣工验收", "已停工"]
    ACTION_RULES = {"开工登记": "施工中", "进度报告": "阶段验收", "阶段验收": "竣工验收", "竣工登记": "已停工"}
    NEGATIVE_ACTIONS = []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "阶段验收":
            return super()._run_action(entry_id, action)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "竣工验收":
            # 已有效确认的施工段不要求重做验收。
            return entry, "该施工段已有效确认，不要求重做验收"
        if entry.get("status") != "阶段验收":
            return None, f"施工阶段未到位（当前{entry.get('status')}），先完成进度报告进入阶段验收"
        retest_no = str(entry.get("补测接续号") or "").strip()
        if not retest_no:
            return None, "缺少补测接续号，无法核验有效报告，请先在效果评估登记复测报告"
        diagnosis = diagnose_section_retest(str(entry.get("关联方案") or ""), retest_no)
        if not diagnosis["合格"]:
            return None, f"竣工验收未通过核验：{diagnosis['message']}"
        return super()._run_action(entry_id, action)
