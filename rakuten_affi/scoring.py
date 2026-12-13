"""「売れていて評価も高い」商品を選ぶスコアリング。

楽天アフィは料率が低め（2〜4%前後）なので、成約率（CVR）の高い商品＝
レビューが多く評価も高い“鉄板商品”を並べるのが最も効率がよい。
"""
from __future__ import annotations

import math
import re

from .api import Item

# ベイズ平均: レビューが少ない商品の高評価を割り引く
PRIOR_MEAN = 4.0
PRIOR_WEIGHT = 30


def bayes_rating(it: Item) -> float:
    n = it.review_count
    return (PRIOR_MEAN * PRIOR_WEIGHT + it.review_average * n) / (PRIOR_WEIGHT + n)


def score(it: Item) -> float:
    s = bayes_rating(it) * 20                      # 評価（最大100）
    s += math.log10(it.review_count + 1) * 15      # 売れ筋度（1万件で約60）
    s += 3 if it.postage_free else 0               # 送料無料はCVRが上がる
    s += min(it.point_rate, 10) * 0.5              # ポイント倍率
    return round(s, 2)


_NOISE = re.compile(r"【[^】]*】|\[[^\]]*\]|［[^］]*］|★|☆|◆|◇|■|□|●|○|※")


def short_name(name: str, limit: int = 60) -> str:
    """装飾だらけの楽天商品名を読みやすく短縮する。"""
    s = _NOISE.sub(" ", name)
    s = re.sub(r"\s+", " ", s).strip() or name
    return s if len(s) <= limit else s[:limit] + "…"


def dedupe(items: list[Item]) -> list[Item]:
    """同一ショップの似た商品・同一商品を除外して多様性を出す。"""
    seen_codes, seen_names, out = set(), set(), []
    for it in items:
        key = (it.shop_name, short_name(it.name, 20))
        if it.item_code in seen_codes or key in seen_names:
            continue
        seen_codes.add(it.item_code)
        seen_names.add(key)
        out.append(it)
    return out


def rank(items: list[Item], min_reviews: int = 0, top_n: int = 10) -> list[tuple[Item, float]]:
    pool = [it for it in dedupe(items) if it.review_count >= min_reviews and it.price > 0]
    scored = sorted(((it, score(it)) for it in pool), key=lambda x: x[1], reverse=True)
    return scored[:top_n]
