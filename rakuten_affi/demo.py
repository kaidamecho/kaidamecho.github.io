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


def demo_items(niche: dict, day: date, n: int = 20) -> list[Item]:
    rnd = random.Random(niche["slug"])          # 商品構成はニッチごとに固定
    day_rnd = random.Random(f"{niche['slug']}-{day.isoformat()}")  # 価格は日ごとに揺らす
    base = max(niche.get("min_price", 1000), 1000)
    items = []
    for i in range(n):
        price0 = int(base * rnd.uniform(1.0, 3.0) / 10) * 10
        swing = day_rnd.uniform(-0.15, 0.08) if i % 4 == 0 else day_rnd.uniform(-0.02, 0.02)
        q = urllib.parse.quote(niche["keyword"])
        url = f"https://search.rakuten.co.jp/search/mall/{q}/"
        items.append(Item(
            item_code=f"demo:{niche['slug']}:{i}",
            name=f"【デモ】{niche['keyword']} サンプル商品{i + 1} 【送料無料】★ポイント",
            price=int(price0 * (1 + swing) / 10) * 10,
            url=url, affiliate_url=url,
            image_url=_demo_image(niche["slug"], i),
            shop_name=f"デモショップ{rnd.randint(1, 8)}",
            review_average=round(rnd.uniform(3.6, 4.8), 2),
            review_count=int(rnd.expovariate(1 / 800)) + 5,
            point_rate=rnd.choice([1, 1, 1, 2, 5, 10]),
            postage_free=rnd.random() < 0.7,
        ))
    return items
