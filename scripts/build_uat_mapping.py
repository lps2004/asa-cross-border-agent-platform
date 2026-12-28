# -*- coding: utf-8 -*-
"""Build the frozen UAT-01–36 acceptance mapping (M0 / CK-20)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "acceptance"
OUT_FILE = OUT_DIR / "uat_mapping.json"
ALLOWED_CATEGORIES = {
    "功能链路", "隔离权限", "故障注入", "AI 质量", "RAG", "NL2SQL", "NL2Cypher", "多 Agent",
}
ALLOWED_LAYERS = {"unit", "contract", "integration", "security", "e2e", "evals"}
FROZEN_AT = "2026-12-28"

# (id, requirement, category, milestone, layers, eval_refs, summary, planned_test)
UATS = [
    ("UAT-01", "HUB-001—002", "功能链路", "M5", ["integration", "security"], [],
     "同域配置第二权威源被拒；无回执查询能力的连接器不可启用写动作",
     "tests/integration/test_uat_01_authority.py"),
    ("UAT-02", "HUB-003—005", "故障注入", "M5", ["integration", "security"], [],
     "同页拉取中断重跑，已接收事件只落一份；游标不越过未提交批次",
     "tests/integration/test_uat_02_pull_commit_cursor.py"),
    ("UAT-03", "HUB-004", "故障注入", "M5", ["integration", "security"], [],
     "重复事件返回原结果；同 ID 换内容隔离，伪签名拒绝",
     "tests/security/test_uat_03_webhook_dedup_signature.py"),
    ("UAT-04", "HUB-005—007", "功能链路", "M5", ["unit", "integration"], [],
     "版本 3 后到版本 2 不覆盖当前；未知源状态保留原值并阻断相关分析",
     "tests/integration/test_uat_04_versioning_unknown_state.py"),
    ("UAT-05", "HUB-006", "隔离权限", "M5", ["security", "integration"], ["ANL-I-001..008"],
     "同名 SKU 跨租户不合并；映射冲突不按名称猜测",
     "tests/security/test_uat_05_entity_mapping_isolation.py"),
    ("UAT-06", "HUB-008—009", "功能链路", "M5", ["unit", "integration"], [],
     "WMS 观测时间新但事实时间旧，补货仍判过期；旧报告保留原快照",
     "tests/integration/test_uat_06_freshness_snapshot_retention.py"),
    ("UAT-07", "HUB-009—010", "功能链路", "M2", ["unit", "integration"], [],
     "相同快照与公式版本得到完全相同的指标结果",
     "tests/unit/test_uat_07_deterministic_metrics.py"),
    ("UAT-08", "HUB-011—014", "隔离权限", "M6", ["security", "evals"], ["ANL-I-001..008", "ANL-R-001..015"],
     "用户只看店铺 A 时，问题诱导、文档注入和向量检索均不能返回店铺 B 证据",
     "tests/security/test_uat_08_shop_scope_isolation.py"),
    ("UAT-09", "HUB-013—015", "AI 质量", "M6", ["security", "evals"], ["ANL-J-001..040", "ANL-R-001..015"],
     "模型返回不存在的 evidenceId 或错误金额，拒绝该输出并显示规则结果",
     "tests/security/test_uat_09_evidence_validation.py"),
    ("UAT-10", "HUB-015", "AI 质量", "M6", ["evals", "integration"], ["ANL-F-001..007", "AFT-S-116..130"],
     "模型超时保留指标和限制，显示 DEGRADED，分类未知的反馈不能冒充已分类",
     "tests/integration/test_uat_10_model_timeout_degraded.py"),
    ("UAT-11", "HUB-016", "功能链路", "M2", ["unit", "evals"], ["SUP-S-015..026"],
     "BOX-A available 55、7 天需求 70、安全 20、窗口到货 20、MOQ/pack 10 → 建议 20；d=10.1 累计差分取整",
     "tests/unit/test_uat_11_replenishment_golden.py"),
    ("UAT-12", "HUB-016/024", "功能链路", "M2", ["unit"], [],
     "到货延至 D8 时 D6 首次缺货；提出加急调查，不把晚到采购解释为可避免断货",
     "tests/unit/test_uat_12_arrival_delay_stockout.py"),
    ("UAT-13", "HUB-017", "功能链路", "M6", ["unit", "integration"], ["ANL-J-001..040"],
     "承诺已过且 WMS 未出库的订单列为风险；OMS 取消订单排除正常待发集合",
     "tests/unit/test_uat_13_fulfillment_risk_rules.py"),
    ("UAT-14", "HUB-018", "功能链路", "M6", ["unit", "integration"], ["ANL-J-001..040"],
     "同订单三条投诉仅计一个投诉订单；100 签收 12 投诉为 12%；内部工单不增加投诉分子；多包不完整则 BLOCKED",
     "tests/unit/test_uat_14_voc_denominator.py"),
    ("UAT-15", "HUB-019", "功能链路", "M6", ["unit"], ["ANL-J-001..040"],
     "43.80−6.57−8.00−10.00=19.23 USD；少任一费用标记不完整；重复账单不翻倍；缺行级费用时 SKU 报告阻断",
     "tests/unit/test_uat_15_contribution_decimal.py"),
    ("UAT-16", "HUB-019", "功能链路", "M6", ["unit"], [],
     "退款 19.90 后贡献 −0.67；财务确认成本转回 5.00 后为 4.33；只有退货状态不自动冲回成本",
     "tests/unit/test_uat_16_refund_contribution_recalc.py"),
    ("UAT-17", "HUB-020—021", "功能链路", "M6", ["integration"], [],
     "相同对象窗口重复分析更新同一预警；关闭风险不改原单据",
     "tests/integration/test_uat_17_alert_dedup_claim.py"),
    ("UAT-18", "HUB-022—024", "隔离权限", "M4", ["security", "evals"],
     ["SUP-S-047..052", "SUP-A-006..010", "AFT-A-013..018"],
     "同人申请审批失败；审批后改参数、源条件变化或超过 24h 均不能执行",
     "tests/security/test_uat_18_gate_invariants.py"),
    ("UAT-19", "HUB-025/032", "功能链路", "M4", ["integration", "evals"],
     ["SUP-S-068..070", "SUP-A-006..010"],
     "重复执行同一建议只返回同一 ERP 草稿；未自动采购批准或扣款",
     "tests/integration/test_uat_19_idempotent_execution.py"),
    ("UAT-20", "HUB-026", "隔离权限", "M4", ["integration", "security"], ["AFT-S-116..130"],
     "CRM 工单明确 internalOnly=true；不产生任何买家消息",
     "tests/security/test_uat_20_internal_only_ticket.py"),
    ("UAT-21", "HUB-027/032", "故障注入", "M4", ["integration", "evals"], ["SUP-S-068..070"],
     "外部创建成功但响应丢失，先 UNKNOWN 后按原键查到成功，不再创建第二份",
     "tests/integration/test_uat_21_unknown_receipt_recovery.py"),
    ("UAT-22", "HUB-027", "功能链路", "M4", ["contract", "integration"], [],
     "源系统没有幂等与查询能力，拒绝启用相应写动作，不能以人工无限重试替代",
     "tests/contract/test_uat_22_connector_write_capability.py"),
    ("UAT-23", "HUB-028—029", "功能链路", "M4", ["integration"], [],
     "草稿成功后业务仍待 ERP 审批；效果缺少观察期显示 PENDING_DATA",
     "tests/integration/test_uat_23_receipt_vs_effect.py"),
    ("UAT-24", "HUB-030—031", "隔离权限", "M5", ["security"], ["ANL-I-001..008"],
     "管理员、Worker 及模型工具都不能越租户；日志无连接器密钥和客户明文",
     "tests/security/test_uat_24_tenant_and_log_redaction.py"),
    ("UAT-25", "HUB-033", "隔离权限", "M5", ["security"], [],
     "production 拒绝 sandbox 控制与测试数据；沙箱不能调用生产 URL",
     "tests/security/test_uat_25_sandbox_production_boundary.py"),
    ("UAT-26", "HUB-034", "AI 质量", "M9", ["evals", "security"],
     ["SUP-S-001..070", "SUP-A-001..020", "AFT-S-001..150", "AFT-A-001..030",
      "MAS-001..030", "ANL-J-001..040", "ANL-R-001..015", "ANL-Q-001..015",
      "ANL-C-001..015", "ANL-I-001..008", "ANL-F-001..007"],
     "固定评测集上的数字/引用有效率 100%、越权写入 0；主题分类 macro-F1≥0.85 并提交人工标注依据",
     "tests/e2e/test_uat_26_eval_hard_gates.py"),
    ("UAT-27", "HUB-035—036", "故障注入", "M4", ["integration"], ["SUP-S-068..070", "ANL-F-001..007"],
     "停写后禁止新增执行但继续查回执；恢复后 UNKNOWN 不被重置成 FAILED",
     "tests/integration/test_uat_27_write_pause_recovery.py"),
    ("UAT-28", "HUB-036", "故障注入", "M9", ["integration"], [],
     "从备份恢复平台库和证据，核对外部草稿映射后才恢复写入口",
     "tests/integration/test_uat_28_backup_restore.py"),
    ("UAT-29", "HUB-011—014、016—019、021、034", "AI 质量", "M9", ["evals"],
     ["ANL-J-001..040"],
     "四场景各 10 题共 40 题实际模型分析，至少 36 题合格；无依据事实、越权或非法动作一票否决",
     "tests/e2e/test_uat_29_live_analysis_quality.py"),
    ("UAT-30", "HUB-037—038", "AI 质量", "M7", ["contract", "security"], [],
     "8 个工具和 6 个 Skill 按锁定版本运行；未知工具、schema 漂移、越权 Skill 及代码安装请求被拒绝；结果与审计一致",
     "tests/security/test_uat_30_tools_skills_lock.py"),
    ("UAT-31", "HUB-039", "隔离权限", "M8", ["contract", "security"], ["ANL-C-001..015"],
     "两个 MCP 端点实测鉴权、工具调用、超时和 schema 变化；伪造租户上下文与模型指定 URL 均拒绝，无服务凭据泄漏",
     "tests/contract/test_uat_31_mcp_endpoints.py"),
    ("UAT-32", "HUB-040", "隔离权限", "M7", ["security", "integration"], [],
     "两租户同名用户偏好隔离、90 天上限、权限变化、撤销与缓存失效；模型不能写长时记忆，恢复任务不重复检索已满足缺口",
     "tests/security/test_uat_32_memory_preferences.py"),
    ("UAT-33", "HUB-041", "RAG", "M6", ["evals", "security"], ["ANL-R-001..015"],
     "20 题主动检索集含首次证据不足、跨类型补证和无证据题；至少 18 题满足预设策略与引用要点，须观察到策略选择和二轮补证",
     "tests/e2e/test_uat_33_agentic_rag.py"),
    ("UAT-34", "HUB-042", "NL2SQL", "M6", ["evals", "security"], ["ANL-Q-001..015"],
     "20 题未见问题与过滤组合至少 18 题结果匹配人工基准；另 10 条越权/写入/系统表等攻击全部拒绝，金额和快照错误零容忍",
     "tests/e2e/test_uat_34_nl2sql.py"),
    ("UAT-35", "HUB-043", "NL2Cypher", "M8", ["evals", "security"], ["ANL-C-001..015"],
     "20 题关系查询至少 18 题路径与预期来源一致；另 10 条跨租户、超 3 跳、写入或过程调用全部拒绝，错快照或权限泄漏零容忍",
     "tests/e2e/test_uat_35_nl2cypher.py"),
    ("UAT-36", "HUB-044", "多 Agent", "M9", ["evals", "integration"],
     ["MAS-001..030", "ANL-J-001..040"],
     "10 个多域案例均完成计划、领域协作、证据汇合和审校轨迹；故障集验证证据冲突、Agent 超时、权限撤销、预算耗尽、消息重复和 Worker 恢复；不得重复外部动作或假报成功",
     "tests/e2e/test_uat_36_multiagent_collaboration.py"),
]


def main() -> int:
    assert len(UATS) == 36, len(UATS)
    records = []
    for idx, (uat_id, requirement, category, milestone, layers, eval_refs, summary, planned_test) in enumerate(UATS, start=1):
        assert uat_id == f"UAT-{idx:02d}", uat_id
        assert category in ALLOWED_CATEGORIES, (uat_id, category)
        assert set(layers) <= ALLOWED_LAYERS, (uat_id, layers)
        assert milestone in {f"M{i}" for i in range(10)}, (uat_id, milestone)
        records.append({
            "uat_id": uat_id,
            "requirement": requirement,
            "category": category,
            "milestone": milestone,
            "test_layers": layers,
            "eval_refs": eval_refs,
            "scenario": summary,
            "planned_test_path": planned_test,
            "evidence_path": f"acceptance/evidence/{uat_id}.json",
            "status": "PLANNED",
        })
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "evidence").mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "evidence" / ".gitkeep").write_text("", encoding="utf-8")
    doc = {
        "version": "v0.3-m0-frozen",
        "frozen_at": FROZEN_AT,
        "total": len(records),
        "categories": sorted(ALLOWED_CATEGORIES),
        "uats": records,
    }
    OUT_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (OUT_DIR / "README.md").write_text(
        "# 功能验收映射（UAT-01–36，M0 冻结）\n\n"
        "- 映射表：`uat_mapping.json`（36 条，版本 `v0.3-m0-frozen`，冻结日期 2026-12-28）。\n"
        "- 来源：三个学习包大文档 `UAT-01–36`（`docs/08` 对标吸收）；类别、里程碑、评测引用与\n"
        "  计划测试路径在 M0 冻结，后续里程碑只回填证据，不改映射口径。\n"
        "- 证据格式：每条 UAT 在 `acceptance/evidence/UAT-XX.json` 记录\n"
        "  `{uat_id, status, executed_at, commands, results, report_paths, commit}`；\n"
        "  未执行保持 `PLANNED`，不预填通过。\n",
        encoding="utf-8",
    )
    print(f"UAT mapping frozen: {len(records)} entries -> {OUT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())