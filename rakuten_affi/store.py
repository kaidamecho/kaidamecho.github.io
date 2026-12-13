"""SQLiteで商品と日々の価格を記録する。価格推移・値下がり検知が他サイトとの差別化ポイント。"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .api import Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    item_code TEXT PRIMARY KEY,
    name TEXT, url TEXT, affiliate_url TEXT, image_url TEXT, shop_name TEXT,
    first_seen TEXT, last_seen TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    item_code TEXT, niche TEXT, day TEXT, price INTEGER,
    review_average REAL, review_count INTEGER, point_rate INTEGER,
    PRIMARY KEY (item_code, niche, day)
);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def save(self, niche: str, items: list[Item], day: date | None = None):
        d = (day or date.today()).isoformat()
        for it in items:
            self.db.execute(
                """INSERT INTO items VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(item_code) DO UPDATE SET name=excluded.name, url=excluded.url,
                   affiliate_url=excluded.affiliate_url, image_url=excluded.image_url,
                   shop_name=excluded.shop_name, last_seen=excluded.last_seen""",
                (it.item_code, it.name, it.url, it.affiliate_url, it.image_url,
                 it.shop_name, d, d))
            self.db.execute(
                "INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?,?)",
                (it.item_code, niche, d, it.price, it.review_average,
                 it.review_count, it.point_rate))
        self.db.commit()

    def price_stats(self, item_code: str, days: int = 30, today: date | None = None) -> dict:
        """過去N日（今日を除く）の最安・最高・平均と、記録日数を返す。"""
        t = today or date.today()
        since = (t - timedelta(days=days)).isoformat()
        row = self.db.execute(
            """SELECT MIN(price), MAX(price), AVG(price), COUNT(DISTINCT day)
               FROM snapshots WHERE item_code=? AND day>=? AND day<?""",
            (item_code, since, t.isoformat())).fetchone()
        return {"min": row[0], "max": row[1], "avg": row[2], "days": row[3] or 0}

    def history(self, item_code: str, days: int = 60) -> list[tuple[str, int]]:
        since = (date.today() - timedelta(days=days)).isoformat()
        return self.db.execute(
            """SELECT day, MIN(price) FROM snapshots WHERE item_code=? AND day>=?
               GROUP BY day ORDER BY day""", (item_code, since)).fetchall()

    def close(self):
        self.db.close()
