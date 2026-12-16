"""楽天ROOMの投稿下書き。

ROOMには公式の投稿手段がないので、人（またはブラウザ操作）が商品ページの「ROOMに投稿」から投稿する。
ここでは毎日のデータから「どれを・どのコレクションに・どんな文で」出すかの下書きを作る。

ルール
- ROOMのコメントは消えずに残るので、すぐ変わる値（価格・寄附額・「今だけ」）は書かない。
  レビューは「350件以上・★4.4台」のように切り下げて書く（後で減ったように見えない）。
- ふるさと納税の返礼品には「安い」「お得」などを書かない（寄附であって買い物ではない）。
- 投稿済みの商品は data/room_posted.json に記録し、二度出さない。
- 下書きの数字は投稿の直前に商品ページで確かめる（確かめる点を下書きに並べる）。
"""
from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path

from .earnings import epc, NORMAL_MAX_RATE
from .scoring import short_name

MAX_LEN = 500   # ROOMのコメントの上限
BANNED_DONATION = ("安い", "安く", "お得", "激安", "最安", "格安", "コスパ")


def item_key(url: str) -> str:
    """商品URLから「ショップ/商品番号」を取り出す（クエリやアフィリエイトの包みは外す）。"""
    m = re.search(r"item\.rakuten\.co\.jp(?:/|%2F)([\w\-]+)(?:/|%2F)([\w\-]+)", url or "", re.I)
    return f"{m.group(1)}/{m.group(2)}".lower() if m else ""


def load_posted(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("posted", [])


def posted_keys(posted: list[dict]) -> set[str]:
    return {p["key"] for p in posted if p.get("key")}


def reviews_text(n: int) -> str:
    """352 → 350件以上、2456 → 2,400件以上。100件未満はそのまま。"""
    if n < 100:
        return f"{n}件"
    step = 10 ** (len(str(n)) - 2)
    return f"{n // step * step:,}件以上"


def rating_text(avg: float) -> str:
    return f"★{math.floor(avg * 10) / 10:.1f}台" if avg else ""


def collection_name(niche: dict, today: date | None = None) -> str:
    """入れるコレクション。季節で入れ替えるもの（年末の駆け込み → 1月からは別）は room_collection_months で切り替える。"""
    months = niche.get("room_collection_months")
    if today and months and today.month not in months and niche.get("room_collection_else"):
        return niche["room_collection_else"]
    return niche.get("room_collection") or niche["title"].replace("ランキング", "").strip()


def is_donation(niche: dict) -> bool:
    return "ふるさと納税" in niche.get("category", "")


def check_text(text: str, donation: bool) -> list[str]:
    """投稿前に止めるべき問題。空なら投稿してよい。"""
    probs = []
    if len(text) > MAX_LEN:
        probs.append(f"{len(text)}文字（上限{MAX_LEN}）")
    if donation:
        probs += [f"返礼品に「{w}」" for w in BANNED_DONATION if w in text]
    if re.search(r"[\d,]+円", text):
        probs.append("価格・寄附額が入っている（変わるので書かない）")
    if "使ってみた" in text or "使ってます" in text:
        probs.append("使った経験の書き方（実際に使っていないなら書かない）")
    return probs


def comment(niche: dict, r) -> str:
    """下書きの本文。1行目は商品の要点、2行目は量、3行目は評判、4行目は選ぶときの注意。"""
    it = r.item
    donation = is_donation(niche)
    lines = [short_name(it.name, 34) + "。"]
    if r.unit:
        lines.append(f"{r.unit.amount_text()}なので、{r.unit.label}で比べやすいです。")
    rev = f"レビュー{reviews_text(it.review_count)}・{rating_text(it.review_average)}"
    lines.append(rev + ("・送料無料。" if it.postage_free and not donation else "。"))
    # 選ぶときの注意（値段の入ったもの・単価の行と重なるものは使わない）
    points = [q for q in niche.get("points") or []
              if "円" not in q and not (r.unit and ("単価" in q or "あたり" in q))]
    if points:
        tip = points[0].split("：")[-1].rstrip("。")
        lines.append(f"選ぶときは、{tip}。")
    kw = [t for t in niche["keyword"].split() if not t.isdigit() and t not in ("送料無料", "まとめ買い")][:2]
    tags = list(dict.fromkeys([*kw, *(niche.get("room_tags") or [])]))[:3]
    lines.append(" ".join("#" + t for t in tags))
    return "\n".join(lines)


def checklist(niche: dict, r) -> list[str]:
    donation = is_donation(niche)
    out = [f"ショップ名が「{r.item.shop_name}」か" if r.item.shop_name else "ショップ名",
           "寄附額（変わっていないか。本文には書かない）" if donation else "価格（本文には書かない）",
           f"レビュー件数・評価（{r.item.review_count:,}件・★{r.item.review_average:.2f}）"]
    if r.unit:
        out.append(f"内容量（{r.unit.amount_text()}）")
    if niche.get("season_months") and len(niche["season_months"]) < 12:
        out.append("届く日・申し込みの締め切り（季節もの）")
    if donation:
        out.append("配送時期の選択肢（年内に届くか）")
    return out


def pick(pages: list, today: date, posted: set[str], limit: int = 5) -> list[tuple]:
    """今日ROOMに出す候補 [(niche, RankedItem)]。
    季節のテーマを先に、各テーマの上位3位までから見込み報酬の高いものを選ぶ。1テーマ1件ずつ回してから2件目へ。"""
    def in_season(p):
        m = p.niche.get("season_months", [])
        return today.month in m and len(m) < 12

    def off_season(p):   # 時期が終わったテーマ（1月のおせちなど）は出さない
        m = p.niche.get("season_months")
        return bool(m) and today.month not in m

    pages = sorted([p for p in pages if p.ranked and not off_season(p)], key=lambda p: not in_season(p))
    per_page = []
    for p in pages:
        cands = [r for r in p.ranked[:3] if item_key(r.item.url) not in posted]
        cands.sort(key=lambda r: epc(r.item), reverse=True)
        per_page.append([(p.niche, r) for r in cands])
    out = []
    for k in range(3):
        for c in per_page:
            if len(c) > k and len(out) < limit:
                out.append(c[k])
    return out


def drafts(pages: list, today: date, posted: list[dict], limit: int = 5) -> list[str]:
    """Markdownの行。sns_drafts の楽天ROOMの節に入る。"""
    keys = posted_keys(posted)
    have = {p.get("collection") for p in posted}
    picks = pick(pages, today, keys, limit)
    out = ["■ 楽天ROOM（商品ページの「ROOMに投稿」から。朝・昼・夜に分けて）",
           f"# 投稿済み{sum(1 for x in posted if not x.get('deleted'))}件（削除済みも含め、商品を特定できた{len(keys)}件は候補から除外）。投稿したら data/room_posted.json に追記する",
           "# 数字は投稿の直前に商品ページで確かめる。価格・寄附額は本文に書かない", ""]
    if not picks:
        return out + ["（今日の候補はありません）", ""]
    for i, (n, r) in enumerate(picks, 1):
        text = comment(n, r)
        probs = check_text(text, is_donation(n))
        rate = f"・料率{r.item.affiliate_rate:.0f}%（アップ中）" if r.item.affiliate_rate > NORMAL_MAX_RATE else ""
        coll = collection_name(n, today)
        new = "（新しく作るコレクション）" if have and coll not in have else ""
        out += [f"【{i}】コレクション：{coll}{new}{rate}",
                f"商品：{r.item.url}",
                "コメント：", text,
                "確かめる点：" + "／".join(checklist(n, r))]
        if probs:
            out.append("⚠ 直す点：" + "／".join(probs))
        out.append("-" * 20)
    return out


def record(path: Path, url: str, collection: str, name: str = "", day: date | None = None) -> dict:
    """投稿したものを台帳に追記する。同じ商品が既にあれば追記しない。"""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"posted": []}
    key = item_key(url)
    if key and key in posted_keys(data["posted"]):
        return next(p for p in data["posted"] if p.get("key") == key)
    entry = {"date": (day or date.today()).isoformat(), "key": key, "collection": collection, "name": name}
    data["posted"].append(entry)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return entry


if __name__ == "__main__":   # 投稿したら：python -m rakuten_affi.room 商品URL "コレクション名" "商品名"
    import sys
    if len(sys.argv) < 3:
        sys.exit("使い方: python -m rakuten_affi.room 商品URL コレクション名 [商品名]")
    ledger = Path(__file__).resolve().parents[1] / "data" / "room_posted.json"
    e = record(ledger, sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
    print(f"記録しました: {e['key'] or '(商品を特定できず)'} → {e['collection']}")
