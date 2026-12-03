"""误判率估计、按可靠度合并初判与补差计算的纯函数。"""
import math
from decimal import Decimal


# 无仲裁样本时的先验:约 1/5 的误判率,强度相当于 5 个样本。
PRIOR_ERRORS = 1.0
PRIOR_SAMPLES = 5.0
RATE_FLOOR = 0.02
RATE_CEIL = 0.98


def misjudgment_rate(errors: int, samples: int) -> float:
    """平滑后的误判率。样本不足时回落到先验,并限制在 (0,1) 内保证权重有界。"""
    rate = (errors + PRIOR_ERRORS) / (samples + PRIOR_SAMPLES)
    return min(max(rate, RATE_FLOOR), RATE_CEIL)


def default_rate() -> float:
    return misjudgment_rate(0, 0)


def reliability(rate: float) -> float:
    """可靠度权重(对数几率)。误判率低于五成为正向采信,高于五成则反向采信。"""
    return math.log((1.0 - rate) / rate)


def merge_needs_recut(votes) -> bool:
    """按可靠度加权合并初判。votes 为 (是否退修, 权重)。平局与无票都视为通过。"""
    score = 0.0
    for is_recut, weight in votes:
        score += weight if is_recut else -weight
    return score > 0.0


def deduction_target(needs_recut: bool, fee: Decimal) -> Decimal:
    """最新判定对应的累计应扣额。"""
    return fee if needs_recut else Decimal("0")
