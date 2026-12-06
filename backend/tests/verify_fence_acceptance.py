"""围栏拆除竣工验收场景端到端核验。

对照业务验收脚本逐步断言：
1. 效果评估空查询的失败恢复能区分 未安排检测 / 补测未返回 / 复测不合格；
2. 东、北负责人同时领班，同一班组同一时段只有一张实际可办的拆除任务；
3. 补录东区余段超标允许登记，但同一已生效样本的补报不产生第二个生效报告；
4. 施工负责人实际签收一次拆除，第一张任务只能是东区已合格10米或北区独立合格区；
5. 没领到班组的安全范围用原申请续办进入下一轮；
6. 修复进展凭补测接续号续办竣工验收，已有效确认的段不重做；
7. 西区无报告时可以采样但不发拆除任务。

运行前提：后端已在 BASE（默认 http://127.0.0.1:8000）监听，且数据库为全新种子数据。
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

BASE = os.environ.get("WORKBENCH_BASE", "http://127.0.0.1:8000")

PASSED = 0


def api(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    url = f"{BASE}{urllib.parse.quote(path, safe='/?=&')}"
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED
    assert cond, f"FAILED: {name} {detail}"
    PASSED += 1
    print(f"  ok - {name}")


def action(module: str, entry_id: int, act: str) -> dict:
    return api("POST", f"/api/{module}/{entry_id}/actions", {"action": act})


print("== 1. 效果评估空查询的失败恢复 ==")
health = api("GET", "/api/health")
check("服务健康", health["ok"] and health["modules"] == 19, str(health))

res = api("GET", "/api/effect_assess?关联方案=REMEDY-005")
check("REMEDY-005 查询为空", res["total"] == 0)
check("从未采样诊断为未安排检测", res["recovery"]["reason"] == "未安排检测", str(res.get("recovery")))

res = api("GET", "/api/effect_assess?关联方案=REMEDY-002&评估指标=不存在的指标")
check("REMEDY-002 过滤后为空", res["total"] == 0)
check("样品在途诊断为补测未返回", res["recovery"]["reason"] == "补测未返回", str(res.get("recovery")))

res = api("GET", "/api/effect_assess?关联方案=REMEDY-001&评估指标=余段第二份")
check("东区余段第二份复测查询为空", res["total"] == 0)
check("已有未通过结论诊断为复测不合格", res["recovery"]["reason"] == "复测不合格", str(res.get("recovery")))
check("恢复指引给出补测接续号", res["recovery"]["补测接续号"] == "RETEST-REMEDY-001-E2")
check("指引回修复进展续办", res["recovery"]["续办模块"] == "remedy_progress")

print("== 2. 东、北负责人同时领班，全场只有一个施工班 ==")
res = action("demolition_task", 4, "领取班组")
check("西区未采样不得领班", not res["ok"] and "未安排检测" in res["message"], res["message"])
res = action("demolition_task", 2, "领取班组")
check("东区余段复测不合格不得领班", not res["ok"] and "复测不合格" in res["message"], res["message"])

first = action("demolition_task", 1, "领取班组")
check("东区前10米领班成功", first["ok"] and first["entry"]["status"] == "已派班", first["message"])
check("班组落到任务上", first["entry"]["施工班组"] == "拆除一班")
second = action("demolition_task", 3, "领取班组")
check("北区同时领班被挡（同一时段只一张）", not second["ok"] and "只有一张" in second["message"], second["message"])
again = action("demolition_task", 1, "领取班组")
check("施工负责人重复领取幂等", again["ok"] and again["entry"]["status"] == "已派班", again["message"])

dup = api("POST", "/api/demolition_task", {"values": {
    "关联区域": "东区", "施工段": "围栏前10米", "关联方案": "REMEDY-001",
    "补测接续号": "RETEST-REMEDY-001-E1", "申请人": "东区负责人赵磊",
}})
check("同一施工段重复领用不产生第二张申请", dup["ok"] and dup["entry"]["id"] == 1, str(dup))
tasks = api("GET", "/api/demolition_task?关联区域=东区&施工段=围栏前10米")
check("东区前10米仍只有一条任务", tasks["total"] == 1)

print("== 3. 补录东区余段超标，同一样本不产生第二个生效报告 ==")
res = api("POST", "/api/effect_assess", {"values": {
    "关联方案": "REMEDY-001", "评估指标": "东区围栏余段土壤砷第二份复测",
    "修复前值": "35.2 mg/kg", "修复后值": "24.1 mg/kg", "达标情况": "未达标",
    "评估人": "林小红", "评估日期": "2026-12-06", "补测接续号": "RETEST-REMEDY-001-E2",
    "备注说明": "补录：东区余段第二份复测仍超标",
}})
check("东区复测补报允许登记", res["ok"], res["message"])
reports = api("GET", "/api/effect_assess?补测接续号=RETEST-REMEDY-001-E2")
check("余段两份复测均未达标", reports["total"] == 2 and all(r["status"] != "已达标" for r in reports["items"]))

res = api("POST", "/api/effect_assess", {"values": {
    "关联方案": "REMEDY-001", "评估指标": "东区前10米重复补报",
    "修复前值": "35.2 mg/kg", "修复后值": "10.9 mg/kg", "达标情况": "已达标",
    "评估人": "林小红", "补测接续号": "RETEST-REMEDY-001-E1",
}})
check("已生效样本的补报被拒绝", not res["ok"] and "不产生第二个生效报告" in res["message"], res["message"])
reports = api("GET", "/api/effect_assess?补测接续号=RETEST-REMEDY-001-E1")
check("东区前10米仍只有一份生效报告", reports["total"] == 1)

res = api("POST", "/api/effect_assess", {"values": {
    "关联方案": "REMEDY-002", "评估指标": "土壤镍含量补测", "修复前值": "待采样",
}})
check("未填接续号自动分配", res["ok"] and str(res["entry"]["补测接续号"]).startswith("RETEST-REMEDY-002-"), str(res))

print("== 4. 施工负责人实际签收一次拆除 ==")
res = action("demolition_task", 3, "签收拆除")
check("未派班的任务不能签收", not res["ok"], res["message"])
res = action("demolition_task", 1, "签收拆除")
check("施工负责人签收一次拆除", res["ok"] and res["entry"]["status"] == "已拆除", res["message"])
tasks = api("GET", "/api/demolition_task")
done = [t for t in tasks["items"] if t["status"] == "已拆除"]
dispatched = [t for t in tasks["items"] if t["status"] == "已派班"]
check("全场只有一张已拆除", len(done) == 1 and not dispatched)
check(
    "第一张任务是东区已合格10米或北区独立合格区",
    (done[0]["关联区域"], done[0]["施工段"]) in {("东区", "围栏前10米"), ("北区", "围栏整段")},
    str(done[0]),
)

print("== 5. 没领到班组的安全范围用原申请续办 ==")
res = action("demolition_task", 3, "续办申请")
check("北区原申请续办进入下一轮", res["ok"] and res["entry"]["status"] == "待下一轮", res["message"])
res = action("demolition_task", 3, "重新排队")
check("下一轮重新排队", res["ok"] and res["entry"]["status"] == "待领班", res["message"])
res = action("demolition_task", 3, "领取班组")
check("班组空出后北区领班成功", res["ok"] and res["entry"]["status"] == "已派班", res["message"])
check("接单区域与授予区域一致", res["entry"]["关联区域"] == "北区")

print("== 6. 修复进展凭补测接续号续办竣工验收 ==")
res = action("remedy_progress", 6, "阶段验收")
check("东区前10米续办竣工验收", res["ok"] and res["entry"]["status"] == "竣工验收", res["message"])
res = action("remedy_progress", 7, "阶段验收")
check("东区余段复测不合格被挡", not res["ok"] and "复测不合格" in res["message"], res["message"])
res = action("remedy_progress", 9, "阶段验收")
check("已有效确认的段不重做验收", res["ok"] and "不要求重做验收" in res["message"] and res["entry"]["status"] == "竣工验收", res["message"])
res = action("remedy_progress", 8, "阶段验收")
check("北区独立合格区续办竣工验收", res["ok"] and res["entry"]["status"] == "竣工验收", res["message"])
res = action("remedy_progress", 2, "阶段验收")
check("无补测接续号无法核验", not res["ok"] and "补测接续号" in res["message"], res["message"])
res = action("remedy_progress", 1, "阶段验收")
check("施工阶段未到位被挡", not res["ok"] and "施工阶段未到位" in res["message"], res["message"])

print("== 7. 西区无报告时可以采样但不发拆除任务 ==")
res = api("POST", "/api/sample_point", {"values": {
    "关联地块": "PLOT-001", "点位编号": "SAMP-001-W1", "经纬度": "114.318,30.596",
    "采样深度": "0-20cm表层土",
    "采样介质": "土壤", "布点人": "张明远", "布点日期": "2026-12-06", "备注说明": "西区补采样",
}})
check("西区可以安排采样", res["ok"], res["message"])
res = action("demolition_task", 4, "领取班组")
check("西区仍不发拆除任务", not res["ok"] and "未安排检测" in res["message"], res["message"])

print(f"\n全部 {PASSED} 项断言通过。")
