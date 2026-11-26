export const ITEM_STATUS = {
  submitted: ['待查勘', 'tag-gray'],
  recognized: ['已认可', 'tag-green'],
  disputed: ['争议中', 'tag-red'],
  recognized_after_dispute: ['争议后认可', 'tag-green'],
}

export const MATERIAL_STATUS = {
  pending: ['待补证', 'tag-red'],
  submitted: ['已提交待审核', 'tag-amber'],
  accepted: ['审核通过', 'tag-green'],
  rejected: ['审核不通过', 'tag-red'],
}

export const OFFER_STATUS = {
  open: ['待接受', 'tag-amber'],
  accepted: ['已接受', 'tag-green'],
  rejected: ['已拒绝', 'tag-gray'],
  conflicted: ['冲突失效', 'tag-red'],
}

export const BATCH_STATUS = {
  pending_acceptance: ['待接受', 'tag-amber'],
  accepted: ['待付款', 'tag-blue'],
  paid: ['已付清', 'tag-green'],
  cancelled: ['已作废', 'tag-gray'],
}

export const PAYMENT_STATUS = {
  locked: ['已锁定', 'tag-amber'],
  submitted_unknown: ['支付结果未知', 'tag-amber'],
  timed_out: ['提交超时·结果未知', 'tag-amber'],
  succeeded: ['支付成功', 'tag-green'],
  declined: ['网关拒绝', 'tag-red'],
}

export const STAGE = {
  survey_pending: '查勘理算中',
  awaiting_evidence: '待补证',
  awaiting_acceptance: '待接受',
  awaiting_payment: '待付款',
  payment_unknown: '支付结果未知',
  in_progress: '部分履行中',
  completed: '已完成',
}

export const GATEWAY_OPTIONS = [
  { value: 'success', label: '即时成功并返回回执' },
  { value: 'success_receipt_lost', label: '成功但响应丢失（稍后查询成功）' },
  { value: 'late_success', label: '提交超时，第二次查询才成功' },
  { value: 'decline', label: '网关明确拒绝' },
]

export const SUBROGATION_STATUS = {
  preparing: ['证据整理中', 'tag-amber'],
  awaiting_confirm: ['待客户确认自留损失', 'tag-amber'],
  proposing: ['和解协商中', 'tag-purple'],
  signed: ['合同已签署·待履行', 'tag-blue'],
  performing: ['履行中', 'tag-blue'],
  defaulted: ['分期违约·催收中', 'tag-red'],
  completed: ['已完成', 'tag-green'],
  released: ['已释放结案', 'tag-green'],
}

export const PROPOSAL_KIND = {
  lump_sum: '一次性和解（低额早结）',
  installment: '分期和解（高额慢收）',
}

export const PROPOSAL_STATUS = {
  pending_party_signs: ['待双方签署', 'tag-amber'],
  signed: ['双方已签署', 'tag-green'],
  rejected: ['已拒绝', 'tag-gray'],
  superseded: ['已被新提案替代', 'tag-gray'],
}

export const INSTALLMENT_STATUS = {
  promised: ['承诺未兑现', 'tag-gray'],
  partially_paid: ['部分到账', 'tag-amber'],
  paid: ['已足额到账', 'tag-green'],
  overdue: ['逾期违约', 'tag-red'],
}

export const RECOVERY_STATUS = {
  recorded: ['已登记·待核实', 'tag-amber'],
  verified: ['已核实·已分配', 'tag-green'],
  duplicate_rejected: ['重复导入·已拦截', 'tag-red'],
}

export const TRANSFER_STATUS = {
  pending: ['待转付', 'tag-amber'],
  settled: ['已转付到账', 'tag-green'],
  unknown: ['结果未知·占住原指令', 'tag-red'],
  cancelled: ['已作废', 'tag-gray'],
}

export const ADJUSTMENT_STATUS = {
  pending_negotiation: ['待协商调整', 'tag-red'],
  resolved: ['已协商了结', 'tag-green'],
}

export const RELEASE_STATUS = {
  pending: ['待出具', 'tag-amber'],
  issued: ['已出具', 'tag-green'],
  refused: ['条件不足·已拒绝', 'tag-red'],
}

export function tag(map, key) {
  const entry = map[key] || [key, 'tag-gray']
  return { text: entry[0], cls: entry[1] }
}
