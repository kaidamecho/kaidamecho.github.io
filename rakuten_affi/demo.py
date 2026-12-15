"""APIキーなしで仕組みを試すためのダミーデータ（実在しない商品）。"""
from __future__ import annotations

import random
import urllib.parse
from datetime import date

from .api import Item


PALETTE = ["#f4d9c6", "#d7e8df", "#dfe3f1", "#f3e6c4", "#ecd9e6", "#d9e9ef"]


def _demo_image(slug: str, i: int) -> str:
    """オフラインでも表示できるダミー商品画像（SVGのdata URI）。"""
    bg = PALETTE[(sum(map(ord, slug)) + i) % len(PALETTE)]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300">'
           f'<rect width="300" height="300" fill="{bg}"/>'
           f'<rect x="85" y="70" width="130" height="160" rx="18" fill="#fff" opacity=".75"/>'
           f'<text x="150" y="165" font-size="44" text-anchor="middle" fill="#1e2a3a" font-family="sans-serif" font-weight="700">{i + 1}</text>'
           f'<text x="150" y="270" font-size="16" text-anchor="middle" fill="#1e2a3a" opacity=".6" font-family="sans-serif">DEMO</text></svg>')
    return "data:image/svg+xml;charset=utf-8," + urllib.parse.quote(svg)


def _demo_qty(unit: str | None, rnd: random.Random) -> str:
    if unit == "m":
        return f"{rnd.choice([25, 30, 50, 75, 100, 150])}m×{rnd.choice([4, 6, 12, 18])}ロール×{rnd.choice([1, 2, 4, 8])}袋"
    if unit == "L":
        return rnd.choice(["2L×6本", "2L×9本", "500ml×24本", "550ml×24本×2ケース"])
    if unit == "kg":
        return rnd.choice(["500g", "1kg", "1.5kg(500g×3)", "2kg", "5kg", "10kg(5kg×2袋)"])
    if unit == "枚":
        return f"{rnd.choice([44, 56, 64, 76])}枚×{rnd.choice([3, 4])}パック"
    if unit == "個":
        return f"{rnd.choice([10, 30])}個入×{rnd.choice([4, 8, 24])}袋"
    return ""


def demo_items(niche: dict, day: date, n: int = 20) -> list[Item]:
    rnd = random.Random(niche["slug"])          # 商品構成はニッチごとに固定
    day_rnd = random.Random(f"{niche['slug']}-{day.isoformat()}")  # 価格は日ごとに揺らす
    base = max(niche.get("min_price", 1000), 1000)
    rate_rnd = random.Random(niche["slug"] + "-rate")
    items = []
    for i in range(n):
        price0 = int(base * rnd.uniform(1.0, 3.0) / 10) * 10
        swing = day_rnd.uniform(-0.15, 0.08) if i % 4 == 0 else day_rnd.uniform(-0.02, 0.02)
        q = urllib.parse.quote(niche["keyword"])
        url = f"https://search.rakuten.co.jp/search/mall/{q}/"
        items.append(Item(
            item_code=f"demo:{niche['slug']}:{i}",
            name=f"【デモ】{niche['keyword']} サンプル商品{i + 1} {_demo_qty(niche.get('unit'), rnd)} 【送料無料】",
            price=int(price0 * (1 + swing) / 10) * 10,
            url=url, affiliate_url=url,
            image_url=_demo_image(niche["slug"], i),
            shop_name=f"デモショップ{rnd.randint(1, 8)}",
            review_average=round(rnd.uniform(3.6, 4.8), 2),
            review_count=int(rnd.expovariate(1 / 800)) + 5,
            point_rate=rnd.choice([1, 1, 1, 2, 5, 10]),
            postage_free=rnd.random() < 0.7,
            affiliate_rate=rate_rnd.choice([2.0, 3.0, 3.0, 4.0, 4.0, 4.0, 8.0, 12.0]),
        ))
    return items
