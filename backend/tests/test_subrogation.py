"""追偿端到端场景：题设 30000 请求 / 28000 一次性或 3×10000 分期 / 2000 费用 / 权益 20000:10000。

覆盖：
- 一次性与分期两条和解路径的首期/累计分款（分存储、累计舍入、尾差处理）；
- 双方分别签署（软件不代签）、签署分期不等于履行；
- 回款登记幂等（重复导入拦截）、未核实不入分配；
- 第二期违约产生可继续催收余额与下一动作；
- 未知转付占住原指令、查明前禁止续付；
- 保险公司退还原赔款：权益下调、已收款不改写、差额待协商；
- 回款不得超过两方剩余权益；提前索取释放凭证被拒，条件满足后出具。
"""
from fastapi.testclient import TestClient


def _case(client, auth, case_id):
    return client.get(f"/subrogations/{case_id}", headers=auth["reporter"]).json()


def pay_full_claim_33000(client, auth) -> None:
    """先把原理赔 33000 全部赔付成功，形成保险公司 20000… 权益基础（实付 33000）。"""
    r = client.post(
        "/items/3/material-request",
        json={"request_note": "补充吊顶凭证"},
        headers=auth["adjuster"],
    )
    mid = r.json()["id"]
    client.post(
        f"/materials/{mid}/submit",
        json={"file_name": "p.pdf", "file_note": "装修合同与流水"},
        headers=auth["reporter"],
    )
    client.post("/items/3/recognize", json={"approved_amount": "8000.00"}, headers=auth["surveyor"])
    client.post(
        f"/materials/{mid}/review", json={"accept": True, "review_note": "ok"}, headers=auth["adjuster"]
    )
    r = client.post(
        "/claims/1/batches", json={"kind": "whole_case"}, headers=auth["adjuster"]
    )
    bid = r.json()["id"]
    client.post(f"/batches/{bid}/accept", json={"accepted": True}, headers=auth["reporter"])
    r = client.post(f"/batches/{bid}/pay", json={"gateway_outcome": "success"}, headers=auth["zhao"])
    assert r.status_code == 200
    assert r.json()["status"] == "succeeded"


def open_case(client, auth):
    r = client.post(
        "/claims/1/subrogations",
        json={"third_party_name": "城东建筑工程有限公司"},
        headers=auth["adjuster"],
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def prepare_and_confirm(client, auth, case_id, requested="30000.00", fee="2000.00", retention="10000.00",
                        insurer_paid="20000.00"):
    r = client.post(
        f"/subrogations/{case_id}/evidence",
        json={
            "evidence_note": "施工合同、现场照片、鉴定报告证明施工单位对墙体倒塌负全责",
            "requested_amount": requested,
            "fee_claimed": fee,
            "insurer_paid_amount": insurer_paid,
        },
        headers=auth["adjuster"],
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/subrogations/{case_id}/retention-confirm",
        json={"customer_retention": retention},
        headers=auth["reporter"],
    )
    assert r.status_code == 200, r.text


def make_proposal(client, auth, case_id, kind, total, schedule_amounts, start="2026-12-01"):
    from datetime import date, timedelta

    base = date.fromisoformat(start)
    schedule = [
        {"due_date": (base + timedelta(days=30 * i)).isoformat(), "due_amount": amt}
        for i, amt in enumerate(schedule_amounts)
    ]
    r = client.post(
        f"/subrogations/{case_id}/proposals",
        json={"kind": kind, "total_amount": total, "terms_note": "债务人和解提案", "schedule": schedule},
        headers=auth["adjuster"],
    )
    assert r.status_code == 201, r.text
    return r.json()["proposals"][-1]["id"]


def sign_both(client, auth, proposal_id):
    r = client.post(f"/proposals/{proposal_id}/sign", headers=auth["adjuster"])  # 保险公司方
    assert r.status_code == 200, r.text
    r = client.post(f"/proposals/{proposal_id}/sign", headers=auth["reporter"])  # 客户
    assert r.status_code == 200, r.text
    return r.json()


def register_and_verify(client, auth, case_id, ref, amount, when="2026-11-26T10:00:00+00:00", note=None):
    r = client.post(
        f"/subrogations/{case_id}/receipts",
        json={"external_ref": ref, "amount": amount, "received_at": when, "note": note},
        headers=auth["zhao"],
    )
    assert r.status_code == 201, r.text
    receipt_id = r.json()["receipts"][-1]["id"]
    r = client.post(f"/receipts/{receipt_id}/verify", headers=auth["zhao"])
    assert r.status_code == 200, r.text
    return r.json(), receipt_id


def settle_all_transfers(client, auth, case_data):
    for rcpt in case_data["receipts"]:
        for trf in rcpt["transfers"]:
            if trf["status"] == "pending":
                r = client.post(
                    f"/transfers/{trf['id']}/settle", json={"outcome": "settled"}, headers=auth["zhao"]
                )
                assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------

def test_lump_sum_28000_fee_first_then_2_to_1_and_release(client, auth):
    """题设一次性路径：到账 28000，扣费用 2000，可分 26000 → 17333.33 / 8666.67，最终释放。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    case = sign_both(client, auth, pid)
    assert case["status"] == "signed"

    # 提前索取释放凭证：拒绝并留痕
    r = client.post(f"/subrogations/{cid}/release", headers=auth["closer"])
    assert r.status_code == 409
    refused = _case(client, auth, cid)["certificates"][-1]
    assert refused["status"] == "refused"

    case, rid = register_and_verify(client, auth, cid, "LUMP-001", "28000.00")
    rcpt = next(r for r in case["receipts"] if r["id"] == rid)
    assert rcpt["fee_deducted"] == "2000.00"
    assert rcpt["distributable"] == "26000.00"
    alloc = {a["party"]: a for a in rcpt["allocations"]}
    assert alloc["insurer"]["amount"] == "17333.33"
    assert alloc["customer"]["amount"] == "8666.67"
    # 金额按分整数存储
    assert alloc["insurer"]["amount_cents"] == 1_733_333
    assert rcpt["distributable_cents"] == 2_600_000
    # 逐笔协议：每笔核实回款生成两方各一条转付指令（共 2 条）
    assert len(rcpt["transfers"]) == 2
    assert case["summary"]["fee_paid"] == "2000.00"
    assert case["summary"]["insurer_equity_remaining"] == "2666.67"
    assert case["summary"]["customer_equity_remaining"] == "1333.33"
    # 已收款 ≠ 已转付
    assert case["summary"]["received_verified_total"] == "28000.00"
    assert case["summary"]["insurer_transferred"] == "0.00"
    assert case["summary"]["pending_transfer_total"] == "26000.00"

    settle_all_transfers(client, auth, case)
    case = _case(client, auth, cid)
    assert case["summary"]["insurer_transferred"] == "17333.33"
    assert case["summary"]["customer_transferred"] == "8666.67"
    assert case["summary"]["pending_transfer_total"] == "0.00"

    r = client.post(f"/subrogations/{cid}/release", headers=auth["closer"])
    assert r.status_code == 200, r.text
    cert = r.json()["certificates"][-1]
    assert cert["status"] == "issued" and cert["certificate_no"].startswith("REL-")
    assert r.json()["status"] == "released"


def test_installment_three_periods_first_8000_then_cumulative_28000(client, auth):
    """题设分期路径：三期各 10000；首期净 8000 → 5333.33/2666.67；三期全到累计 18666.67/9333.33。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "installment", "30000.00", ["10000.00"] * 3)
    sign_both(client, auth, pid)

    case, rid1 = register_and_verify(client, auth, cid, "INST-001", "10000.00")
    r1 = next(r for r in case["receipts"] if r["id"] == rid1)
    assert r1["fee_deducted"] == "2000.00"
    assert r1["distributable"] == "8000.00"
    a1 = {a["party"]: a for a in r1["allocations"]}
    assert a1["insurer"]["amount"] == "5333.33"
    assert a1["customer"]["amount"] == "2666.67"
    sched = case["proposals"][-1]["schedule"]
    assert sched[0]["status"] == "paid"
    assert sched[1]["status"] == "promised"  # 未兑现承诺与已收款清楚区分

    case, _ = register_and_verify(client, auth, cid, "INST-002", "10000.00", when="2026-12-28T10:00:00+00:00")
    case, _ = register_and_verify(client, auth, cid, "INST-003", "10000.00", when="2027-01-28T10:00:00+00:00")
    assert case["summary"]["received_verified_total"] == "30000.00"
    assert case["summary"]["insurer_allocated"] == "18666.67"
    assert case["summary"]["customer_allocated"] == "9333.33"
    assert case["summary"]["outstanding_balance"] == "0.00"
    assert all(s["status"] == "paid" for s in case["proposals"][-1]["schedule"])
    # 三笔回款 × 两方 = 6 条外部转付指令
    assert sum(len(r["transfers"]) for r in case["receipts"]) == 6
    # 两方均未超过自身权益（20000 / 10000）
    assert case["summary"]["insurer_equity_remaining"] == "1333.33"
    assert case["summary"]["customer_equity_remaining"] == "666.67"


def test_cumulative_rounding_two_1000_receipts_matches_task_example(client, auth):
    """题设累计舍入例：费用已清后两笔 1000 元 → 666.67/333.33，第二笔增量 666.66/333.34。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid, fee="0.00")
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    sign_both(client, auth, pid)

    case, rid1 = register_and_verify(client, auth, cid, "R-1000-A", "1000.00")
    a1 = {a["party"]: a for a in next(r for r in case["receipts"] if r["id"] == rid1)["allocations"]}
    assert a1["insurer"]["amount"] == "666.67"
    assert a1["customer"]["amount"] == "333.33"

    case, rid2 = register_and_verify(client, auth, cid, "R-1000-B", "1000.00", when="2026-11-26T11:00:00+00:00")
    r2 = next(r for r in case["receipts"] if r["id"] == rid2)
    a2 = {a["party"]: a for a in r2["allocations"]}
    assert a2["insurer"]["amount"] == "666.66"
    assert a2["customer"]["amount"] == "333.34"
    cum = {a["party"]: a for a in r2["allocations"]}
    assert cum["insurer"]["cumulative_after"] == "1333.33"
    assert cum["customer"]["cumulative_after"] == "666.67"
    # 逐笔协议共 4 条外部转付，每笔来源保留
    assert sum(len(r["transfers"]) for r in case["receipts"]) == 4
    assert case["distribution_mode"] == "per_receipt"


def test_second_installment_default_creates_collectable_balance(client, auth):
    """第二期违约：状态 defaulted、余额与下一动作；后续部分回款不消除违约标记。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "installment", "30000.00", ["10000.00"] * 3)
    sign_both(client, auth, pid)
    case, _ = register_and_verify(client, auth, cid, "D-001", "10000.00")

    schedule_id = case["proposals"][-1]["schedule"][1]["id"]
    r = client.post(f"/schedule/{schedule_id}/overdue", headers=auth["zhao"])
    assert r.status_code == 200, r.text
    case = r.json()
    assert case["status"] == "defaulted"
    assert case["summary"]["outstanding_balance"] == "20000.00"
    assert "继续催收" in case["next_action"]
    # 已收款保留、未兑现承诺不视为履行
    assert case["summary"]["received_against_promise"] == "10000.00"
    assert case["proposals"][-1]["schedule"][1]["status"] == "overdue"

    # 违约后部分回款 5000：违约状态持续，余额降到 15000，逾期标记保留
    case, _ = register_and_verify(client, auth, cid, "D-002", "5000.00", when="2027-01-10T10:00:00+00:00")
    assert case["status"] == "defaulted"
    assert case["summary"]["outstanding_balance"] == "15000.00"
    s2 = case["proposals"][-1]["schedule"][1]
    assert s2["status"] == "overdue" and s2["received_amount"] == "5000.00"


def test_duplicate_receipt_import_is_rejected_and_audited(client, auth):
    """同笔回款重复导入：409 拦截、留痕、不产生分配。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    sign_both(client, auth, pid)
    register_and_verify(client, auth, cid, "DUP-1", "28000.00")

    r = client.post(
        f"/subrogations/{cid}/receipts",
        json={"external_ref": "DUP-1", "amount": "28000.00", "received_at": "2026-11-27T10:00:00+00:00"},
        headers=auth["zhao"],
    )
    assert r.status_code == 409
    assert r.json()["detail"]["duplicate_of"]
    case = _case(client, auth, cid)
    assert case["summary"]["duplicate_count"] == 1
    dup = next(r for r in case["receipts"] if r["status"] == "duplicate_rejected")
    assert dup["duplicate_of_id"] is not None
    assert dup["allocations"] == [] and dup["transfers"] == []
    # 原回款分配不受影响
    assert case["summary"]["received_verified_total"] == "28000.00"


def test_unverified_receipt_is_not_distributed(client, auth):
    """未核实回款不入结转：无分配、无转付，单独显示待核实。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    sign_both(client, auth, pid)
    r = client.post(
        f"/subrogations/{cid}/receipts",
        json={"external_ref": "WAIT-1", "amount": "28000.00", "received_at": "2026-11-26T10:00:00+00:00"},
        headers=auth["zhao"],
    )
    assert r.status_code == 201
    case = r.json()
    assert case["summary"]["recorded_pending_verify_count"] == 1
    assert case["summary"]["received_verified_total"] == "0.00"
    assert case["receipts"][-1]["status"] == "recorded"
    assert case["receipts"][-1]["allocations"] == []


def test_unknown_transfer_holds_original_instruction(client, auth):
    """未知转付占住原指令：查明前其他指令不得续付，查明后同一指令续付成功。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    sign_both(client, auth, pid)
    case, _ = register_and_verify(client, auth, cid, "UNK-1", "28000.00")
    transfers = case["receipts"][-1]["transfers"]
    insurer_t = next(t for t in transfers if t["party"] == "insurer")
    customer_t = next(t for t in transfers if t["party"] == "customer")

    r = client.post(
        f"/transfers/{insurer_t['id']}/settle", json={"outcome": "unknown"}, headers=auth["zhao"]
    )
    assert r.status_code == 200
    assert r.json()["receipts"][-1]["transfers"][0]["status"] in ("unknown",)
    # 另一指令续付被阻止
    r = client.post(
        f"/transfers/{customer_t['id']}/settle", json={"outcome": "settled"}, headers=auth["zhao"]
    )
    assert r.status_code == 409
    assert "查明" in r.json()["detail"]
    # 占住的是原指令：查明后在同一指令上续付，不生成新指令
    r = client.post(
        f"/transfers/{insurer_t['id']}/settle", json={"outcome": "settled"}, headers=auth["zhao"]
    )
    assert r.status_code == 200
    settled = next(
        t for rcpt in r.json()["receipts"] for t in rcpt["transfers"] if t["id"] == insurer_t["id"]
    )
    assert settled["status"] == "settled" and settled["poll_count"] == 1
    # 未知解除后客户指令可续付
    r = client.post(
        f"/transfers/{customer_t['id']}/settle", json={"outcome": "settled"}, headers=auth["zhao"]
    )
    assert r.status_code == 200


def test_refund_reduces_insurer_equity_and_opens_negotiation_delta(client, auth):
    """退还原赔款：权益下调，已转/已分款项不改写，超额差额形成待协商调整并阻塞释放。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "installment", "30000.00", ["10000.00"] * 3)
    sign_both(client, auth, pid)
    case, _ = register_and_verify(client, auth, cid, "REF-1", "10000.00")
    assert case["summary"]["insurer_allocated"] == "5333.33"

    r = client.post(
        f"/subrogations/{cid}/refunds",
        json={"refund_amount": "15000.00", "note": "保险公司向客户退还部分原赔款"},
        headers=auth["zhao"],
    )
    assert r.status_code == 200, r.text
    case = r.json()
    assert case["summary"]["insurer_equity_current"] == "5000.00"
    adj = case["adjustments"][-1]
    assert adj["status"] == "pending_negotiation"
    assert adj["pending_delta"] == "333.33"  # 5333.33 已分 > 新权益 5000，差额不改写
    # 历史分配保持不变
    assert case["summary"]["insurer_allocated"] == "5333.33"

    # 新回款超过两方当前剩余权益，被拦截
    r = client.post(
        f"/subrogations/{cid}/receipts",
        json={"external_ref": "REF-2", "amount": "10000.00", "received_at": "2026-12-28T10:00:00+00:00"},
        headers=auth["zhao"],
    )
    rid = r.json()["receipts"][-1]["id"]
    r = client.post(f"/receipts/{rid}/verify", headers=auth["zhao"])
    assert r.status_code == 409

    # 待协商调整未处理时释放被阻塞；处理后释放阻塞原因切换为剩余履行事项
    r = client.post(f"/subrogations/{cid}/release", headers=auth["closer"])
    assert r.status_code == 409
    assert "待协商" in r.json()["detail"]["message"]
    r = client.post(
        f"/adjustments/{adj['id']}/resolve",
        json={"resolution_note": "双方协商在后续回款中调整差额"},
        headers=auth["adjuster"],
    )
    assert r.status_code == 200
    assert r.json()["adjustments"][-1]["status"] == "resolved"


def test_receipt_cannot_exceed_remaining_equity(client, auth):
    """回款不得超过两方剩余权益（加剩余费用）：构造权益总额小于合同额的情形使权益约束先生效。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    # 保险方权益 10000、客户自留 5000、无费用 → 可接受回款上限 15000
    prepare_and_confirm(
        client, auth, cid, requested="30000.00", fee="0.00", retention="5000.00", insurer_paid="10000.00"
    )
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    sign_both(client, auth, pid)
    r = client.post(
        f"/subrogations/{cid}/receipts",
        json={"external_ref": "BIG-1", "amount": "16000.00", "received_at": "2026-11-26T10:00:00+00:00"},
        headers=auth["zhao"],
    )
    rid = r.json()["receipts"][-1]["id"]
    r = client.post(f"/receipts/{rid}/verify", headers=auth["zhao"])
    assert r.status_code == 409
    assert "超过可接受上限" in r.json()["detail"]


def test_double_signing_required_and_software_does_not_sign_for_party(client, auth):
    """双方分别签署：单方签署合同不生效；同方重复签署 409；越权角色 403；分期签署后仍非履行。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid = make_proposal(client, auth, cid, "installment", "30000.00", ["10000.00"] * 3)

    # 出纳/结案人员不是提案当事人
    r = client.post(f"/proposals/{pid}/sign", headers=auth["zhao"])
    assert r.status_code == 403
    # 保险公司方签署后，重复签署被拒，合同仍待签署
    r = client.post(f"/proposals/{pid}/sign", headers=auth["adjuster"])
    assert r.status_code == 200
    r = client.post(f"/proposals/{pid}/sign", headers=auth["adjuster"])
    assert r.status_code == 409
    case = _case(client, auth, cid)
    assert case["proposals"][-1]["status"] == "pending_party_signs"
    # 客户签署后合同才生效；签署分期协议不等于债务已履行
    r = client.post(f"/proposals/{pid}/sign", headers=auth["reporter"])
    assert r.status_code == 200
    case = r.json()
    assert case["proposals"][-1]["status"] == "signed"
    assert case["status"] == "signed"
    assert case["summary"]["outstanding_balance"] == "30000.00"
    assert all(s["status"] == "promised" for s in case["proposals"][-1]["schedule"])


def test_receipt_requires_signed_contract_and_role(client, auth):
    """无签署合同不能登记回款；报案人不能做出纳登记。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    body = {"external_ref": "X-1", "amount": "100.00", "received_at": "2026-11-26T10:00:00+00:00"}
    r = client.post(f"/subrogations/{cid}/receipts", json=body, headers=auth["zhao"])
    assert r.status_code == 409
    pid = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    client.post(f"/proposals/{pid}/sign", headers=auth["adjuster"])
    # 仅一方签署，仍不能登记
    r = client.post(f"/subrogations/{cid}/receipts", json=body, headers=auth["zhao"])
    assert r.status_code == 409
    # 角色越权
    r = client.post(f"/subrogations/{cid}/receipts", json=body, headers=auth["reporter"])
    assert r.status_code == 403


def test_reject_proposal_allows_new_one_and_audit_trail(client, auth):
    """当事人拒绝提案后可重新提案，旧提案留痕为 rejected。"""
    pay_full_claim_33000(client, auth)
    cid = open_case(client, auth)
    prepare_and_confirm(client, auth, cid)
    pid1 = make_proposal(client, auth, cid, "lump_sum", "28000.00", ["28000.00"])
    r = client.post(
        f"/proposals/{pid1}/reject", json={"note": "客户认为一次性金额过低"}, headers=auth["reporter"]
    )
    assert r.status_code == 200
    pid2 = make_proposal(
        client, auth, cid, "installment", "30000.00", ["10000.00"] * 3
    )
    case = _case(client, auth, cid)
    statuses = {p["id"]: p["status"] for p in case["proposals"]}
    assert statuses[pid1] == "rejected"
    assert statuses[pid2] == "pending_party_signs"
    events = [e["event_type"] for e in case["events"]]
    assert "proposal_rejected" in events and "case_opened" in events


def test_equity_basis_comes_from_actual_paid_indemnity(client, auth):
    """保险公司权益取已实际支付赔款；未赔款时不能立案确认。"""
    # 不先支付任何赔款：证据阶段默认权益为 0，客户确认被拒
    cid = open_case(client, auth)
    r = client.post(
        f"/subrogations/{cid}/evidence",
        json={"evidence_note": "责任证据", "requested_amount": "30000.00", "fee_claimed": "2000.00"},
        headers=auth["adjuster"],
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/subrogations/{cid}/retention-confirm",
        json={"customer_retention": "10000.00"},
        headers=auth["reporter"],
    )
    assert r.status_code == 409
    assert "权益基础" in r.json()["detail"]
