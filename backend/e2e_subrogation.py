"""真实 HTTP 端到端核对：完整走通题设追偿案例的全部关键数字与纪律。"""
import httpx

BASE = "http://127.0.0.1:8000"
checks: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    checks.append((name, bool(cond), detail))


def login(c: httpx.Client, username: str) -> dict:
    r = c.post("/auth/login", json={"username": username, "password": "test1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        H = {u: login(c, u) for u in ["reporter", "adjuster", "officer_zhao", "closer_sun"]}
        H["zhao"] = H["officer_zhao"]
        H["closer"] = H["closer_sun"]

        # --- 先把原理赔 33000 整案付清 ---
        r = c.post("/items/3/material-request", json={"request_note": "补吊顶凭证"}, headers=H["adjuster"])
        mid = r.json()["id"]
        c.post(f"/materials/{mid}/submit", json={"file_name": "p.pdf", "file_note": "凭证"}, headers=H["reporter"])
        c.post("/items/3/recognize", json={"approved_amount": "8000.00"}, headers=H["adjuster"])
        c.post(f"/materials/{mid}/review", json={"accept": True, "review_note": "ok"}, headers=H["adjuster"])
        bid = c.post("/claims/1/batches", json={"kind": "whole_case"}, headers=H["adjuster"]).json()["id"]
        c.post(f"/batches/{bid}/accept", json={"accepted": True}, headers=H["reporter"])
        pay = c.post(f"/batches/{bid}/pay", json={"gateway_outcome": "success"}, headers=H["zhao"]).json()
        check("原理赔整案支付 33000", pay["amount"] == "33000.00" and pay["status"] == "succeeded", pay["amount"])

        # --- 立案 / 证据 / 确认 ---
        cid = c.post(
            "/claims/1/subrogations",
            json={"third_party_name": "城东建筑工程有限公司"},
            headers=H["adjuster"],
        ).json()["id"]
        c.post(
            f"/subrogations/{cid}/evidence",
            json={
                "evidence_note": "施工合同与鉴定报告证明施工单位全责",
                "requested_amount": "30000.00",
                "fee_claimed": "2000.00",
                "insurer_paid_amount": "20000.00",
            },
            headers=H["adjuster"],
        )
        case = c.post(
            f"/subrogations/{cid}/retention-confirm",
            json={"customer_retention": "10000.00"},
            headers=H["reporter"],
        ).json()
        check("权益 20000:10000 建立", case["status"] == "proposing", case["status"])

        # --- 分期提案与双方签署 ---
        schedule = [
            {"due_date": "2026-12-01", "due_amount": "10000.00"},
            {"due_date": "2027-01-01", "due_amount": "10000.00"},
            {"due_date": "2027-02-01", "due_amount": "10000.00"},
        ]
        pid = c.post(
            f"/subrogations/{cid}/proposals",
            json={"kind": "installment", "total_amount": "30000.00", "schedule": schedule},
            headers=H["adjuster"],
        ).json()["proposals"][-1]["id"]
        c.post(f"/proposals/{pid}/sign", headers=H["adjuster"])
        case = c.post(f"/proposals/{pid}/sign", headers=H["reporter"]).json()
        check("双方签署后合同生效", case["proposals"][-1]["status"] == "signed", "")
        check("签署分期不等于履行", case["summary"]["outstanding_balance"] == "30000.00",
              case["summary"]["outstanding_balance"])

        # --- 首期 10000：扣 2000 费用，8000 可分 → 5333.33 / 2666.67 ---
        def receipt(ref, amount, when):
            r = c.post(
                f"/subrogations/{cid}/receipts",
                json={"external_ref": ref, "amount": amount, "received_at": when},
                headers=H["zhao"],
            )
            assert r.status_code == 201, r.text
            rid = r.json()["receipts"][-1]["id"]
            r = c.post(f"/receipts/{rid}/verify", headers=H["zhao"])
            assert r.status_code == 200, r.text
            return r.json()

        case = receipt("E2E-001", "10000.00", "2026-11-26T10:00:00+00:00")
        r1 = case["receipts"][-1]
        a1 = {a["party"]: a for a in r1["allocations"]}
        check("首期扣费 2000", r1["fee_deducted"] == "2000.00", r1["fee_deducted"])
        check("首期净可分 8000", r1["distributable"] == "8000.00", r1["distributable"])
        check("首期保险方 5333.33", a1["insurer"]["amount"] == "5333.33", a1["insurer"]["amount"])
        check("首期客户 2666.67", a1["customer"]["amount"] == "2666.67", a1["customer"]["amount"])
        check("首期生成 2 条转付指令", len(r1["transfers"]) == 2, str(len(r1["transfers"])))
        check("已收未分：待转付 8000", case["summary"]["pending_transfer_total"] == "8000.00",
              case["summary"]["pending_transfer_total"])

        # --- 重复导入拦截 ---
        r = c.post(
            f"/subrogations/{cid}/receipts",
            json={"external_ref": "E2E-001", "amount": "10000.00", "received_at": "2026-11-27T10:00:00+00:00"},
            headers=H["zhao"],
        )
        check("重复回款 409 拦截", r.status_code == 409 and r.json()["detail"]["duplicate_of"], str(r.status_code))

        # --- 第二期违约 ---
        s2 = case["proposals"][-1]["schedule"][1]["id"]
        case = c.post(f"/schedule/{s2}/overdue", headers=H["zhao"]).json()
        check("违约状态 defaulted", case["status"] == "defaulted", case["status"])
        check("违约余额 20000", case["summary"]["outstanding_balance"] == "20000.00",
              case["summary"]["outstanding_balance"])
        check("下一动作含催收", "继续催收" in (case["next_action"] or ""), case["next_action"] or "")

        # --- 未知转付占住原指令 ---
        t_ins = next(t for t in r1["transfers"] if t["party"] == "insurer")
        t_cus = next(t for t in r1["transfers"] if t["party"] == "customer")
        c.post(f"/transfers/{t_ins['id']}/settle", json={"outcome": "unknown"}, headers=H["zhao"])
        r = c.post(f"/transfers/{t_cus['id']}/settle", json={"outcome": "settled"}, headers=H["zhao"])
        check("未知期间禁止续付其他指令", r.status_code == 409, str(r.status_code))
        r = c.post(f"/transfers/{t_ins['id']}/settle", json={"outcome": "settled"}, headers=H["zhao"])
        check("原指令查明后续付成功", r.status_code == 200, str(r.status_code))
        c.post(f"/transfers/{t_cus['id']}/settle", json={"outcome": "settled"}, headers=H["zhao"])
        case = c.get(f"/subrogations/{cid}", headers=H["reporter"]).json()
        check("保险方已转付 5333.33", case["summary"]["insurer_transferred"] == "5333.33",
              case["summary"]["insurer_transferred"])

        # --- 违约后补回第二、三期，累计 28000 可分 → 18666.67 / 9333.33 ---
        receipt("E2E-002", "10000.00", "2027-01-10T10:00:00+00:00")
        case = receipt("E2E-003", "10000.00", "2027-02-10T10:00:00+00:00")
        check("三期全到累计回款 30000", case["summary"]["received_verified_total"] == "30000.00",
              case["summary"]["received_verified_total"])
        check("累计保险方 18666.67", case["summary"]["insurer_allocated"] == "18666.67",
              case["summary"]["insurer_allocated"])
        check("累计客户 9333.33", case["summary"]["customer_allocated"] == "9333.33",
              case["summary"]["customer_allocated"])
        check("费用累计偿 2000", case["summary"]["fee_paid"] == "2000.00", case["summary"]["fee_paid"])
        check("无未兑现承诺", case["summary"]["outstanding_balance"] == "0.00",
              case["summary"]["outstanding_balance"])
        check("逐笔共 6 条转付指令", sum(len(r["transfers"]) for r in case["receipts"]) == 6, "")
        check("两方未超权益",
              case["summary"]["insurer_equity_remaining"] == "1333.33"
              and case["summary"]["customer_equity_remaining"] == "666.67",
              case["summary"]["insurer_equity_remaining"])

        # --- 提前释放被拒（还有待转付指令） ---
        r = c.post(f"/subrogations/{cid}/release", headers=H["closer"])
        check("未转付完释放被拒", r.status_code == 409, str(r.status_code))

        # 全部转付完成
        for rcpt in case["receipts"]:
            for t in rcpt["transfers"]:
                if t["status"] == "pending":
                    rr = c.post(f"/transfers/{t['id']}/settle", json={"outcome": "settled"}, headers=H["zhao"])
                    assert rr.status_code == 200, rr.text
        case = c.get(f"/subrogations/{cid}", headers=H["reporter"]).json()
        check("待转付清零", case["summary"]["pending_transfer_total"] == "0.00",
              case["summary"]["pending_transfer_total"])

        # --- 退还原赔款（履约后登记，差额为 0 自动了结，不阻塞已出释放）---
        r = c.post(
            f"/subrogations/{cid}/refunds",
            json={"refund_amount": "1000.00", "note": "退还部分原赔款"},
            headers=H["zhao"],
        )
        check("退款权益下调", r.json()["summary"]["insurer_equity_current"] == "19000.00",
              r.json()["summary"]["insurer_equity_current"])

        # --- 释放凭证出具 ---
        r = c.post(f"/subrogations/{cid}/release", headers=H["closer"])
        check("履约满足后释放出具", r.status_code == 200 and r.json()["status"] == "released", str(r.status_code))
        cert = r.json()["certificates"][-1]
        check("凭证编号生成", cert["status"] == "issued" and cert["certificate_no"].startswith("REL-"),
              cert.get("certificate_no", ""))

    failed = [x for x in checks if not x[1]]
    for name, ok, detail in checks:
        print(("PASS" if ok else "FAIL"), "-", name, "" if ok else f"（实际：{detail}）")
    print(f"\n共 {len(checks)} 项断言，失败 {len(failed)} 项")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
