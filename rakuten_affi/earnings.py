"""稼ぎの手がかり（見込み報酬・料率アップ）を計算する。

楽天アフィの通常料率はジャンル別に2〜4%。ショップが期間限定で料率を上げることがあり
（最大20%）、2027年1月からは商品別の高料率「オファー」も始まる予定と報じられている。
楽天APIは商品ごとの affiliateRate を返すので、毎日記録して「今どれを紹介すると得か」を出す。

ルール：サイトのランキング順位には使わない（「順位は広告費で決めない」と書いているため）。
使うのは、SNSでどの値下がり商品を紹介するか、どのテーマに力を入れるかの判断だけ。
"""
from __future__ import annotations

import math
from statistics import median

NORMAL_MAX_RATE = 4.0     # 通常料率の上限（これを超えたら料率アップ中とみなす）
DEFAULT_RATE = 3.0        # APIが料率を返さなかった時の仮の値
BASE_CVR = 0.05           # 楽天に移ってから24時間以内に買う割合の仮置き（実績CSVが入ったら見直す）


def rate(item) -> float:
    return item.affiliate_rate or DEFAULT_RATE


def cvr(item) -> float:
    """買われやすさの目安。評価・レビュー数・送料無料で上下させる（あくまで比較用の推定）。"""
    n = item.review_count
    bayes = (4.0 * 30 + item.review_average * n) / (30 + n)
    c = BASE_CVR * (bayes / 4.3) * (1 + 0.05 * math.log10(n + 1))
    return c * (1.1 if item.postage_free else 1.0)


def epc(item) -> float:
    """1クリックあたりの見込み報酬（円）＝ 価格 × 料率 × 買われやすさ。"""
    return item.price * rate(item) / 100 * cvr(item)


def promo_sort(deals: list) -> list:
    """値下がり商品 [(niche, RankedItem)] を見込み報酬の高い順に並べる。"""
    return sorted(deals, key=lambda d: epc(d[1].item), reverse=True)


def theme_signals(pages: list, deals: list) -> dict:
    themes = []
    for p in pages:
        items = [r.item for r in p.ranked]
        if not items:
            continue
        rates = [i.affiliate_rate for i in items if i.affiliate_rate]
        ups = [(k, r) for k, r in enumerate(p.ranked, 1) if r.item.affiliate_rate > NORMAL_MAX_RATE]
        themes.append({
            "slug": p.niche["slug"], "title": p.niche["title"], "category": p.niche.get("category", ""),
            "season": p.niche.get("season", []), "items": len(items),
            "median_price": int(median(i.price for i in items)),
            "median_rate": median(rates) if rates else None,
            "max_rate": max(rates) if rates else None,
            "epc_100": round(median(epc(i) for i in items) * 100),   # 100クリックあたりの見込み報酬（円）
            "has_unit": bool(p.niche.get("unit")),
            "unit_coverage": round(len(p.unit_items) / len(items), 2),
            "deals": sum(1 for _, r in deals if any(r is x for x in p.ranked)),
            "rate_up": [{"rank": k, "name": r.item.name[:60], "rate": r.item.affiliate_rate,
                         "price": r.item.price, "url": r.item.url} for k, r in ups],
        })
    return {"themes": themes,
            "promo": [{"slug": n["slug"], "name": r.item.name[:60], "price": r.item.price,
                       "rate": r.item.affiliate_rate, "epc": round(epc(r.item), 1), "url": r.item.url}
                      for n, r in promo_sort(deals)[:10]]}
