"""追偿分配核算引擎（纯函数，金额单位均为“分”整数）。

题设随案追偿协议：
- 先从回款中偿付有凭证的追偿费用，剩余款才在保险公司与客户之间分配；
- 分配比例 = 保险公司已付赔款权益 : 客户确认的自留损失（例中 20000:10000 = 2:1）；
- 按“合同累计净可分金额”乘比例计算到分，非负半分进 1 给保险方，客户取剩余差，
  再减已分配累计数得到本笔增量——避免多次逐笔舍入改变最终权益；
- 两方各不得超过自身未收回权益。
"""
from __future__ import annotations

from decimal import Decimal

CENT = 100


def yuan_to_cents(amount) -> int:
    """Decimal/字符串元金额 → 分（精确，拒绝浮点输入带来的误差）。"""
    if isinstance(amount, float):
        raise TypeError("金额必须以 Decimal 或字符串传入，禁止 float")
    d = Decimal(str(amount)).quantize(Decimal("0.01"))
    if d < 0:
        raise ValueError("金额不能为负")
    return int(d * CENT)


def cents_to_yuan(cents: int) -> str:
    return f"{cents / CENT:.2f}"


def cumulative_insurer_share(
    net_cents: int, insurer_equity_cents: int, customer_equity_cents: int
) -> int:
    """累计净可分金额下，保险方应得的累计数（半分进 1 给保险方）。

    通用比例 insurer_equity : customer_equity；题设 2:1 时即 net*2/3。
    整数实现 floor(raw + 0.5)：floor(net*ins/total + 1/2) = (2*net*ins + total) // (2*total)。
    """
    total_equity = insurer_equity_cents + customer_equity_cents
    if total_equity <= 0:
        return 0
    return (2 * net_cents * insurer_equity_cents + total_equity) // (2 * total_equity)


def cumulative_split(
    net_cents: int, insurer_equity_cents: int, customer_equity_cents: int
) -> tuple[int, int]:
    """返回 (保险方累计应分, 客户累计应分)，客户取剩余差，两者之和恒等于 net。"""
    insurer = cumulative_insurer_share(net_cents, insurer_equity_cents, customer_equity_cents)
    insurer = max(0, min(insurer, net_cents))
    return insurer, net_cents - insurer


def cap_to_equity(
    target_insurer: int,
    target_customer: int,
    net_cumulative: int,
    insurer_cap: int,
    customer_cap: int,
) -> tuple[int, int]:
    """把累计目标值截断到各自未收回权益内；一方被截断时把额度让给另一方。

    前提：net_cumulative ≤ insurer_cap + customer_cap（调用方先拦截超额回款）。
    """
    insurer = min(target_insurer, insurer_cap)
    customer = min(target_customer, customer_cap)
    shortfall = net_cumulative - insurer - customer
    if shortfall > 0:
        if insurer == insurer_cap and customer < customer_cap:
            customer = min(customer_cap, customer + shortfall)
        elif customer == customer_cap and insurer < insurer_cap:
            insurer = min(insurer_cap, insurer + shortfall)
    return insurer, customer
