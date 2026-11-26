<template>
  <div class="panel">
    <h2>同案追偿（向施工单位） <span class="muted" style="font-weight:400">（金额按分存储；已收款与已转付、承诺与履行分别记账）</span></h2>

    <details v-if="auth.isAdjuster && !claim.subrogations.length" style="margin-bottom:10px">
      <summary style="cursor:pointer; font-weight:600">＋ 专员建立追偿案件</summary>
      <label class="field" style="margin-top:10px">责任施工单位（债务人）
        <input v-model="openForm.third_party_name" placeholder="如：城东建筑工程有限公司" />
      </label>
      <button @click="openCase">建立追偿案件</button>
    </details>

    <div v-if="!claim.subrogations.length" class="muted">暂无追偿案件。</div>

    <div v-for="c in claim.subrogations" :key="c.id" class="sub-card">
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
        <strong>追偿案件 #{{ c.id }}</strong>
        <span class="tag" :class="subTag(c.status).cls">{{ subTag(c.status).text }}</span>
        <span class="tag tag-gray">债务人：{{ c.third_party_name }}</span>
        <span class="muted">请求金额 ¥{{ c.requested_amount }}（分整数：{{ c.requested_amount_cents }}）</span>
      </div>
      <p v-if="c.next_action" class="alert alert-warn" style="margin-top:8px">下一动作：{{ c.next_action }}</p>

      <!-- 总览卡片：已收款 / 未兑现承诺 / 已转付 严格区分 -->
      <div class="grid-3" style="margin-top:10px">
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.received_verified_total }}</div><div class="k">已核实回款（已收）</div></div>
        <div class="money-card sub-card"><div class="v" style="color:var(--warn)">¥{{ c.summary.pending_transfer_total }}</div><div class="k">待转付（已收未分）</div></div>
        <div class="money-card sub-card"><div class="v" style="color:var(--danger)">¥{{ c.summary.outstanding_balance }}</div><div class="k">未兑现承诺余额（可催收）</div></div>
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.fee_paid }} / ¥{{ c.summary.fee_claimed }}</div><div class="k">追偿费用已偿/凭证额（优先偿付）</div></div>
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.insurer_allocated }} / ¥{{ c.summary.insurer_transferred }}</div><div class="k">保险方应分 / 已实际转付</div></div>
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.customer_allocated }} / ¥{{ c.summary.customer_transferred }}</div><div class="k">客户应分 / 已实际转付</div></div>
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.insurer_equity_current }}</div><div class="k">保险方当前权益（原 ¥{{ c.summary.insurer_equity_original }}）</div></div>
        <div class="money-card sub-card"><div class="v">¥{{ c.summary.insurer_equity_remaining }} / ¥{{ c.summary.customer_equity_remaining }}</div><div class="k">保险方 / 客户剩余权益</div></div>
        <div class="money-card sub-card"><div class="v" :style="{ color: c.summary.unknown_transfer_total !== '0.00' ? 'var(--danger)' : '' }">¥{{ c.summary.unknown_transfer_total }}</div><div class="k">结果未知转付（占住原指令）</div></div>
      </div>

      <!-- 1. 责任证据与请求金额 -->
      <details v-if="auth.isAdjuster && ['preparing','awaiting_confirm'].includes(c.status)" style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">① 专员整理责任证据与请求金额</summary>
        <label class="field">责任证据说明<input v-model="evidenceForm[c.id].evidence_note" placeholder="施工合同、鉴定报告、现场照片等" /></label>
        <div class="inline-form">
          <label class="field">请求金额（元）<input v-model="evidenceForm[c.id].requested_amount" type="number" placeholder="30000.00" /></label>
          <label class="field">有凭证追偿费用（元）<input v-model="evidenceForm[c.id].fee_claimed" type="number" placeholder="2000.00" /></label>
          <label class="field">保险方已付赔款权益（元，留空取赔款实付总额）<input v-model="evidenceForm[c.id].insurer_paid_amount" type="number" placeholder="20000.00" /></label>
          <button @click="submitEvidence(c.id)">提交证据</button>
        </div>
      </details>
      <div v-if="c.evidence_note" style="margin-top:8px" class="muted">证据：{{ c.evidence_note }}</div>

      <!-- 2. 客户确认自留损失 -->
      <details v-if="auth.isReporter && c.status === 'awaiting_confirm'" style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">② 客户确认自身未获赔损失（自留损失）</summary>
        <div class="inline-form" style="margin-top:8px">
          <label class="field">自留损失（元）<input v-model="retentionForm[c.id]" type="number" placeholder="10000.00" /></label>
          <button @click="confirmRetention(c.id)">确认自留损失</button>
        </div>
      </details>

      <!-- 3. 和解提案 -->
      <details v-if="auth.isAdjuster && ['proposing','defaulted'].includes(c.status)" style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">③ 登记债务人和解提案（一次性低额早结 / 分期高额慢收）</summary>
        <div class="inline-form" style="margin-top:8px">
          <label class="field">和解方式
            <select v-model="proposalForm.kind" @change="onKindChange">
              <option value="lump_sum">一次性和解（低额、尽快收款）</option>
              <option value="installment">分期和解（高额、持续控制到期/违约）</option>
            </select>
          </label>
          <label class="field">和解总额（元）<input v-model="proposalForm.total_amount" type="number" placeholder="不超过请求金额" /></label>
          <label class="field">条款说明<input v-model="proposalForm.terms_note" /></label>
        </div>
        <table style="margin-top:8px">
          <thead><tr><th>期次</th><th>到期日</th><th>本期金额（元）</th><th v-if="proposalForm.kind === 'installment'"></th></tr></thead>
          <tbody>
            <tr v-for="(row, idx) in proposalForm.rows" :key="idx">
              <td>第 {{ idx + 1 }} 期</td>
              <td><input type="date" v-model="row.due_date" /></td>
              <td><input type="number" v-model="row.due_amount" :disabled="proposalForm.kind === 'lump_sum'" /></td>
              <td v-if="proposalForm.kind === 'installment'">
                <button class="danger" @click="proposalForm.rows.splice(idx, 1)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div style="margin-top:6px">
          <button v-if="proposalForm.kind === 'installment'" class="secondary" @click="addRow">＋ 增加一期</button>
          <button @click="submitProposal(c.id)" style="margin-left:8px">提交提案（待双方签署）</button>
        </div>
        <p class="muted" style="margin:6px 0 0">软件不代替当事人放弃债权：提案须客户与保险公司分别签署；签署分期协议不等于债务已履行。</p>
      </details>

      <div v-for="p in c.proposals" :key="p.id" class="sub-card" style="margin-top:10px">
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
          <strong>提案 #{{ p.id }}</strong>
          <span class="tag tag-purple">{{ KIND[p.kind] }}</span>
          <span class="tag" :class="proposalTag(p.status).cls">{{ proposalTag(p.status).text }}</span>
          <span class="num">总额 ¥{{ p.total_amount }}</span>
          <span class="tag tag-gray" v-if="p.insurer_signed_at">保险公司已签 {{ fmt(p.insurer_signed_at) }}</span>
          <span class="tag tag-gray" v-if="p.customer_signed_at">客户已签 {{ fmt(p.customer_signed_at) }}</span>
        </div>
        <p v-if="p.reject_note" class="alert alert-warn" style="margin-top:6px">拒绝/替代说明：{{ p.reject_note }}</p>
        <table style="margin-top:8px">
          <thead><tr><th>期次</th><th>到期日</th><th>承诺金额</th><th>实际到账</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="s in p.schedule" :key="s.id">
              <td>第 {{ s.seq }} 期</td>
              <td>{{ s.due_date }}</td>
              <td class="num">¥{{ s.due_amount }}</td>
              <td class="num">¥{{ s.received_amount }}<span class="muted">（欠 ¥{{ (s.outstanding_cents / 100).toFixed(2) }}）</span></td>
              <td><span class="tag" :class="instTag(s.status).cls">{{ instTag(s.status).text }}</span></td>
              <td>
                <button v-if="(auth.isPayOfficer || auth.isAdjuster) && s.status !== 'paid' && s.status !== 'overdue'"
                  class="danger" @click="markOverdue(s.id)">登记逾期违约</button>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-if="p.status === 'pending_party_signs'" style="margin-top:8px">
          <button v-if="auth.isAdjuster && !p.insurer_signed_at" @click="sign(p.id)">保险公司方签署</button>
          <button v-if="auth.isReporter && !p.customer_signed_at" @click="sign(p.id)">客户签署</button>
          <button v-if="(auth.isAdjuster || auth.isReporter)" class="danger" @click="reject(p.id)">拒绝提案</button>
          <span class="muted" style="margin-left:8px">双方签署齐备后合同才生效。</span>
        </div>
      </div>

      <!-- 4. 回款登记与核销 -->
      <details v-if="auth.isPayOfficer && ['signed','performing','defaulted'].includes(c.status)" style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">④ 出纳登记债务人回款（同笔流水重复导入将被拦截）</summary>
        <div class="inline-form" style="margin-top:8px">
          <label class="field">打款流水号<input v-model="receiptForm[c.id].external_ref" placeholder="幂等键，如 INST-001" /></label>
          <label class="field">到账金额（元）<input v-model="receiptForm[c.id].amount" type="number" /></label>
          <label class="field">到账时间<input v-model="receiptForm[c.id].received_at" type="datetime-local" /></label>
          <label class="field">备注<input v-model="receiptForm[c.id].note" /></label>
          <button @click="registerReceipt(c.id)">登记（待核实）</button>
        </div>
      </details>

      <h3 style="margin-top:12px">回款、逐笔分配与外部转付指令（执行协议：{{ c.distribution_mode === 'per_receipt' ? '逐笔' : '日结' }}）</h3>
      <div v-if="!c.receipts.length" class="muted">暂无回款。</div>
      <div v-for="r in c.receipts" :key="r.id" class="sub-card">
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
          <strong>回款 #{{ r.id }}</strong>
          <span class="tag" :class="recoveryTag(r.status).cls">{{ recoveryTag(r.status).text }}</span>
          <span class="num">¥{{ r.amount }}</span>
          <span class="tag tag-gray">流水 {{ r.external_ref }}</span>
          <span class="muted">{{ fmt(r.received_at) }}</span>
          <span v-if="r.duplicate_of_id" class="tag tag-red">重复于 #{{ r.duplicate_of_id }}</span>
        </div>
        <p v-if="r.status === 'verified'" class="muted" style="margin:6px 0">
          优先扣追偿费用 ¥{{ r.fee_deducted }} → 净可分 ¥{{ r.distributable }}
        </p>
        <table v-if="r.allocations.length" style="margin-top:6px">
          <thead><tr><th>受益方</th><th>本笔应分（来源本回款）</th><th>分配后累计应分</th></tr></thead>
          <tbody>
            <tr v-for="a in r.allocations" :key="a.id">
              <td>{{ partyName(a.party) }}</td>
              <td class="num">¥{{ a.amount }}（{{ a.amount_cents }} 分）</td>
              <td class="num">¥{{ a.cumulative_after }}</td>
            </tr>
          </tbody>
        </table>
        <div v-for="t in r.transfers" :key="t.id" style="margin-top:6px; display:flex; gap:8px; align-items:center; flex-wrap:wrap">
          <span class="tag tag-gray">转付 #{{ t.id }} → {{ partyName(t.party) }}</span>
          <span class="num">¥{{ t.amount }}</span>
          <span class="tag" :class="transferTag(t.status).cls">{{ transferTag(t.status).text }}</span>
          <span class="muted">{{ t.transfer_ref }}｜{{ t.note || '' }}</span>
          <template v-if="auth.isPayOfficer && t.status !== 'settled' && t.status !== 'cancelled'">
            <button @click="settle(t.id, 'settled')">登记转付成功</button>
            <button class="danger" @click="settle(t.id, 'unknown')">登记结果未知</button>
          </template>
        </div>
        <div v-if="auth.isPayOfficer && r.status === 'recorded'" style="margin-top:8px">
          <button @click="verifyReceipt(r.id)">核实并按累计 2:1 核销分配</button>
          <span class="muted">未核实回款不入结转，已收不等于已分。</span>
        </div>
      </div>

      <!-- 5. 权益调整（原赔款退还） -->
      <details v-if="(auth.isPayOfficer || auth.isAdjuster) && ['signed','performing','defaulted'].includes(c.status)" style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">⑤ 保险公司退还客户部分原赔款（权益下调，已转款项不改写）</summary>
        <div class="inline-form" style="margin-top:8px">
          <label class="field">退还金额（元）<input v-model="refundForm[c.id].refund_amount" type="number" /></label>
          <label class="field">说明<input v-model="refundForm[c.id].note" /></label>
          <button @click="registerRefund(c.id)">登记退还与待协商调整</button>
        </div>
      </details>
      <div v-for="a in c.adjustments" :key="a.id" class="sub-card" style="margin-top:8px">
        <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
          <strong>权益调整 #{{ a.id }}</strong>
          <span class="tag" :class="a.status === 'pending_negotiation' ? 'tag-red' : 'tag-green'">
            {{ a.status === 'pending_negotiation' ? '待协商调整' : '已协商了结' }}
          </span>
          <span class="num">退还 ¥{{ a.refund_amount }}</span>
          <span v-if="a.pending_delta_cents > 0" class="tag tag-amber">待协商差额 ¥{{ a.pending_delta }}</span>
        </div>
        <p class="muted" style="margin:6px 0">{{ a.note }} {{ a.resolution_note ? '｜处理：' + a.resolution_note : '' }}</p>
        <div v-if="auth.isAdjuster && a.status === 'pending_negotiation'" class="inline-form">
          <label class="field">协商结论<input v-model="adjResolveForm[a.id]" /></label>
          <button @click="resolveAdjustment(a.id)">登记协商结论</button>
        </div>
      </div>

      <!-- 6. 责任释放 -->
      <div style="margin-top:10px">
        <button v-if="auth.isCloser" @click="requestRelease(c.id)">结案人员申请责任释放凭证</button>
        <span class="muted" v-if="!auth.isCloser">责任释放凭证由结案人员在履约条件全部满足后出具。</span>
      </div>
      <div v-for="cert in c.certificates" :key="cert.id" style="margin-top:6px; display:flex; gap:8px; align-items:center; flex-wrap:wrap">
        <strong>释放凭证 #{{ cert.id }}</strong>
        <span class="tag" :class="cert.status === 'issued' ? 'tag-green' : 'tag-red'">
          {{ cert.status === 'issued' ? '已出具 ' + cert.certificate_no : '提前索取被拒绝' }}
        </span>
        <span class="muted">{{ cert.reason }}</span>
      </div>

      <!-- 审计轨迹 -->
      <details style="margin-top:10px">
        <summary style="cursor:pointer; font-weight:600">审计轨迹（{{ c.events.length }}）</summary>
        <div class="event-log" style="margin-top:6px">
          <div v-for="(e, i) in c.events" :key="i">
            · {{ fmt(e.created_at) }} 【{{ e.event_type }}】{{ e.detail }}
          </div>
        </div>
      </details>
    </div>
  </div>
</template>

<script setup>
import { reactive, watch } from 'vue'
import api from '../api'
import { useAuthStore } from '../store'
import {
  SUBROGATION_STATUS, PROPOSAL_KIND, PROPOSAL_STATUS, INSTALLMENT_STATUS,
  RECOVERY_STATUS, TRANSFER_STATUS, tag,
} from '../labels'

const props = defineProps({ claim: Object })
const emit = defineEmits(['changed', 'error'])
const auth = useAuthStore()

const KIND = PROPOSAL_KIND
const subTag = (k) => tag(SUBROGATION_STATUS, k)
const proposalTag = (k) => tag(PROPOSAL_STATUS, k)
const instTag = (k) => tag(INSTALLMENT_STATUS, k)
const recoveryTag = (k) => tag(RECOVERY_STATUS, k)
const transferTag = (k) => tag(TRANSFER_STATUS, k)
const partyName = (p) => (p === 'insurer' ? '保险公司' : '客户')
function fmt(s) { return s ? s.replace('T', ' ').slice(0, 16) : '' }

const openForm = reactive({ third_party_name: '' })
const emptyEvidence = () => ({ evidence_note: '', requested_amount: '30000.00', fee_claimed: '2000.00', insurer_paid_amount: '20000.00' })
const evidenceForm = reactive({})
const retentionForm = reactive({})
const receiptForm = reactive({})
const refundForm = reactive({})
const adjResolveForm = reactive({})
const proposalForm = reactive({
  kind: 'lump_sum',
  total_amount: '28000.00',
  terms_note: '',
  rows: [{ due_date: '2026-12-01', due_amount: '28000.00' }],
})

function ensure(map, id, factory) {
  if (!map[id]) map[id] = factory()
  return map[id]
}
function initCaseForms(c) {
  ensure(evidenceForm, c.id, emptyEvidence)
  ensure(retentionForm, c.id, () => '10000.00')
  ensure(receiptForm, c.id, () => ({ external_ref: '', amount: '', received_at: '', note: '' }))
  ensure(refundForm, c.id, () => ({ refund_amount: '', note: '' }))
}
for (const c of props.claim.subrogations || []) initCaseForms(c)
watch(
  () => props.claim.subrogations,
  (list) => { for (const c of list || []) initCaseForms(c) },
  { deep: false },
)

function onKindChange() {
  if (proposalForm.kind === 'lump_sum') {
    proposalForm.rows = [{ due_date: proposalForm.rows[0]?.due_date || '2026-12-01', due_amount: proposalForm.total_amount }]
  } else if (proposalForm.rows.length < 2) {
    proposalForm.rows = [
      { due_date: '2026-12-01', due_amount: '10000.00' },
      { due_date: '2027-01-01', due_amount: '10000.00' },
    ]
  }
}
function addRow() {
  proposalForm.rows.push({ due_date: '2027-02-01', due_amount: '10000.00' })
}

async function call(fn) {
  try { await fn(); emit('changed') } catch (e) {
    emit('error', e.conflicts ? `${e.message}：${JSON.stringify(e.conflicts)}` : e.message)
  }
}
function openCase() {
  call(() => api.post(`/claims/${props.claim.id}/subrogations`, { third_party_name: openForm.third_party_name }))
}
function submitEvidence(caseId) {
  const f = ensure(evidenceForm, caseId, emptyEvidence)
  const body = {
    evidence_note: f.evidence_note,
    requested_amount: f.requested_amount,
    fee_claimed: f.fee_claimed,
  }
  if (f.insurer_paid_amount !== '') body.insurer_paid_amount = f.insurer_paid_amount
  call(() => api.post(`/subrogations/${caseId}/evidence`, body))
}
function confirmRetention(caseId) {
  call(() => api.post(`/subrogations/${caseId}/retention-confirm`, { customer_retention: retentionForm[caseId] }))
}
function submitProposal(caseId) {
  const rows = proposalForm.kind === 'lump_sum'
    ? [{ due_date: proposalForm.rows[0].due_date, due_amount: proposalForm.total_amount }]
    : proposalForm.rows.map((r) => ({ due_date: r.due_date, due_amount: r.due_amount }))
  call(() => api.post(`/subrogations/${caseId}/proposals`, {
    kind: proposalForm.kind,
    total_amount: proposalForm.total_amount,
    terms_note: proposalForm.terms_note,
    schedule: rows,
  }))
}
function sign(proposalId) { call(() => api.post(`/proposals/${proposalId}/sign`)) }
function reject(proposalId) { call(() => api.post(`/proposals/${proposalId}/reject`, { note: '当事人不接受该和解提案' })) }
function markOverdue(scheduleId) { call(() => api.post(`/schedule/${scheduleId}/overdue`)) }
function registerReceipt(caseId) {
  const f = ensure(receiptForm, caseId, () => ({ external_ref: '', amount: '', received_at: '', note: '' }))
  const receivedAt = f.received_at.length === 16 ? `${f.received_at}:00+00:00` : f.received_at
  call(() => api.post(`/subrogations/${caseId}/receipts`, {
    external_ref: f.external_ref, amount: f.amount, received_at: receivedAt, note: f.note,
  }))
}
function verifyReceipt(receiptId) { call(() => api.post(`/receipts/${receiptId}/verify`)) }
function settle(transferId, outcome) { call(() => api.post(`/transfers/${transferId}/settle`, { outcome })) }
function registerRefund(caseId) {
  const f = ensure(refundForm, caseId, () => ({ refund_amount: '', note: '' }))
  call(() => api.post(`/subrogations/${caseId}/refunds`, { refund_amount: f.refund_amount, note: f.note }))
}
function resolveAdjustment(adjId) {
  call(() => api.post(`/adjustments/${adjId}/resolve`, { resolution_note: adjResolveForm[adjId] || '双方协商一致调整' }))
}
function requestRelease(caseId) { call(() => api.post(`/subrogations/${caseId}/release`)) }
</script>
