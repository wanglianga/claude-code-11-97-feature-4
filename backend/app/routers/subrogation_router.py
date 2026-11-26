"""追偿办理路由。

角色分工：
- 理算员（adjuster）= 追偿专员：整理责任证据与请求金额、代保险公司方签署提案、登记债务人提案；
- 报案人（reporter）= 客户：确认自留损失、作为当事人一方签署/拒绝提案；
- 付款复核员（pay_officer）= 出纳：登记/核实回款、登记违约、转付指令跟踪、登记原赔款退还；
- 结案人员（closer）：履约条件满足后出具责任释放凭证。

软件不代替当事人放弃债权：提案必须客户与保险公司双方分别签署后才生效。
"""
from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..enums import Role
from ..models import SubrogationCase, SubrogationProposal, User
from ..schemas import (
    AdjustmentResolveIn,
    EvidenceIn,
    ProposalIn,
    ReceiptIn,
    RefundIn,
    RejectIn,
    RetentionIn,
    SubrogationOpenIn,
    TransferOutcomeIn,
)
from ..subrogation_serializers import subrogation_case_out
from ..services.auth import current_user, require_roles
from ..services import subrogation as svc

router = APIRouter(tags=["subrogation"])

PARTY_ROLES = (Role.REPORTER, Role.ADJUSTER)


@router.post("/claims/{claim_id}/subrogations", status_code=status.HTTP_201_CREATED)
def open_subrogation(
    claim_id: int,
    body: SubrogationOpenIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADJUSTER)),
):
    """专员对造成损害的施工单位建立追偿案件。"""
    case = svc.open_case(db, claim_id, body.third_party_name, user)
    return subrogation_case_out(db, case)


@router.get("/claims/{claim_id}/subrogations")
def list_subrogations(
    claim_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    rows = db.scalars(
        select(SubrogationCase)
        .where(SubrogationCase.claim_id == claim_id)
        .order_by(SubrogationCase.id)
    ).all()
    return [subrogation_case_out(db, c) for c in rows]


@router.get("/subrogations/{case_id}")
def get_subrogation(
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    case = svc._get_case(db, case_id)
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/evidence")
def prepare_evidence(
    case_id: int,
    body: EvidenceIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADJUSTER)),
):
    """专员整理责任证据、请求金额与有凭证追偿费用。"""
    case = svc.prepare_evidence(
        db,
        case_id,
        body.evidence_note,
        body.requested_amount,
        body.fee_claimed,
        user,
        insurer_paid_amount=body.insurer_paid_amount,
    )
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/retention-confirm")
def confirm_retention(
    case_id: int,
    body: RetentionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.REPORTER)),
):
    """客户确认自身未获赔损失（自留损失）；保险公司权益取已实际支付赔款。"""
    case = svc.confirm_retention(db, case_id, body.customer_retention, user)
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/proposals", status_code=status.HTTP_201_CREATED)
def create_proposal(
    case_id: int,
    body: ProposalIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADJUSTER)),
):
    """登记债务人的和解提案：一次性低额早结，或高额分期回收。"""
    schedule_rows = [
        {"due_date": row.due_date, "due_amount": row.due_amount} for row in body.schedule
    ]
    proposal = svc.create_proposal(
        db, case_id, body.kind, body.total_amount, body.terms_note, schedule_rows, user
    )
    case = svc._get_case(db, proposal.case_id)
    return subrogation_case_out(db, case)


@router.post("/proposals/{proposal_id}/sign")
def sign_proposal(
    proposal_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.REPORTER, Role.ADJUSTER)),
):
    """当事人签署：客户与保险公司方分别签署，双方齐备合同才生效。"""
    proposal = svc.sign_proposal(db, proposal_id, user)
    case = svc._get_case(db, proposal.case_id)
    return subrogation_case_out(db, case)


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(
    proposal_id: int,
    body: RejectIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.REPORTER, Role.ADJUSTER)),
):
    """当事人拒绝提案（放弃债权只能由当事人决定，系统不代签）。"""
    proposal = svc.reject_proposal(db, proposal_id, body.note, user)
    case = svc._get_case(db, proposal.case_id)
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/receipts", status_code=status.HTTP_201_CREATED)
def register_receipt(
    case_id: int,
    body: ReceiptIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER)),
):
    """出纳登记债务人回款；同笔流水重复导入会被拦截。登记后尚需核实才参与分配。"""
    svc.register_receipt(
        db,
        case_id,
        body.external_ref,
        body.amount,
        body.received_at,
        body.note,
        user,
    )
    case = svc._get_case(db, case_id)
    return subrogation_case_out(db, case)


@router.post("/receipts/{receipt_id}/verify")
def verify_receipt(
    receipt_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER)),
):
    """核实回款：先扣追偿费用，剩余按累计净可分金额 2:1 分配并生成两方转付指令。"""
    receipt = svc.verify_receipt(db, receipt_id, user)
    case = svc._get_case(db, receipt.case_id)
    return subrogation_case_out(db, case)


@router.post("/schedule/{schedule_id}/overdue")
def mark_overdue(
    schedule_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER, Role.ADJUSTER)),
):
    """登记某期违约：产生可继续催收的余额与下一动作；已收款与未兑现承诺分开保留。"""
    item = svc.mark_installment_overdue(db, schedule_id, user)
    proposal = db.get(SubrogationProposal, item.proposal_id)
    case = svc._get_case(db, proposal.case_id)
    return subrogation_case_out(db, case)


@router.post("/transfers/{transfer_id}/settle")
def settle_transfer(
    transfer_id: int,
    body: TransferOutcomeIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER)),
):
    """登记外部转付结果：settled 实际到账；unknown 占住原指令，查明后才能续付。"""
    transfer = svc.settle_transfer(db, transfer_id, body.outcome, user)
    case = svc._get_case(db, transfer.case_id)
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/refunds")
def register_refund(
    case_id: int,
    body: RefundIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.PAY_OFFICER, Role.ADJUSTER)),
):
    """保险公司退还客户部分原赔款：下调保险方权益，已转客户款项不改写，差额挂待协商调整。"""
    svc.register_refund(db, case_id, body.refund_amount, body.note, user)
    case = svc._get_case(db, case_id)
    return subrogation_case_out(db, case)


@router.post("/adjustments/{adjustment_id}/resolve")
def resolve_adjustment(
    adjustment_id: int,
    body: AdjustmentResolveIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADJUSTER, Role.REPORTER)),
):
    """双方协商后处理待协商调整差额。"""
    adj = svc.resolve_adjustment(db, adjustment_id, body.resolution_note, user)
    case = svc._get_case(db, adj.case_id)
    return subrogation_case_out(db, case)


@router.post("/subrogations/{case_id}/release")
def request_release(
    case_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.CLOSER)),
):
    """结案人员申请出具责任释放凭证；条件不满足时拒绝并留痕（409 + 拒绝记录）。"""
    svc.request_release(db, case_id, user)
    case = svc._get_case(db, case_id)
    return subrogation_case_out(db, case)
