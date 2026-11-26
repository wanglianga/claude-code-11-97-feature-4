"""追偿核算引擎单元测试：累计净可分、半分进 1、权益截断（金额单位：分）。"""
import pytest

from app.services.recovery_calc import (
    cap_to_equity,
    cents_to_yuan,
    cumulative_split,
    yuan_to_cents,
)


def test_yuan_to_cents_exact():
    assert yuan_to_cents("26000") == 2_600_000
    assert yuan_to_cents("666.67") == 66667
    assert cents_to_yuan(2_600_000) == "26000.00"
    with pytest.raises(TypeError):
        yuan_to_cents(1.5)  # 禁止浮点输入


def test_task_lump_sum_26000_split_2_to_1():
    """题设：一次到账扣费后 26000 按 2:1 分配 → 17333.33 / 8666.67。"""
    ins, cus = cumulative_split(yuan_to_cents("26000"), yuan_to_cents("20000"), yuan_to_cents("10000"))
    assert cents_to_yuan(ins) == "17333.33"
    assert cents_to_yuan(cus) == "8666.67"
    assert ins + cus == yuan_to_cents("26000")


def test_task_installment_cumulative_28000():
    """题设：三期全到累计分配 28000 → 18666.67 / 9333.33。"""
    ins, cus = cumulative_split(yuan_to_cents("28000"), yuan_to_cents("20000"), yuan_to_cents("10000"))
    assert cents_to_yuan(ins) == "18666.67"
    assert cents_to_yuan(cus) == "9333.33"


def test_task_first_installment_net_8000():
    """题设：首期扣费后仅 8000 可分 → 5333.33 / 2666.67。"""
    ins, cus = cumulative_split(yuan_to_cents("8000"), yuan_to_cents("20000"), yuan_to_cents("10000"))
    assert cents_to_yuan(ins) == "5333.33"
    assert cents_to_yuan(cus) == "2666.67"


def test_task_cumulative_rounding_two_1000_receipts():
    """题设：两笔 1000 元核实回款，累计法避免多次舍入改变最终权益。"""
    i1, c1 = cumulative_split(yuan_to_cents("1000"), yuan_to_cents("20000"), yuan_to_cents("10000"))
    i2, c2 = cumulative_split(yuan_to_cents("2000"), yuan_to_cents("20000"), yuan_to_cents("10000"))
    assert cents_to_yuan(i1) == "666.67"
    assert cents_to_yuan(c1) == "333.33"
    assert cents_to_yuan(i2) == "1333.33"
    assert cents_to_yuan(c2) == "666.67"
    # 第二笔增量
    assert cents_to_yuan(i2 - i1) == "666.66"
    assert cents_to_yuan(c2 - c1) == "333.34"


def test_half_cent_always_goes_to_insurer():
    """非负半分进 1 给保险方：1 元按 2:1，保险方得 0.67（0.666… 进位）。"""
    ins, cus = cumulative_split(100, yuan_to_cents("20000"), yuan_to_cents("10000"))
    assert ins == 67 and cus == 33


def test_cap_to_equity_reassigns_shortfall():
    """一方权益触顶后，额度让给另一方，总和不变。"""
    ins, cus = cap_to_equity(900, 100, 1000, insurer_cap=800, customer_cap=500)
    assert ins == 800 and cus == 200
