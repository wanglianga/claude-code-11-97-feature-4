"""追偿领域序列化：金额按分存储，对外统一输出元字符串（两位小数）并附分整数。"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .enums import (
    EquityAdjustmentStatus,
    RecoveryStatus,
    TransferStatus,
)
from .models import (
    AllocationLine,
    EquityAdjustment,
    RecoveryReceipt,
    ReleaseCertificate,
    SubrogationCase,
    SubrogationProposal,
    TransferInstruction,
)
from .services.recovery_calc import cents_to_yuan


def _m(cents: int) -> str:
    return cents_to_yuan(int(cents or 0))


def schedule_out(item) -> dict:
    return {
        "id": item.id,
        "seq": item.seq,
        "due_date": item.due_date.isoformat(),
        "due_amount": _m(item.due_amount_cents),
        "due_amount_cents": item.due_amount_cents,
        "received_amount": _m(item.received_amount_cents),
        "received_amount_cents": item.received_amount_cents,
        "outstanding_cents": max(0, item.due_amount_cents - item.received_amount_cents),
        "status": item.status.value,
        "overdue_marked_at": item.overdue_marked_at.isoformat() if item.overdue_marked_at else None,
    }


def proposal_out(db: Session, p: SubrogationProposal) -> dict:
    return {
        "id": p.id,
        "kind": p.kind.value,
        "status": p.status.value,
        "total_amount": _m(p.total_amount_cents),
        "total_amount_cents": p.total_amount_cents,
        "terms_note": p.terms_note,
        "insurer_signed_at": p.insurer_signed_at.isoformat() if p.insurer_signed_at else None,
        "customer_signed_at": p.customer_signed_at.isoformat() if p.customer_signed_at else None,
        "reject_note": p.reject_note,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
        "schedule": [schedule_out(s) for s in p.schedule],
    }


def allocation_out(a: AllocationLine) -> dict:
    return {
        "id": a.id,
        "receipt_id": a.receipt_id,
        "party": a.party,
        "amount": _m(a.amount_cents),
        "amount_cents": a.amount_cents,
        "cumulative_after": _m(a.cumulative_after_cents),
        "cumulative_after_cents": a.cumulative_after_cents,
    }


def transfer_out(t: TransferInstruction) -> dict:
    return {
        "id": t.id,
        "receipt_id": t.receipt_id,
        "party": t.party,
        "amount": _m(t.amount_cents),
        "amount_cents": t.amount_cents,
        "status": t.status.value,
        "transfer_ref": t.transfer_ref,
        "note": t.note,
        "poll_count": t.poll_count,
        "created_at": t.created_at.isoformat(),
        "settled_at": t.settled_at.isoformat() if t.settled_at else None,
        "unknown_since": t.unknown_since.isoformat() if t.unknown_since else None,
    }


def receipt_out(db: Session, r: RecoveryReceipt) -> dict:
    allocations = list(
        db.scalars(
            select(AllocationLine).where(AllocationLine.receipt_id == r.id).order_by(AllocationLine.id)
        ).all()
    )
    transfers = list(
        db.scalars(
            select(TransferInstruction).where(TransferInstruction.receipt_id == r.id).order_by(TransferInstruction.id)
        ).all()
    )
    return {
        "id": r.id,
        "proposal_id": r.proposal_id,
        "external_ref": r.external_ref,
        "amount": _m(r.amount_cents),
        "amount_cents": r.amount_cents,
        "received_at": r.received_at.isoformat(),
        "status": r.status.value,
        "duplicate_of_id": r.duplicate_of_id,
        "fee_deducted": _m(r.fee_deducted_cents),
        "fee_deducted_cents": r.fee_deducted_cents,
        "distributable": _m(r.distributable_cents),
        "distributable_cents": r.distributable_cents,
        "note": r.note,
        "verified_at": r.verified_at.isoformat() if r.verified_at else None,
        "created_at": r.created_at.isoformat(),
        "allocations": [allocation_out(a) for a in allocations],
        "transfers": [transfer_out(t) for t in transfers],
    }


def adjustment_out(a: EquityAdjustment) -> dict:
    return {
        "id": a.id,
        "refund_amount": _m(a.refund_amount_cents),
        "refund_amount_cents": a.refund_amount_cents,
        "pending_delta": _m(a.pending_delta_cents),
        "pending_delta_cents": a.pending_delta_cents,
        "status": a.status.value,
        "note": a.note,
        "resolution_note": a.resolution_note,
        "created_at": a.created_at.isoformat(),
        "resolved_at": a.resolved_at.isoformat() if a.resolved_at else None,
    }


def certificate_out(c: ReleaseCertificate) -> dict:
    return {
        "id": c.id,
        "certificate_no": c.certificate_no,
        "status": c.status.value,
        "reason": c.reason,
        "created_at": c.created_at.isoformat(),
        "issued_at": c.issued_at.isoformat() if c.issued_at else None,
    }


def subrogation_case_out(db: Session, case: SubrogationCase) -> dict:
    proposals = list(
        db.scalars(
            select(SubrogationProposal)
            .where(SubrogationProposal.case_id == case.id)
            .order_by(SubrogationProposal.id)
        ).all()
    )
    receipts = list(
        db.scalars(
            select(RecoveryReceipt).where(RecoveryReceipt.case_id == case.id).order_by(RecoveryReceipt.id)
        ).all()
    )
    adjustments = list(
        db.scalars(
            select(EquityAdjustment).where(EquityAdjustment.case_id == case.id).order_by(EquityAdjustment.id)
        ).all()
    )
    certificates = list(
        db.scalars(
            select(ReleaseCertificate).where(ReleaseCertificate.case_id == case.id).order_by(ReleaseCertificate.id)
        ).all()
    )
    transfers = list(
        db.scalars(
            select(TransferInstruction).where(TransferInstruction.case_id == case.id).order_by(TransferInstruction.id)
        ).all()
    )

    verified = [r for r in receipts if r.status == RecoveryStatus.VERIFIED]
    recorded = [r for r in receipts if r.status == RecoveryStatus.RECORDED]
    duplicates = [r for r in receipts if r.status == RecoveryStatus.DUPLICATE_REJECTED]
    received_total = sum(r.amount_cents for r in verified)
    promised_total = sum(s.due_amount_cents for p in proposals for s in p.schedule)
    received_promised = sum(s.received_amount_cents for p in proposals for s in p.schedule)
    outstanding = max(0, promised_total - received_promised)
    pending_transfer = sum(t.amount_cents for t in transfers if t.status == TransferStatus.PENDING)
    unknown_transfer = sum(t.amount_cents for t in transfers if t.status == TransferStatus.UNKNOWN)

    insurer_equity_now = case.insurer_equity_cents - case.equity_reduced_cents
    summary = {
        # 已收款（核实）与已转付分别呈现，不能把已收冒作已分
        "received_verified_total": _m(received_total),
        "received_verified_total_cents": received_total,
        "recorded_pending_verify_count": len(recorded),
        "duplicate_count": len(duplicates),
        "fee_claimed": _m(case.fee_claimed_cents),
        "fee_paid": _m(case.fee_paid_cents),
        "promised_total": _m(promised_total),
        "promised_total_cents": promised_total,
        "received_against_promise": _m(received_promised),
        "outstanding_balance": _m(outstanding),
        "outstanding_balance_cents": outstanding,
        "insurer_equity_original": _m(case.insurer_equity_cents),
        "insurer_equity_current": _m(insurer_equity_now),
        "insurer_equity_remaining": _m(max(0, insurer_equity_now - case.insurer_allocated_cents)),
        "customer_equity_remaining": _m(
            max(0, case.customer_retention_cents - case.customer_allocated_cents)
        ),
        "insurer_allocated": _m(case.insurer_allocated_cents),
        "customer_allocated": _m(case.customer_allocated_cents),
        "insurer_transferred": _m(case.insurer_transferred_cents),
        "customer_transferred": _m(case.customer_transferred_cents),
        "pending_transfer_total": _m(pending_transfer),
        "unknown_transfer_total": _m(unknown_transfer),
        "pending_negotiation_count": len(
            [a for a in adjustments if a.status == EquityAdjustmentStatus.PENDING_NEGOTIATION]
        ),
    }

    return {
        "id": case.id,
        "claim_id": case.claim_id,
        "third_party_name": case.third_party_name,
        "status": case.status.value,
        "evidence_note": case.evidence_note,
        "requested_amount": _m(case.requested_amount_cents),
        "requested_amount_cents": case.requested_amount_cents,
        "customer_retention": _m(case.customer_retention_cents),
        "distribution_mode": case.distribution_mode,
        "next_action": case.next_action,
        "prepared_at": case.prepared_at.isoformat() if case.prepared_at else None,
        "confirmed_at": case.confirmed_at.isoformat() if case.confirmed_at else None,
        "created_at": case.created_at.isoformat(),
        "summary": summary,
        "proposals": [proposal_out(db, p) for p in proposals],
        "receipts": [receipt_out(db, r) for r in receipts],
        "adjustments": [adjustment_out(a) for a in adjustments],
        "certificates": [certificate_out(c) for c in certificates],
        "events": [
            {"event_type": e.event_type, "detail": e.detail, "created_at": e.created_at.isoformat()}
            for e in case.events
        ],
    }
