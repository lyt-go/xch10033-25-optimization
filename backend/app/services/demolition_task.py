"""拆除任务领域服务：围栏拆除的班组领用、签收与续办。

业务规则：
- 全场只有一个施工班（拆除一班），同一时段只有一张实际可办的拆除任务；
- 领取班组前按补测接续号核验复测结论：未采样、补测未返回、复测不合格
  的区域不得拆除；从未采样的区不得当成复测合格；
- 同一施工段重复提交领用不产生第二张申请（施工负责人只发出一次领取请求）；
- 没领到班组的申请可续办进入下一轮，用原申请重新排队。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.effect_assess import diagnose_section_retest
from app.store import store

CREW_NAME = "拆除一班"


class DemolitionTaskService(BaseModuleService):
    MODULE = "demolition_task"
    ENTITY = "拆除任务"
    OPERATION_TERM = "领取班组"
    ACTION_HOLD = None
    LIST_FIELDS = ["关联区域", "施工段", "关联方案", "补测接续号", "施工班组", "申请人", "申请日期", "备注说明"]
    REQUIRED_FIELDS = ["关联区域", "施工段", "关联方案"]
    STATUS_ORDER = ["待领班", "已派班", "待下一轮", "已拆除"]
    ACTION_RULES = {"领取班组": "已派班", "签收拆除": "已拆除", "续办申请": "待下一轮", "重新排队": "待领班"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        zone = str(values.get("关联区域") or "").strip()
        section = str(values.get("施工段") or "").strip()
        if zone and section:
            # 同一施工段已有在办申请时，重复领取请求直接返回原申请。
            existing = next(
                (
                    row for row in store.rows(self.MODULE)
                    if row.get("关联区域") == zone
                    and row.get("施工段") == section
                    and row.get("status") in ("待领班", "已派班", "待下一轮")
                ),
                None,
            )
            if existing is not None:
                return existing, []
        return super()._create_entry(values)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "领取班组":
            return self._claim_crew(entry)
        if action == "签收拆除":
            if entry.get("status") != "已派班":
                return None, "未领取班组的任务不能签收拆除"
            return super()._run_action(entry_id, action)
        if action == "续办申请":
            if entry.get("status") != "待领班":
                return None, "只有未领到班组的申请才能续办进入下一轮"
            return super()._run_action(entry_id, action)
        if action == "重新排队":
            if entry.get("status") != "待下一轮":
                return None, "只有待下一轮的申请才能重新排队"
            return super()._run_action(entry_id, action)
        return super()._run_action(entry_id, action)

    def _claim_crew(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        if entry.get("status") == "已派班":
            # 施工负责人只发出一次班组领取请求，重复请求幂等返回。
            return entry, "班组已领取，同一施工段不重复发出领取请求"
        if entry.get("status") != "待领班":
            return None, f"当前状态{entry.get('status')}不能领取班组"
        diagnosis = diagnose_section_retest(
            str(entry.get("关联方案") or ""),
            str(entry.get("补测接续号") or "").strip(),
        )
        if not diagnosis["合格"]:
            return None, f"不得拆除：{diagnosis['message']}"
        if any(
            row["id"] != entry["id"] and row.get("status") == "已派班"
            for row in store.rows(self.MODULE)
        ):
            return None, (
                f"{CREW_NAME}已派出：同一班组同一时段只有一张实际可办的拆除任务，"
                "可续办申请进入下一轮"
            )
        entry["施工班组"] = CREW_NAME
        claimed, _ = super()._run_action(int(entry["id"]), "领取班组")
        return claimed, f"{self.ENTITY}已领取班组（{CREW_NAME}），可到{entry.get('关联区域')}实地拆除"
