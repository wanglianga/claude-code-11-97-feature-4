from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .enums import (
    BatchStatus,
    CorrectionStatus,
    EquityAdjustmentStatus,
    InstallmentStatus,
    ItemStatus,
    MaterialStatus,
    OfferStatus,
    PaymentStatus,
    ProposalKind,
    ProposalStatus,
    RecoveryStatus,
    ReleaseStatus,
    Role,
    SubrogationStatus,
    TransferStatus,
)


def pg_enum(py_enum, type_name: str) -> SAEnum:
    """PG 枚举类型统一存储枚举的 value（小写），与 API 取值一致。"""
    return SAEnum(
        py_enum,
        name=type_name,
        values_callable=lambda members: [m.value for m in members],
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[Role] = mapped_column(pg_enum(Role, "user_role"))

    api_tokens: Mapped[list["ApiToken"]] = relationship(back_populates="user")


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship(back_populates="api_tokens")


class Policy(Base):
    """保单：保险标的、保障起止、事故免赔额、事故赔偿上限、收款人。"""

    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(primary_key=True)
    policy_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    subject: Mapped[str] = mapped_column(String(255))  # 保险标的
    coverage_start: Mapped[date] = mapped_column(Date)
    coverage_end: Mapped[date] = mapped_column(Date)
    deductible: Mapped[Decimal] = mapped_column(Numeric(12, 2))   # 事故免赔额（一次事故共享一次）
    limit_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # 事故赔偿上限
    payee_name: Mapped[str] = mapped_column(String(64))
    payee_account: Mapped[str] = mapped_column(String(64))

    claims: Mapped[list["Claim"]] = relationship(back_populates="policy")


class Claim(Base):
    """一次地震事故的报案（同一保单项下一次事故共享免赔与上限）。"""

    __tablename__ = "claims"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("policies.id"))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_desc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    policy: Mapped[Policy] = relationship(back_populates="claims")
    items: Mapped[list["LossItem"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="LossItem.seq"
    )
    batches: Mapped[list["SettlementBatch"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="SettlementBatch.id"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="Payment.id"
    )
    subrogations: Mapped[list["SubrogationCase"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan", order_by="SubrogationCase.id"
    )


class LossItem(Base):
    """分项损失（建筑 / 室内财产可分项查勘）。revision 在每次金额或材料修订时递增，用于报价冲突检测。"""

    __tablename__ = "loss_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(32))  # building / indoor
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    status: Mapped[ItemStatus] = mapped_column(pg_enum(ItemStatus, "item_status"))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    dispute_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    claim: Mapped[Claim] = relationship(back_populates="items")
    materials: Mapped[list["Material"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", order_by="Material.id"
    )

    __table_args__ = (UniqueConstraint("claim_id", "seq", name="uq_loss_item_seq"),)


class Material(Base):
    """补证请求与材料修订记录。"""

    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id", ondelete="CASCADE"), index=True)
    status: Mapped[MaterialStatus] = mapped_column(pg_enum(MaterialStatus, "material_status"))
    request_note: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    item: Mapped[LossItem] = relationship(back_populates="materials")


class Offer(Base):
    """理算员就争议项目提出的报价，绑定具体项目及材料修订快照。"""

    __tablename__ = "offers"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    status: Mapped[OfferStatus] = mapped_column(pg_enum(OfferStatus, "offer_status"))
    note: Mapped[str] = mapped_column(Text, default="")
    conflict_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    offer_items: Mapped[list["OfferItem"]] = relationship(
        back_populates="offer", cascade="all, delete-orphan"
    )


class OfferItem(Base):
    __tablename__ = "offer_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("offers.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    quoted_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    snapshot_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    snapshot_revision: Mapped[int] = mapped_column(Integer)

    offer: Mapped[Offer] = relationship(back_populates="offer_items")


class SettlementBatch(Base):
    """和解批次：无争议先行的部分和解（partial）或整案和解（whole_case）。"""

    __tablename__ = "settlement_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))  # partial / whole_case
    status: Mapped[BatchStatus] = mapped_column(pg_enum(BatchStatus, "batch_status"))
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"), server_default="0")
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    claim: Mapped[Claim] = relationship(back_populates="batches")
    batch_items: Mapped[list["BatchItem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="Payment.id"
    )


class BatchItem(Base):
    __tablename__ = "batch_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("settlement_batches.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    snapshot_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # 接受时的认可金额快照
    snapshot_revision: Mapped[int] = mapped_column(Integer)            # 接受时的项目修订号快照

    batch: Mapped[SettlementBatch] = relationship(back_populates="batch_items")


class Payment(Base):
    """一笔付款。LOCKED / 结果未知状态均占用事故额度；超时不重新生成新付款，只能查询回执。"""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("settlement_batches.id", ondelete="CASCADE"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[PaymentStatus] = mapped_column(pg_enum(PaymentStatus, "payment_status"))
    gateway_outcome: Mapped[str] = mapped_column(String(40))  # 模拟器选择的结果模式
    gateway_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    poll_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    last_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    claim: Mapped[Claim] = relationship(back_populates="payments")
    batch: Mapped[SettlementBatch] = relationship(back_populates="payments")
    events: Mapped[list["PaymentEvent"]] = relationship(
        back_populates="payment", cascade="all, delete-orphan", order_by="PaymentEvent.id"
    )


class PaymentEvent(Base):
    """付款过程审计轨迹（提交、回执丢失、查询、成功、拒绝）。"""

    __tablename__ = "payment_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    payment: Mapped[Payment] = relationship(back_populates="events")


class CorrectionCase(Base):
    """已付款项目再发现错误时的人工更正案件；不静默修改历史付款。"""

    __tablename__ = "correction_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("loss_items.id"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    status: Mapped[CorrectionStatus] = mapped_column(
        pg_enum(CorrectionStatus, "correction_status"),
        default=CorrectionStatus.OPEN,
        server_default=CorrectionStatus.OPEN.value,
    )
    reason: Mapped[str] = mapped_column(Text)
    process_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    processed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# 追偿（subrogation）领域：赔款到账后向造成损害的施工单位追偿
# 所有金额字段均以“分”为单位整数存储（_cents 后缀），杜绝浮点尾差。
# ---------------------------------------------------------------------------

class SubrogationCase(Base):
    """同案追偿：专员整理证据 → 客户确认自留损失 → 双方签署和解 → 回款核销分配 → 责任释放。"""

    __tablename__ = "subrogation_cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id", ondelete="CASCADE"), index=True)
    third_party_name: Mapped[str] = mapped_column(String(128))  # 债务人（施工单位）
    status: Mapped[SubrogationStatus] = mapped_column(
        pg_enum(SubrogationStatus, "subrogation_status"),
        default=SubrogationStatus.PREPARING,
        server_default=SubrogationStatus.PREPARING.value,
    )
    # 专员整理的责任证据与请求金额
    evidence_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_amount_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    prepared_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # 客户确认自身未获赔损失（自留损失）与保险公司已付赔款形成的权益
    customer_retention_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    insurer_equity_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # 有凭证的追偿费用：先从回款中偿付，剩余款才按 2:1 分配
    fee_claimed_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fee_paid_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # 权益调减累计（保险公司后来退还客户的原赔款），调减不改变已转付款项
    equity_reduced_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # 累计已计算应分（逐笔保留来源）与累计实际转付
    insurer_allocated_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    customer_allocated_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    insurer_transferred_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    customer_transferred_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    # 资金分配执行协议：本系统只运行逐笔（per_receipt）；日结模式不并行实现
    distribution_mode: Mapped[str] = mapped_column(String(32), default="per_receipt", server_default="per_receipt")
    next_action: Mapped[str | None] = mapped_column(Text, nullable=True)  # 违约后的下一催收动作
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    claim: Mapped[Claim] = relationship(back_populates="subrogations")
    proposals: Mapped[list["SubrogationProposal"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="SubrogationProposal.id"
    )
    receipts: Mapped[list["RecoveryReceipt"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="RecoveryReceipt.id"
    )
    events: Mapped[list["SubrogationEvent"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="SubrogationEvent.id"
    )


class SubrogationProposal(Base):
    """债务人的和解提案：一次性（低额早结）或分期（高额慢收）。签署是当事人双方法律动作。"""

    __tablename__ = "subrogation_proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    kind: Mapped[ProposalKind] = mapped_column(pg_enum(ProposalKind, "proposal_kind"))
    status: Mapped[ProposalStatus] = mapped_column(
        pg_enum(ProposalStatus, "proposal_status"),
        default=ProposalStatus.PENDING_PARTY_SIGNS,
        server_default=ProposalStatus.PENDING_PARTY_SIGNS.value,
    )
    total_amount_cents: Mapped[int] = mapped_column(Integer)
    terms_note: Mapped[str] = mapped_column(Text, default="")
    # 双方签署：保险公司方（专员代表）与客户分别签署，软件不代替当事人放弃债权
    insurer_signed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    insurer_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    customer_signed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    customer_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reject_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    case: Mapped[SubrogationCase] = relationship(back_populates="proposals")
    schedule: Mapped[list["SubrogationSchedule"]] = relationship(
        back_populates="proposal", cascade="all, delete-orphan", order_by="SubrogationSchedule.seq"
    )


class SubrogationSchedule(Base):
    """履行计划：一次性合同为 1 期；分期合同为多期。承诺不等于履行，须实际到账核实。"""

    __tablename__ = "subrogation_schedule"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("subrogation_proposals.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date] = mapped_column(Date)
    due_amount_cents: Mapped[int] = mapped_column(Integer)
    received_amount_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[InstallmentStatus] = mapped_column(
        pg_enum(InstallmentStatus, "installment_status"),
        default=InstallmentStatus.PROMISED,
        server_default=InstallmentStatus.PROMISED.value,
    )
    overdue_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    proposal: Mapped[SubrogationProposal] = relationship(back_populates="schedule")


class RecoveryReceipt(Base):
    """出纳登记的债务人回款。未核实不入结转；同笔流水重复导入被拦截并留痕。"""

    __tablename__ = "recovery_receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("subrogation_proposals.id"))
    external_ref: Mapped[str] = mapped_column(String(64))  # 债务人打款流水号（幂等键）
    amount_cents: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[RecoveryStatus] = mapped_column(pg_enum(RecoveryStatus, "recovery_status"))
    duplicate_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("recovery_receipts.id"), nullable=True
    )
    fee_deducted_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    distributable_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    registered_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    verified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    case: Mapped[SubrogationCase] = relationship(back_populates="receipts")
    allocations: Mapped[list["AllocationLine"]] = relationship(
        back_populates="receipt", cascade="all, delete-orphan", order_by="AllocationLine.id"
    )
    transfers: Mapped[list["TransferInstruction"]] = relationship(
        back_populates="receipt", cascade="all, delete-orphan", order_by="TransferInstruction.id"
    )


class AllocationLine(Base):
    """逐笔应分权益：每笔核实回款生成保险方/客户各一行，保留来源回款。"""

    __tablename__ = "allocation_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("recovery_receipts.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    party: Mapped[str] = mapped_column(String(16))  # insurer / customer
    amount_cents: Mapped[int] = mapped_column(Integer)           # 本笔增量
    cumulative_after_cents: Mapped[int] = mapped_column(Integer)  # 分配后该方累计应分

    receipt: Mapped[RecoveryReceipt] = relationship(back_populates="allocations")


class TransferInstruction(Base):
    """外部转付指令（逐笔协议：每笔核实回款对应两方各一条）。未知结果占住原指令。"""

    __tablename__ = "transfer_instructions"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("recovery_receipts.id", ondelete="CASCADE"))
    party: Mapped[str] = mapped_column(String(16))  # insurer / customer
    amount_cents: Mapped[int] = mapped_column(Integer)
    status: Mapped[TransferStatus] = mapped_column(
        pg_enum(TransferStatus, "transfer_status"),
        default=TransferStatus.PENDING,
        server_default=TransferStatus.PENDING.value,
    )
    transfer_ref: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unknown_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    poll_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    receipt: Mapped[RecoveryReceipt] = relationship(back_populates="transfers")


class EquityAdjustment(Base):
    """保险公司退还客户部分原赔款：权益下调；已转客户款项不改写，差额形成待协商调整。"""

    __tablename__ = "equity_adjustments"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    refund_amount_cents: Mapped[int] = mapped_column(Integer)
    pending_delta_cents: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[EquityAdjustmentStatus] = mapped_column(
        pg_enum(EquityAdjustmentStatus, "equity_adjustment_status")
    )
    note: Mapped[str] = mapped_column(Text, default="")
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReleaseCertificate(Base):
    """责任释放凭证：仅在履约条件满足后由结案人员出具；提前索取被拒绝并留痕。"""

    __tablename__ = "release_certificates"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    certificate_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[ReleaseStatus] = mapped_column(pg_enum(ReleaseStatus, "release_status"))
    reason: Mapped[str] = mapped_column(Text)
    issued_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SubrogationEvent(Base):
    """追偿过程审计轨迹（证据、确认、签署、回款、分配、违约、调整、释放）。"""

    __tablename__ = "subrogation_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("subrogation_cases.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(48))
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    case: Mapped[SubrogationCase] = relationship(back_populates="events")
