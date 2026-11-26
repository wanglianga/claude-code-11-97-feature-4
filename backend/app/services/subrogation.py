"""追偿领域服务：证据整理 → 权益确认 → 双方法律签署 → 回款核销与累计分配 →
转付指令跟踪 → 权益调整 → 责任释放。

关键纪律：
- 和解提案必须由客户与保险公司双方分别签署，软件不代替当事人放弃债权，签署分期协议不等于债务已履行；
- 回款先核实后分配：未核实不入账，同笔流水重复导入被拦截并留痕；
- 分配按合同累计净可分金额乘权益比例计算（见 recovery_calc），逐笔保留来源，两方不超过自身未收回权益；
- 转付结果未知时占住原指令，须查明后再续付，已收款与已转付分别累计、不得混同；
- 保险公司退还原赔款只下调权益，不改写已转给客户的款项，差额形成待协商调整；
- 责任释放凭证仅在履约条件全部满足后由结案人员出具，提前索取被拒绝并留痕。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..enums import (
    EquityAdjustmentStatus,
    InstallmentStatus,
    ProposalKind,
    ProposalStatus,
    RecoveryStatus,
    ReleaseStatus,
    SubrogationStatus,
    TransferStatus,
)
from ..models import (
    AllocationLine,
    Claim,
    EquityAdjustment,
    RecoveryReceipt,
    ReleaseCertificate,
    SubrogationCase,
    SubrogationEvent,
    SubrogationProposal,
    SubrogationSchedule,
    TransferInstruction,
    User,
)
from .calc import money_snapshot
from .recovery_calc import cumulative_split, yuan_to_cents


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _add_event(db: Session, case: SubrogationCase, event_type: str, detail: str) -> None:
    db.add(SubrogationEvent(case_id=case.id, event_type=event_type, detail=detail))


def _get_case(db: Session, case_id: int, for_update: bool = False) -> SubrogationCase:
    stmt = select(SubrogationCase).where(SubrogationCase.id == case_id)
    if for_update:
        stmt = stmt.with_for_update()
    case = db.scalar(stmt)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "追偿案件不存在")
    return case


def _active_proposal(case: SubrogationCase) -> SubrogationProposal | None:
    return next(
        (p for p in case.proposals if p.status == ProposalStatus.SIGNED),
        None,
    )


def _new_transfer_ref() -> str:
    return "TRF-" + secrets.token_hex(8).upper()


# ---------------------------------------------------------------------------
# 1. 立案与责任证据
# ---------------------------------------------------------------------------

def open_case(db: Session, claim_id: int, third_party_name: str, user: User) -> SubrogationCase:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "报案不存在")
    open_row = next(
        (c for c in claim.subrogations if c.status not in (SubrogationStatus.COMPLETED, SubrogationStatus.RELEASED)),
        None,
    )
    if open_row is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"该报案已有进行中的追偿案件 #{open_row.id}")
    if not third_party_name.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "必须填写责任施工单位（债务人）名称")

    case = SubrogationCase(
        claim_id=claim_id,
        third_party_name=third_party_name.strip(),
        status=SubrogationStatus.PREPARING,
        prepared_by_id=user.id,
    )
    db.add(case)
    db.flush()
    _add_event(db, case, "case_opened", f"专员 {user.username} 建立对 {third_party_name} 的追偿案件")
    db.commit()
    db.refresh(case)
    return case


def prepare_evidence(
    db: Session,
    case_id: int,
    evidence_note: str,
    requested_amount,
    fee_claimed,
    user: User,
    insurer_paid_amount=None,
) -> SubrogationCase:
    case = _get_case(db, case_id)
    if case.status not in (SubrogationStatus.PREPARING, SubrogationStatus.AWAITING_CONFIRM):
        raise HTTPException(status.HTTP_409_CONFLICT, f"追偿案件状态为 {case.status.value}，证据已锁定")
    requested_cents = yuan_to_cents(requested_amount)
    fee_cents = yuan_to_cents(fee_claimed or 0)
    if requested_cents <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "请求金额必须大于 0")
    if fee_cents > requested_cents:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "追偿费用不能超过请求金额")
    if not evidence_note.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "必须整理责任证据说明")

    # 保险方权益：显式登记本案可追偿的已付赔款；未填则取该报案已实际支付赔款总额
    if insurer_paid_amount is None:
        claim = db.get(Claim, case.claim_id)
        insurer_cents = yuan_to_cents(money_snapshot(db, claim).succeeded_total)
    else:
        insurer_cents = yuan_to_cents(insurer_paid_amount)

    case.evidence_note = evidence_note.strip()
    case.requested_amount_cents = requested_cents
    case.fee_claimed_cents = fee_cents
    case.insurer_equity_cents = insurer_cents
    case.prepared_by_id = user.id
    case.prepared_at = _now()
    case.status = SubrogationStatus.AWAITING_CONFIRM
    _add_event(
        db,
        case,
        "evidence_prepared",
        f"专员整理责任证据，请求 {requested_cents} 分，其中有凭证追偿费用 {fee_cents} 分，"
        f"保险方已付赔款权益 {insurer_cents} 分",
    )
    db.commit()
    db.refresh(case)
    return case


# ---------------------------------------------------------------------------
# 2. 客户确认自留损失；保险公司权益取已实际支付赔款
# ---------------------------------------------------------------------------

def confirm_retention(db: Session, case_id: int, customer_retention, user: User) -> SubrogationCase:
    case = _get_case(db, case_id)
    if case.status != SubrogationStatus.AWAITING_CONFIRM:
        raise HTTPException(status.HTTP_409_CONFLICT, "证据尚未整理完成或客户已确认，不能重复确认")
    retention_cents = yuan_to_cents(customer_retention)
    if retention_cents <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "客户确认的未获赔自留损失必须大于 0")
    if case.insurer_equity_cents <= 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "保险公司尚无已支付赔款，不具备共同追偿的权益基础")

    case.customer_retention_cents = retention_cents
    case.confirmed_by_id = user.id
    case.confirmed_at = _now()
    case.status = SubrogationStatus.PROPOSING
    _add_event(
        db,
        case,
        "retention_confirmed",
        f"客户确认自留损失 {retention_cents} 分；保险公司已付赔款权益 {case.insurer_equity_cents} 分",
    )
    db.commit()
    db.refresh(case)
    return case


# ---------------------------------------------------------------------------
# 3. 和解提案与双方签署（法律动作，系统不代签）
# ---------------------------------------------------------------------------

def create_proposal(
    db: Session,
    case_id: int,
    kind: str,
    total_amount,
    terms_note: str,
    schedule_rows: list[dict],
    user: User,
) -> SubrogationProposal:
    case = _get_case(db, case_id)
    if case.status not in (SubrogationStatus.PROPOSING, SubrogationStatus.DEFAULTED):
        raise HTTPException(status.HTTP_409_CONFLICT, "当前阶段不能提出新的和解提案")
    total_cents = yuan_to_cents(total_amount)
    if total_cents <= 0 or total_cents > case.requested_amount_cents:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "和解总额必须大于 0 且不超过请求金额（放弃部分债权只能由当事人在签署时决定）",
        )
    if not schedule_rows:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "必须给出履行计划（一次性为 1 期，分期为多期）")

    kind_enum = ProposalKind(kind)
    if kind_enum == ProposalKind.LUMP_SUM and len(schedule_rows) != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "一次性和解只能有 1 期履行计划")
    if kind_enum == ProposalKind.INSTALLMENT and len(schedule_rows) < 2:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "分期和解至少 2 期")

    due_total = 0
    for row in schedule_rows:
        amt = yuan_to_cents(row["due_amount"])
        if amt <= 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "每期金额必须大于 0")
        due_total += amt
    if due_total != total_cents:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"履行计划各期合计 {due_total} 分与和解总额 {total_cents} 分不一致",
        )

    # 旧的待签署提案自动失效，保留审计
    for old in case.proposals:
        if old.status == ProposalStatus.PENDING_PARTY_SIGNS:
            old.status = ProposalStatus.SUPERSEDED
            old.reject_note = "被新的和解提案替代"

    proposal = SubrogationProposal(
        case_id=case.id,
        kind=kind_enum,
        status=ProposalStatus.PENDING_PARTY_SIGNS,
        total_amount_cents=total_cents,
        terms_note=terms_note or "",
        created_by_id=user.id,
    )
    db.add(proposal)
    db.flush()
    for seq, row in enumerate(schedule_rows, start=1):
        db.add(
            SubrogationSchedule(
                proposal_id=proposal.id,
                seq=seq,
                due_date=row["due_date"],
                due_amount_cents=yuan_to_cents(row["due_amount"]),
                status=InstallmentStatus.PROMISED,
            )
        )
    _add_event(
        db,
        case,
        "proposal_created",
        f"债务人提出{('一次性' if kind_enum == ProposalKind.LUMP_SUM else '分期')}和解提案，"
        f"总额 {total_cents} 分，{len(schedule_rows)} 期",
    )
    db.commit()
    db.refresh(proposal)
    return proposal


def sign_proposal(db: Session, proposal_id: int, user: User) -> SubrogationProposal:
    proposal = db.get(SubrogationProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "和解提案不存在")
    if proposal.status != ProposalStatus.PENDING_PARTY_SIGNS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"提案当前状态为 {proposal.status.value}，不能签署")

    case = _get_case(db, proposal.case_id)
    if user.role.value == "reporter":
        if proposal.customer_signed_at is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "客户已签署，不能重复签署")
        proposal.customer_signed_by_id = user.id
        proposal.customer_signed_at = _now()
        party = "客户"
    elif user.role.value == "adjuster":
        if proposal.insurer_signed_at is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "保险公司方已签署，不能重复签署")
        proposal.insurer_signed_by_id = user.id
        proposal.insurer_signed_at = _now()
        party = "保险公司（专员代表）"
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅客户或保险公司方当事人可以签署和解提案")

    if proposal.insurer_signed_at and proposal.customer_signed_at:
        proposal.status = ProposalStatus.SIGNED
        proposal.decided_at = _now()
        case.status = SubrogationStatus.SIGNED
        case.next_action = "等待债务人按履行计划回款；签署分期协议不等于债务已履行"
        _add_event(db, case, "proposal_signed", f"双方完成签署，合同总额 {proposal.total_amount_cents} 分")
    else:
        _add_event(db, case, "proposal_party_signed", f"{party}完成签署，等待另一方签署")
    db.commit()
    db.refresh(proposal)
    return proposal


def reject_proposal(db: Session, proposal_id: int, note: str, user: User) -> SubrogationProposal:
    proposal = db.get(SubrogationProposal, proposal_id)
    if proposal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "和解提案不存在")
    if proposal.status != ProposalStatus.PENDING_PARTY_SIGNS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"提案当前状态为 {proposal.status.value}")
    if user.role.value not in ("reporter", "adjuster"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅当事人可以拒绝和解提案")
    proposal.status = ProposalStatus.REJECTED
    proposal.reject_note = note or "当事人拒绝接受该和解提案"
    proposal.decided_at = _now()
    case = _get_case(db, proposal.case_id)
    case.status = SubrogationStatus.PROPOSING
    _add_event(db, case, "proposal_rejected", f"{user.display_name} 拒绝提案：{proposal.reject_note}")
    db.commit()
    db.refresh(proposal)
    return proposal


# ---------------------------------------------------------------------------
# 4. 出纳登记回款（幂等）与核实核销（累计分配 + 转付指令）
# ---------------------------------------------------------------------------

def register_receipt(
    db: Session,
    case_id: int,
    external_ref: str,
    amount,
    received_at: datetime,
    note: str | None,
    user: User,
) -> RecoveryReceipt:
    case = _get_case(db, case_id)
    proposal = _active_proposal(case)
    if proposal is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "尚无双方签署的和解合同，不能登记回款")
    amount_cents = yuan_to_cents(amount)
    if amount_cents <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "回款金额必须大于 0")
    if not external_ref.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "必须填写债务人打款流水号")

    dup = db.scalar(
        select(RecoveryReceipt).where(
            RecoveryReceipt.case_id == case.id,
            RecoveryReceipt.external_ref == external_ref.strip(),
        )
    )
    if dup is not None:
        # 重复导入拦截：留痕但不参与分配
        dup_row = RecoveryReceipt(
            case_id=case.id,
            proposal_id=proposal.id,
            external_ref=external_ref.strip(),
            amount_cents=amount_cents,
            received_at=received_at,
            status=RecoveryStatus.DUPLICATE_REJECTED,
            duplicate_of_id=dup.id,
            note=note,
            registered_by_id=user.id,
        )
        db.add(dup_row)
        _add_event(
            db,
            case,
            "receipt_duplicate_rejected",
            f"流水号 {external_ref} 重复导入，拦截并挂接到原回款 #{dup.id}",
        )
        db.commit()
        db.refresh(dup_row)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"message": f"流水号 {external_ref} 已登记为回款 #{dup.id}，重复导入已拦截", "duplicate_of": dup.id},
        )

    receipt = RecoveryReceipt(
        case_id=case.id,
        proposal_id=proposal.id,
        external_ref=external_ref.strip(),
        amount_cents=amount_cents,
        received_at=received_at,
        status=RecoveryStatus.RECORDED,
        note=note,
        registered_by_id=user.id,
    )
    db.add(receipt)
    _add_event(db, case, "receipt_registered", f"出纳登记回款 {amount_cents} 分（流水 {external_ref}），待核实")
    db.commit()
    db.refresh(receipt)
    return receipt


def _credit_schedule(case: SubrogationCase, proposal: SubrogationProposal, amount_cents: int) -> list[int]:
    """把核实回款按到期顺序冲抵履行计划，允许部分到账与跨期溢缴。返回受影响的计划行 id。"""
    touched: list[int] = []
    remaining = amount_cents
    for item in proposal.schedule:
        if remaining <= 0:
            break
        if item.status == InstallmentStatus.PAID:
            continue
        unpaid = item.due_amount_cents - item.received_amount_cents
        if unpaid <= 0:
            continue
        applied = min(remaining, unpaid)
        item.received_amount_cents += applied
        remaining -= applied
        if item.received_amount_cents >= item.due_amount_cents:
            item.status = InstallmentStatus.PAID
        elif item.status != InstallmentStatus.OVERDUE:
            # 已标记逾期的期次保留违约标记（部分回款不洗白违约），仅普通期次显示部分支付
            item.status = InstallmentStatus.PARTIALLY_PAID
        touched.append(item.id)
    return touched


def verify_receipt(db: Session, receipt_id: int, user: User) -> RecoveryReceipt:
    receipt = db.get(RecoveryReceipt, receipt_id)
    if receipt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "回款不存在")
    case = _get_case(db, receipt.case_id, for_update=True)  # 行锁串行化核销
    if receipt.status != RecoveryStatus.RECORDED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"回款状态为 {receipt.status.value}，仅已登记待核实的回款可以核实",
        )
    proposal = db.get(SubrogationProposal, receipt.proposal_id)

    # 回款总额不能超过合同总额；可分额度不能超过两方当前权益之和（费用另计）
    already = sum(
        r.amount_cents
        for r in case.receipts
        if r.status == RecoveryStatus.VERIFIED and r.id != receipt.id
    )
    if already + receipt.amount_cents > proposal.total_amount_cents:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"累计回款 {already + receipt.amount_cents} 分超过和解合同总额 {proposal.total_amount_cents} 分",
        )
    fee_remaining = max(0, case.fee_claimed_cents - case.fee_paid_cents)
    insurer_cap_total = max(0, case.insurer_equity_cents - case.equity_reduced_cents)
    customer_cap_total = case.customer_retention_cents
    allocated_total = case.insurer_allocated_cents + case.customer_allocated_cents
    distributable_room = max(0, insurer_cap_total + customer_cap_total - allocated_total)
    acceptable = fee_remaining + distributable_room
    if receipt.amount_cents > acceptable:
        insurer_room = max(0, insurer_cap_total - case.insurer_allocated_cents)
        customer_room = max(0, customer_cap_total - case.customer_allocated_cents)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"回款 {receipt.amount_cents} 分超过可接受上限 {acceptable} 分"
            f"（剩余费用 {fee_remaining}、保险方剩余权益 {insurer_room}、客户剩余权益 {customer_room}）"
            + ("；存在待协商调整冻结的超额分配，须先协商处理" if insurer_cap_total < case.insurer_allocated_cents else ""),
        )

    # 1) 先偿付有凭证的追偿费用
    fee_pay = min(receipt.amount_cents, fee_remaining)
    net = receipt.amount_cents - fee_pay
    receipt.fee_deducted_cents = fee_pay
    receipt.distributable_cents = net
    case.fee_paid_cents += fee_pay

    # 2) 累计净可分金额按权益比例分配（半分进 1 给保险方，客户取剩余差），再减累计已分。
    #    权益调减可能使保险方当前权益低于其历史已分：历史分配与已转付款不可改写，
    #    保险方目标值以历史已分为冻结下限，后续回款保险方增量为 0、额度让给客户。
    prior_net = allocated_total
    cum_net = prior_net + net
    raw_ins, _raw_cus = cumulative_split(cum_net, insurer_cap_total, customer_cap_total)
    target_ins = min(raw_ins, insurer_cap_total)
    target_ins = max(target_ins, case.insurer_allocated_cents)
    target_cus = cum_net - target_ins
    if target_cus > customer_cap_total:
        raise HTTPException(status.HTTP_409_CONFLICT, "分配超出客户剩余权益，已中止核销")
    if target_ins > insurer_cap_total and target_ins > case.insurer_allocated_cents:
        raise HTTPException(status.HTTP_409_CONFLICT, "分配超出保险方剩余权益，已中止核销")
    incr_ins = target_ins - case.insurer_allocated_cents
    incr_cus = target_cus - case.customer_allocated_cents
    if incr_ins < 0 or incr_cus < 0 or incr_ins + incr_cus != net:
        raise HTTPException(status.HTTP_409_CONFLICT, "分配核算异常，已中止核销")
    case.insurer_allocated_cents = target_ins
    case.customer_allocated_cents = target_cus

    receipt.status = RecoveryStatus.VERIFIED
    receipt.verified_by_id = user.id
    receipt.verified_at = _now()

    # 3) 逐笔保留来源：应分权益行 + 每方一笔外部转付指令（逐笔执行协议）
    if net > 0:
        db.add(
            AllocationLine(
                receipt_id=receipt.id,
                case_id=case.id,
                party="insurer",
                amount_cents=incr_ins,
                cumulative_after_cents=target_ins,
            )
        )
        db.add(
            AllocationLine(
                receipt_id=receipt.id,
                case_id=case.id,
                party="customer",
                amount_cents=incr_cus,
                cumulative_after_cents=target_cus,
            )
        )
        unknown_block = next(
            (t for t in _case_transfers(db, case.id) if t.status == TransferStatus.UNKNOWN), None
        )
        hold_note = (
            "存在结果未知的转付指令，须查明后再续付"
            if unknown_block is not None
            else None
        )
        for party, amt in (("insurer", incr_ins), ("customer", incr_cus)):
            if amt <= 0:
                continue
            db.add(
                TransferInstruction(
                    case_id=case.id,
                    receipt_id=receipt.id,
                    party=party,
                    amount_cents=amt,
                    status=TransferStatus.PENDING,
                    transfer_ref=_new_transfer_ref(),
                    note=hold_note,
                    created_by_id=user.id,
                )
            )

    # 4) 冲抵履行计划（承诺与实际到账分开记账）
    touched = _credit_schedule(case, proposal, receipt.amount_cents)

    # 5) 案件状态推进：违约记录未消除前保持 defaulted，不得因后续部分回款粉饰为正常履行
    if case.status in (SubrogationStatus.SIGNED, SubrogationStatus.DEFAULTED, SubrogationStatus.PERFORMING):
        all_paid = all(s.status == InstallmentStatus.PAID for s in proposal.schedule)
        still_overdue = any(s.status == InstallmentStatus.OVERDUE for s in proposal.schedule)
        if all_paid:
            case.status = SubrogationStatus.PERFORMING
            case.next_action = "各期已足额到账，等待全部转付完成后申请责任释放"
        elif still_overdue:
            outstanding_now = sum(
                s.due_amount_cents - s.received_amount_cents for s in proposal.schedule
            )
            case.status = SubrogationStatus.DEFAULTED
            case.next_action = (
                f"违约状态持续：剩余可催收余额 {outstanding_now} 分，继续催收并按合同追究违约责任"
            )
        else:
            case.status = SubrogationStatus.PERFORMING
            case.next_action = "继续按履行计划催收剩余各期"
    _add_event(
        db,
        case,
        "receipt_verified",
        f"回款 #{receipt.id} 核实：扣费 {fee_pay} 分，可分 {net} 分；"
        f"本笔增量 保险方 {incr_ins} / 客户 {incr_cus}；累计应分 {target_ins} / {target_cus}"
        + (f"；冲抵计划行 {touched}" if touched else ""),
    )
    db.commit()
    db.refresh(receipt)
    return receipt


def _case_transfers(db: Session, case_id: int) -> list[TransferInstruction]:
    return list(
        db.scalars(
            select(TransferInstruction).where(TransferInstruction.case_id == case_id)
        ).all()
    )


# ---------------------------------------------------------------------------
# 5. 分期违约：产生可继续催收的余额与下一动作
# ---------------------------------------------------------------------------

def mark_installment_overdue(db: Session, schedule_id: int, user: User) -> SubrogationSchedule:
    item = db.get(SubrogationSchedule, schedule_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "履行计划行不存在")
    proposal = db.get(SubrogationProposal, item.proposal_id)
    case = _get_case(db, proposal.case_id, for_update=True)
    if item.status == InstallmentStatus.PAID:
        raise HTTPException(status.HTTP_409_CONFLICT, "该期已足额到账，不能标记逾期")
    item.status = InstallmentStatus.OVERDUE
    item.overdue_marked_at = _now()

    outstanding = sum(s.due_amount_cents - s.received_amount_cents for s in proposal.schedule)
    case.status = SubrogationStatus.DEFAULTED
    case.next_action = (
        f"第 {item.seq} 期违约：剩余可催收余额 {outstanding} 分，继续催收并按合同追究违约责任；"
        "已收款项保留，未兑现承诺不得视为履行"
    )
    _add_event(
        db,
        case,
        "installment_overdue",
        f"第 {item.seq} 期到期未足额到账（应收 {item.due_amount_cents}，已收 {item.received_amount_cents}），"
        f"剩余催收余额 {outstanding} 分",
    )
    db.commit()
    db.refresh(item)
    return item


# ---------------------------------------------------------------------------
# 6. 外部转付指令：实际转付 / 结果未知占住原指令 / 查明后续付
# ---------------------------------------------------------------------------

def settle_transfer(db: Session, transfer_id: int, outcome: str, user: User) -> TransferInstruction:
    transfer = db.get(TransferInstruction, transfer_id)
    if transfer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "转付指令不存在")
    case = _get_case(db, transfer.case_id, for_update=True)

    if outcome == "unknown":
        if transfer.status != TransferStatus.PENDING:
            raise HTTPException(status.HTTP_409_CONFLICT, f"转付指令状态为 {transfer.status.value}")
        transfer.status = TransferStatus.UNKNOWN
        transfer.unknown_since = _now()
        transfer.note = "转付结果未知，占住原指令，须查明后再续付"
        _add_event(db, case, "transfer_unknown", f"向{_party_name(transfer.party)}转付 {transfer.amount_cents} 分结果未知")
        db.commit()
        db.refresh(transfer)
        return transfer

    if outcome != "settled":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "outcome 仅支持 settled / unknown")

    if transfer.status == TransferStatus.SETTLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "指令已转付成功，不能重复登记")
    if transfer.status == TransferStatus.CANCELLED:
        raise HTTPException(status.HTTP_409_CONFLICT, "指令已作废")

    # 未知转付占住原指令：存在其他未知指令时，其他指令不得续付
    other_unknown = next(
        (
            t
            for t in _case_transfers(db, case.id)
            if t.status == TransferStatus.UNKNOWN and t.id != transfer.id
        ),
        None,
    )
    if other_unknown is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"转付指令 #{other_unknown.id} 结果未知，须先查明该指令，再续付本指令",
        )

    transfer.status = TransferStatus.SETTLED
    transfer.settled_at = _now()
    transfer.poll_count += 1
    if transfer.note and "查明" in transfer.note:
        transfer.note = f"查明后转付成功（原未知，第 {transfer.poll_count} 次跟踪）"
    else:
        transfer.note = "转付成功，受益人实际到账"
    if transfer.party == "insurer":
        case.insurer_transferred_cents += transfer.amount_cents
    else:
        case.customer_transferred_cents += transfer.amount_cents
    _add_event(
        db,
        case,
        "transfer_settled",
        f"向{_party_name(transfer.party)}实际转付 {transfer.amount_cents} 分（指令 #{transfer.id}）",
    )
    db.commit()
    db.refresh(transfer)
    return transfer


def _party_name(party: str) -> str:
    return "保险公司" if party == "insurer" else "客户"


# ---------------------------------------------------------------------------
# 7. 保险公司退还原赔款：权益下调，差额形成待协商调整（不改写已转款项）
# ---------------------------------------------------------------------------

def register_refund(db: Session, case_id: int, refund_amount, note: str, user: User) -> EquityAdjustment:
    case = _get_case(db, case_id, for_update=True)
    refund_cents = yuan_to_cents(refund_amount)
    current_equity = case.insurer_equity_cents - case.equity_reduced_cents
    if refund_cents <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "退还金额必须大于 0")
    if refund_cents > current_equity:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"退还 {refund_cents} 分超过保险公司当前权益 {current_equity} 分",
        )

    case.equity_reduced_cents += refund_cents
    # 已转给受益人的款项不能改写：保险方权益下调后，其已分配（可能已转付）超过新权益的
    # 部分形成待协商差额；后续回款中保险方剩余额度为 0，净可分款全部让给客户。
    new_ins_equity = case.insurer_equity_cents - case.equity_reduced_cents
    pending_delta = max(0, case.insurer_allocated_cents - new_ins_equity)

    adjustment = EquityAdjustment(
        case_id=case.id,
        refund_amount_cents=refund_cents,
        pending_delta_cents=pending_delta,
        status=(
            EquityAdjustmentStatus.PENDING_NEGOTIATION
            if pending_delta > 0
            else EquityAdjustmentStatus.RESOLVED
        ),
        note=note or "",
        resolution_note=None if pending_delta > 0 else "退款不产生超额分配，无待协商差额，自动了结",
        created_by_id=user.id,
        resolved_by_id=user.id if pending_delta == 0 else None,
        resolved_at=_now() if pending_delta == 0 else None,
    )
    db.add(adjustment)
    db.flush()
    _add_event(
        db,
        case,
        "equity_refund_registered",
        f"保险公司退还客户原赔款 {refund_cents} 分，保险方权益下调至 {new_ins_equity} 分；"
        f"已转客户款项不改写，待协商差额 {pending_delta} 分（调整单 #{adjustment.id}）",
    )
    db.commit()
    db.refresh(adjustment)
    return adjustment


def resolve_adjustment(db: Session, adjustment_id: int, resolution_note: str, user: User) -> EquityAdjustment:
    adj = db.get(EquityAdjustment, adjustment_id)
    if adj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "权益调整单不存在")
    if adj.status != EquityAdjustmentStatus.PENDING_NEGOTIATION:
        raise HTTPException(status.HTTP_409_CONFLICT, "该调整单已处理")
    case = _get_case(db, adj.case_id)
    adj.status = EquityAdjustmentStatus.RESOLVED
    adj.resolution_note = resolution_note or "双方协商一致，差额在后续回款分配中调整"
    adj.resolved_by_id = user.id
    adj.resolved_at = _now()
    _add_event(db, case, "equity_adjustment_resolved", f"调整单 #{adj.id} 协商结案：{adj.resolution_note}")
    db.commit()
    db.refresh(adj)
    return adj


# ---------------------------------------------------------------------------
# 8. 责任释放凭证：履约条件满足才出具，提前索取拒绝并留痕
# ---------------------------------------------------------------------------

def release_blockers(db: Session, case: SubrogationCase) -> list[str]:
    blockers: list[str] = []
    proposal = _active_proposal(case)
    if proposal is None:
        blockers.append("尚无双方签署生效的和解合同")
        return blockers
    unpaid = [s for s in proposal.schedule if s.status != InstallmentStatus.PAID]
    if unpaid:
        blockers.append(
            "履行计划未完成：" + "，".join(f"第{s.seq}期欠 {s.due_amount_cents - s.received_amount_cents} 分" for s in unpaid)
        )
    transfers = _case_transfers(db, case.id)
    unknown = [t for t in transfers if t.status == TransferStatus.UNKNOWN]
    pending = [t for t in transfers if t.status == TransferStatus.PENDING]
    if unknown:
        blockers.append(f"存在 {len(unknown)} 条结果未知的转付指令，须查明后续付")
    if pending:
        blockers.append(f"存在 {len(pending)} 条待执行转付指令，已收款不等于已转付")
    pending_adj = [
        a
        for a in db.scalars(
            select(EquityAdjustment).where(EquityAdjustment.case_id == case.id)
        ).all()
        if a.status == EquityAdjustmentStatus.PENDING_NEGOTIATION
    ]
    if pending_adj:
        blockers.append(f"存在 {len(pending_adj)} 笔待协商权益调整，差额未处理完毕")
    return blockers


def request_release(db: Session, case_id: int, user: User) -> ReleaseCertificate:
    case = _get_case(db, case_id, for_update=True)
    blockers = release_blockers(db, case)
    if blockers:
        cert = ReleaseCertificate(
            case_id=case.id,
            status=ReleaseStatus.REFUSED,
            reason="履约条件未满足，拒绝出具责任释放凭证：" + "；".join(blockers),
            issued_by_id=user.id,
        )
        db.add(cert)
        _add_event(db, case, "release_refused", cert.reason)
        db.commit()
        db.refresh(cert)
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": cert.reason, "certificate_id": cert.id})

    proposal = _active_proposal(case)
    cert = ReleaseCertificate(
        case_id=case.id,
        certificate_no=f"REL-{case.id}-{secrets.token_hex(4).upper()}",
        status=ReleaseStatus.ISSUED,
        reason=(
            f"和解合同（{proposal.kind.value}，总额 {proposal.total_amount_cents} 分）各期均已到账核实，"
            "全部转付完成，权益调整处理完毕，履约条件满足"
        ),
        issued_by_id=user.id,
        issued_at=_now(),
    )
    db.add(cert)
    case.status = SubrogationStatus.RELEASED
    case.next_action = "责任释放凭证已出具，追偿案件结案"
    _add_event(db, case, "release_issued", f"结案人员出具责任释放凭证 {cert.certificate_no}")
    db.commit()
    db.refresh(cert)
    return cert
