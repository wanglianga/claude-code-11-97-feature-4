import enum


class Role(str, enum.Enum):
    REPORTER = "reporter"        # 报案人（客户）
    SURVEYOR = "surveyor"        # 查勘员
    ADJUSTER = "adjuster"        # 理算员（追偿中专员角色，整理责任证据与请求金额）
    PAY_OFFICER = "pay_officer"  # 付款复核员（追偿中出纳角色，登记回款与转付）
    CLOSER = "closer"            # 结案人员（履约条件满足后出具责任释放凭证）


class ItemStatus(str, enum.Enum):
    SUBMITTED = "submitted"          # 已上传，待查勘
    RECOGNIZED = "recognized"        # 查勘认可（认可金额确定）
    DISPUTED = "disputed"            # 有争议，待补证/报价
    RECOGNIZED_AFTER_DISPUTE = "recognized_after_dispute"  # 争议后补证获认可


class MaterialStatus(str, enum.Enum):
    PENDING = "pending"        # 待补证
    SUBMITTED = "submitted"    # 已补交，待审核
    ACCEPTED = "accepted"      # 审核通过
    REJECTED = "rejected"      # 审核不通过


class OfferStatus(str, enum.Enum):
    OPEN = "open"              # 待报案人接受
    ACCEPTED = "accepted"      # 已接受
    REJECTED = "rejected"      # 已拒绝
    CONFLICTED = "conflicted"  # 接受期间认可金额变化，报价冲突失效


class BatchStatus(str, enum.Enum):
    PENDING_ACCEPTANCE = "pending_acceptance"  # 待报案人接受
    ACCEPTED = "accepted"                      # 已接受，待付款
    PAID = "paid"                              # 全部款项支付成功
    CANCELLED = "cancelled"                    # 作废（冲突后重建）


class PaymentStatus(str, enum.Enum):
    LOCKED = "locked"                  # 已锁定待支付（占用事故额度）
    SUBMITTED_UNKNOWN = "submitted_unknown"  # 已提交，结果未知（回执丢失）
    SUCCEEDED = "succeeded"            # 支付成功
    DECLINED = "declined"              # 明确拒绝
    TIMED_OUT = "timed_out"            # 提交超时（结果未知，不重新生成付款）


class CorrectionStatus(str, enum.Enum):
    OPEN = "open"          # 待人工处理
    PROCESSED = "processed"  # 已处理


class GatewayOutcome(str, enum.Enum):
    SUCCESS = "success"                # 成功并即时返回回执
    SUCCESS_RECEIPT_LOST = "success_receipt_lost"  # 成功但响应丢失
    LATE_SUCCESS = "late_success"      # 首次结果未知，稍后查询成功
    DECLINE = "decline"                # 明确拒绝


# ---------------------------------------------------------------------------
# 追偿（subrogation）领域枚举
# ---------------------------------------------------------------------------

class SubrogationStatus(str, enum.Enum):
    PREPARING = "preparing"            # 专员整理责任证据与请求金额中
    AWAITING_CONFIRM = "awaiting_confirm"  # 待客户确认自留损失
    PROPOSING = "proposing"            # 双方协商和解提案中（含被拒后重新提案）
    SIGNED = "signed"                  # 提案已由客户与保险公司双方签署
    PERFORMING = "performing"          # 分期履行中（一次性合同收款未完成时同样使用）
    DEFAULTED = "defaulted"            # 分期违约，产生可继续催收的余额与下一动作
    COMPLETED = "completed"            # 债务人履约完毕（款项全部分配，释放凭证已出）
    RELEASED = "released"              # 责任释放凭证已出具（履约条件满足）


class ProposalKind(str, enum.Enum):
    LUMP_SUM = "lump_sum"              # 较低一次性和解额，尽快收款早结案
    INSTALLMENT = "installment"        # 较高总额分期回收


class ProposalStatus(str, enum.Enum):
    PENDING_PARTY_SIGNS = "pending_party_signs"  # 待客户与保险公司双方签署
    SIGNED = "signed"                            # 双方均已签署
    REJECTED = "rejected"                        # 被当事人拒绝，可重新提案
    SUPERSEDED = "superseded"                    # 被更新的提案替代


class RecoveryStatus(str, enum.Enum):
    """回款登记状态：未核实的钱不入结转，不能把已收冒作已分。"""

    RECORDED = "recorded"              # 出纳已登记，尚未核实
    VERIFIED = "verified"              # 已核实，可参与分配/结转
    DUPLICATE_REJECTED = "duplicate_rejected"  # 同笔回款重复导入，被拦截


class InstallmentStatus(str, enum.Enum):
    PROMISED = "promised"              # 合同承诺，尚未兑现（未兑现承诺，不得视为已履行）
    PARTIALLY_PAID = "partially_paid"  # 部分到账
    PAID = "paid"                      # 已全额到账并核实
    OVERDUE = "overdue"                # 逾期未足额到账（违约）


class TransferStatus(str, enum.Enum):
    """外部转付指令（受益人为保险公司/客户）。"""

    PENDING = "pending"                # 已生成，待执行
    SETTLED = "settled"                # 已实际转付成功
    UNKNOWN = "unknown"                # 转付结果未知，占住原指令，查明后续付
    CANCELLED = "cancelled"            # 指令作废（如日结前逐笔指令被合并替代）


class EquityAdjustmentStatus(str, enum.Enum):
    PENDING_NEGOTIATION = "pending_negotiation"  # 待协商调整（不能改写已转给客户的款项）
    RESOLVED = "resolved"                        # 已协商处理


class ReleaseStatus(str, enum.Enum):
    PENDING = "pending"                # 履约条件未满足，拒绝出具
    ISSUED = "issued"                  # 责任释放凭证已出具
    REFUSED = "refused"                # 提前索取被拒绝并留痕
