"""静的サイト（HTML）生成。GitHub Pages / Cloudflare Pages にそのまま置ける。"""
from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from statistics import median

from .api import Item
from .scoring import bayes_rating, short_name
from .unitprice import UNITS, UnitPrice, unit_price
from .earnings import promo_sort

e = html.escape
LINK_ATTR = 'target="_blank" rel="nofollow sponsored noopener"'


@dataclass
class RankedItem:
    item: Item
    score: float
    stats: dict          # 過去価格の統計
    history: list        # [(day, price)]
    unit: UnitPrice | None = None   # 1単位あたりの値段（商品名から計算。読めなければ None）

    @property
    def drop_rate(self) -> float:
        base = self.stats.get("avg")
        if not base or self.stats.get("days", 0) < 3:
            return 0.0
        return max(0.0, 1 - self.item.price / base)

    @property
    def is_lowest(self) -> bool:
        m = self.stats.get("min")
        return bool(m) and self.stats.get("days", 0) >= 3 and self.item.price <= m


@dataclass
class NichePage:
    niche: dict
    ranked: list[RankedItem]

    def __post_init__(self):
        for r in self.ranked:
            r.unit = unit_price(r.item.name, r.item.price, self.niche.get("unit"))

    @property
    def unit_items(self) -> list[RankedItem]:
        return sorted((r for r in self.ranked if r.unit), key=lambda r: r.unit.price)

    @property
    def unit_label(self) -> str:
        u = self.niche.get("unit")
        if not u:
            return ""
        return ("寄附額" if "ふるさと納税" in self.niche.get("category", "") else "") + UNITS[u]["label"]


def utext(r: RankedItem, np: NichePage, amount: bool = True) -> str:
    """「1mあたり 約1.71円（計600m）」。ふるさと納税は寄附額での単価と分かるようにする。"""
    if not r.unit:
        return ""
    t = r.unit.text()
    if "ふるさと納税" in np.niche.get("category", ""):
        t = "寄附額" + t
    return t + (f"（{r.unit.amount_text()}）" if amount else "")


def _median(xs):
    s = sorted(xs)
    return s[len(s) // 2] if s else 0


def analyze(ranked: list[RankedItem], donation: bool = False) -> dict:
    """データから「結論（3択）」「こんな人におすすめ」「気になる点」を作る。
    メリットだけでなくデメリットも示す（両面提示）ことで信頼性を上げる。"""
    if not ranked:
        return {"picks": [], "who": {}, "cons": {}}
    prices = [r.item.price for r in ranked]
    revs = [r.item.review_count for r in ranked]
    avgs = [r.item.review_average for r in ranked]
    mp, mr, ma = _median(prices), _median(revs), _median(avgs)
    cheapest = min(ranked, key=lambda r: r.item.price)
    best_rated = max(ranked, key=lambda r: bayes_rating(r.item))
    most_rev = max(ranked, key=lambda r: r.item.review_count)

    picks = [("迷ったらこれ（総合1位）", ranked[0])]
    units = sorted((r for r in ranked if r.unit), key=lambda r: r.unit.price)
    unit_prices = [r.unit.price for r in units]
    if len(units) >= 2 and units[0] is not ranked[0]:
        picks.append((f"寄附額{units[0].unit.label}が低いのは" if donation else f"{units[0].unit.label}で安いのは", units[0]))
    elif cheapest is not ranked[0]:
        picks.append(("寄附額を抑えたいなら" if donation else "安さ重視なら", cheapest))
    if best_rated not in [p[1] for p in picks]:
        picks.append(("評価重視なら", best_rated))
    elif most_rev not in [p[1] for p in picks]:
        picks.append(("定番を選ぶなら", most_rev))

    who, cons = {}, {}
    for r in ranked:
        it, w, c = r.item, [], []
        if it.price <= sorted(prices)[max(0, len(prices) // 3 - 1)]:
            w.append("できるだけ安く買いたい人")
        if bayes_rating(it) >= sorted((bayes_rating(x.item) for x in ranked), reverse=True)[min(2, len(ranked) - 1)]:
            w.append("失敗したくない人（評価が上位）")
        if it.review_count >= mr * 2:
            w.append("みんなが選んでいる定番を買いたい人")
        if r.unit and len(unit_prices) >= 3 and r.unit.price <= unit_prices[max(0, len(unit_prices) // 3 - 1)]:
            w.append(f"寄附額あたりの量で選びたい人（{r.unit.label}が低い）" if donation else f"{r.unit.label}の値段で選びたい人（単価が安い）")
        if it.point_rate >= 5:
            w.append("ポイントを重視する人")
        if r.is_lowest or r.drop_rate >= 0.05:
            w.append("寄附額が過去30日で低い水準" if donation else "今が買い時（過去30日で安い水準）")
        if not w:
            w.append("上位の中でバランスの良いものを選びたい人")

        if not it.postage_free:
            c.append("送料が別にかかる場合がある")
        if it.review_count < max(30, mr * 0.3):
            c.append("レビュー件数がやや少なめ")
        if it.review_average < ma - 0.15:
            c.append("評価は他の上位商品よりやや低め")
        if r.unit and len(unit_prices) >= 3 and r.unit.price > _median(unit_prices) * 1.3:
            c.append(f"{r.unit.label}で比べると上位の中では割高")
        elif it.price > mp * 1.3:
            c.append("上位の中では価格が高め")
        hist = [p for _, p in r.history]
        if len(hist) >= 3 and max(hist) > min(hist) * 1.15:
            c.append("寄附額の変動が大きい（申し込み前に確認を）" if donation else "価格の変動が大きい（安い日を狙うのがおすすめ）")
        if not c:
            c.append("データ上の目立った弱点はなし。内容量・発送時期は商品ページで確認を")
        who[id(r)], cons[id(r)] = w, c
    return {"picks": picks, "who": who, "cons": cons}


# Shared stylesheet and progressive enhancement are shipped with the generator.
ASSETS = Path(__file__).resolve().parent
PHOTO_ASSETS = ASSETS / "photos"


def _upnum(p: float) -> str:
    return f"{p:.2f}" if p < 10 else (f"{p:.1f}" if p < 100 else f"{p:,.0f}")


def yen(n) -> str:
    return f"{int(n):,}円"


def stars(avg: float) -> str:
    full = int(round(avg))
    return f'<span class="stars" aria-hidden="true">{"★" * full}{"☆" * (5 - full)}</span>'


def rk(i: int) -> str:
    return f'<span class="rk {"r%d" % i if i <= 3 else ""}">{i}</span>'


def sparkline(history: list, w: int = 120, h: int = 30) -> str:
    if len(history) < 2:
        return ""
    prices = [p for _, p in history]
    lo, hi = min(prices), max(prices)
    span = (hi - lo) or 1
    step = w / (len(prices) - 1)
    pts = [(i * step, h - 4 - (p - lo) / span * (h - 8)) for i, p in enumerate(prices)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    lx, ly = pts[-1]
    return (f'<div class="spark"><svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="価格推移">'
            f'<polyline fill="none" stroke="#1a7f5a" stroke-width="1.6" stroke-linejoin="round" points="{line}"/>'
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="2.5" fill="#1a7f5a"/></svg>'
            f'<span>直近{len(prices)}日の価格<br>最安 <span class="num">{yen(lo)}</span>／最高 <span class="num">{yen(hi)}</span></span></div>')


def active_events(events: list[dict], now: datetime) -> list[str]:
    msgs = []
    for ev in events:
        try:
            s = datetime.strptime(ev["start"], "%Y-%m-%d %H:%M")
            t = datetime.strptime(ev["end"], "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        if s <= now <= t:
            msgs.append(f"開催中：{ev['name']}（{t.month}/{t.day} {t:%H:%M}まで）")
        elif 0 <= (s - now).days <= 7:
            msgs.append(f"まもなく：{ev['name']}（{s.month}/{s.day} {s:%H:%M}〜）")
    if now.day % 5 == 0:
        msgs.append("今日は5と0のつく日：楽天カード利用でポイントアップ（要エントリー）")
    return msgs


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items() if v is not None}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def jsonld(obj) -> str:
    return ('<script type="application/ld+json">'
            + json.dumps(_clean(obj), ensure_ascii=False).replace("</", "<\\/") + "</script>")


class SiteBuilder:
    def __init__(self, cfg: dict, out_dir: Path, today: date, demo: bool = False):
        self.cfg = cfg
        self.demo = demo
        self.site = cfg["site"]
        self.base = self.site["base_url"].rstrip("/")
        self.out = out_dir
        self.today = today
        self.now = datetime.combine(today, datetime.now().time())
        self.pages: list[str] = []
        self.photo_credits = json.loads((PHOTO_ASSETS / 'credits.json').read_text(encoding='utf-8'))

    @property
    def dstr(self) -> str:
        return f"{self.today.year}年{self.today.month}月{self.today.day}日"

    def author_ld(self) -> dict:
        return {"@type": "Person", "name": self.site.get("author") or self.site["name"], "url": f"{self.base}/about.html"}

    def product_image(self, item) -> str:
        """Only display a product image URL supplied alongside the same real listing."""
        url = item.image_url or ''
        return url if not self.demo and not item.item_code.startswith('demo:') and url.startswith('https://') else ''

    def representative(self, page: NichePage):
        """Prefer the highest-ranked listing that actually has a product image."""
        return next(((i,r.item) for i,r in enumerate(page.ranked,1) if self.product_image(r.item)), (None,None))

    def category_photo(self, page: NichePage) -> str:
        rank, item = self.representative(page)
        if item is None:
            return ''
        return (f'<figure class="category-photo"><a href="#item{rank}" aria-label="総合{rank}位の商品詳細">'
                f'<img src="{e(self.product_image(item))}" alt="{e(item.name)}" width="270" height="270" decoding="async"></a>'
                f'<figcaption>楽天市場の掲載商品（総合{rank}位）<br>{e(short_name(item.name, 68))}</figcaption></figure>')

    # ---------- 共通レイアウト ----------
    def layout(self, title: str, body: str, desc: str = "", path: str = "", ld: list | None = None) -> str:
        name = self.site["name"]
        mark = self.site.get("logo_char") or name[:1]
        canonical = f"{self.base}/{path}"
        notes = active_events(self.cfg.get("sale_events", []), self.now)
        notice = "".join(f'<div class="notice"><b>お知らせ</b>{e(m)}</div>' for m in notes)
        md = path.replace(".html", ".md") if path and path not in ("about.html",) else ""
        alt = f'<link rel="alternate" type="text/markdown" href="{e(md)}">' if md else ""
        lds = "".join(jsonld(x) for x in (ld or []))
        robots = '<meta name="robots" content="noindex,nofollow">' if self.demo else ''
        comparison = '<section class="comparison-head">' in body
        if comparison:
            body = body.replace('<nav class="section-links"', notice + '<nav class="section-links"', 1)
            notice = ''
        elif self.demo and path in ('index.html', 'about.html'):
            notice = '<p class="demo-note">デモ表示：架空の商品・価格・レビューを使用しています。</p>' + notice
        nav_items = [('index.html', '商品比較一覧'), ('deals.html', '今日の値下がり'), ('about.html', 'このサイトについて')]
        nav = ''.join(f'<a href="{rel}"' + (' aria-current="page"' if rel == path else '') + f'>{label}</a>' for rel, label in nav_items)
        return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{robots}
<title>{e(title)}｜{e(name)}</title>
<meta name="description" content="{e(desc or self.site['description'])}">
<link rel="canonical" href="{e(canonical)}">{alt}
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc or self.site['description'])}">
<meta property="og:type" content="article"><meta property="og:site_name" content="{e(name)}"><meta property="og:url" content="{e(canonical)}">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="style.css">
{lds}
</head><body>
<a class="skip" href="#main">本文へ移動</a>
<header class="site-h"><div class="wrap">
<a class="logo" href="index.html"><span class="logo-mark">{e(mark)}</span>{e(name)}<small>楽天市場の価格比較</small></a>
<a class="header-note" href="about.html">データの出典・広告方針</a>
</div><nav class="head-nav" aria-label="サイトメニュー"><div class="wrap">{nav}</div></nav></header>
<main class="wrap" id="main">
{notice}
{body}
</main>
<footer class="site-f"><div class="wrap">
<div>© {self.today.year} {e(name)}　<a href="about.html">運営者情報・広告ポリシー</a>　<a href="llms.txt">llms.txt</a></div>
<div>当サイトは楽天アフィリエイトを利用しています。</div>
</div></footer>
</body></html>"""

    def write(self, rel: str, content: str):
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        if rel.endswith(".html"):
            self.pages.append(rel)

    def disclose(self) -> str:
        demo = ('<div class="demo-note">デモ表示：商品・価格・レビューは架空。楽天へのリンクは検索結果に移動します。</div>' if self.demo else '')
        return ('<p class="disclose"><strong>広告</strong>掲載リンクには広告が含まれ、購入により運営者に報酬が発生する場合があります。順位は広告費に左右されません。</p>' + demo)

    def answer_text(self, np: NichePage, an: dict) -> str:
        """LLM・検索エンジンがそのまま引用できる「答え」の文章。"""
        n = np.niche
        parts = []
        for label, r in an["picks"]:
            it = r.item
            ut = f"、{utext(r, np, amount=False)}" if r.unit else ""
            parts.append(f"{label.replace('（総合1位）', '')}「{short_name(it.name, 40)}」"
                         f"（{yen(it.price)}{ut}、評価{it.review_average:.2f}、レビュー{it.review_count:,}件）")
        donation = "ふるさと納税" in n.get("category", "")
        how = ("レビュー件数・評価・寄附額の推移" + ("・1単位あたりの寄附額" if np.unit_items else "")) if donation else \
              ("レビュー件数・評価・価格推移" + ("・1単位あたりの値段" if np.unit_items else ""))
        return (f"{self.dstr}時点で、楽天市場の「{n['keyword']}」を{how}で比較した結果、"
                + "、".join(parts) + "です。")

    # ---------- 個別ランキング記事 ----------
    def niche_page(self, np: NichePage, pages: list[NichePage]) -> str:
        n = np.niche
        title = f"{n['title']}｜おすすめTOP{len(np.ranked)}【{self.today.year}年{self.today.month}月】"
        an = analyze(np.ranked, "ふるさと納税" in np.niche.get("category", ""))
        pos = {id(r): i for i, r in enumerate(np.ranked, 1)}

        rows, cards = [], []
        has_unit = bool(np.unit_items)
        unit_best = np.unit_items[0] if has_unit else None
        cheapest = min(np.ranked, key=lambda r: r.item.price)
        donation = "ふるさと納税" in n.get("category", "")
        price_label = "寄附額" if donation else "価格"
        cta = "楽天で検索" if self.demo else "楽天で確認"
        rank_count = len(np.ranked)

        def display_name(r):
            raw_name = r.item.name
            if self.demo and "サンプル商品" in raw_name:
                return ("サンプル商品" + raw_name.split("サンプル商品", 1)[1]).replace(" 【送料無料】", "").strip()
            return raw_name

        def product_photo(r):
            url = self.product_image(r.item)
            if not url:
                return '<span class="no-photo" aria-label="商品画像なし">画像<br>なし</span>'
            return f'<img class="product-photo" src="{e(url)}" alt="" width="62" height="70" loading="lazy">'

        def price_html(price):
            return f'<span class="price-value num">{price:,}<span class="currency">円</span></span>'

        for i, r in enumerate(np.ranked, 1):
            it = r.item
            name = display_name(r)
            signals = []
            if it.postage_free:
                signals.append(("", "送料無料"))
            else:
                signals.append(("", "送料要確認"))
            if r.is_lowest:
                signals.append((" signal-low", "30日最安"))
            elif r.drop_rate >= 0.05:
                signals.append((" signal-low", f"30日平均より{r.drop_rate:.0%}{'低い' if donation else '安い'}"))
            if it.point_rate > 1:
                signals.append(("", f"ポイント{it.point_rate}倍"))
            signal_markup = "".join(f'<span class="signal{cl}">{e(label)}</span>' for cl, label in signals)
            unit_cell = ""
            if has_unit:
                unit_content = (f'<span class="unit-value num">約{_upnum(r.unit.price)}円</span>'
                                f'<span class="unit-amount">{e(r.unit.amount_text())}</span>'
                                + ('<span class="min-mark">単価最安</span>' if r is unit_best else '')) if r.unit else '<span class="muted">算出不可</span>'
                unit_cell = f'<td class="unit-cell" role="cell"><span class="cell-label">{e(np.unit_label)}</span>{unit_content}</td>'
            link_label = f'{name}（楽天市場の{"検索結果" if self.demo else "商品ページ"}・新しいタブ）'
            action = f'<a class="btn" href="{e(it.affiliate_url)}" {LINK_ATTR} aria-label="{e(link_label)}">{cta}</a>'
            marker = ('<span class="min-mark">掲載最安</span>' if r is cheapest else '')
            rank_display = f'<span class="rank-number{" first" if i == 1 else ""}" aria-label="総合{i}位">{i}</span>'
            rows.append(f'''
<tr role="row" data-rank="{i}" data-price="{it.price}" data-unit="{r.unit.price if r.unit else ''}" data-rating="{it.review_average}" data-reviews="{it.review_count}">
 <th scope="row" role="rowheader">{rank_display}</th>
 <td class="product-cell" role="cell"><div class="product-main">{product_photo(r)}<div><a class="product-name" href="#item{i}">{e(name)}</a><span class="product-shop">{e(it.shop_name)}</span><div class="signals">{signal_markup}</div></div></div></td>
 <td class="price-cell" role="cell"><span class="cell-label">{price_label}</span>{price_html(it.price)}{marker}</td>
 {unit_cell}
 <td class="review-cell" role="cell"><span class="review-value num"><span class="star" aria-hidden="true">★</span> <span class="sr-only">評価 </span>{it.review_average:.2f}</span><span class="review-count num">{it.review_count:,}件</span></td>
 <td class="action-cell" role="cell">{action}</td>
</tr>''')
            # Keep the numerical detail and chart without inventing a product experience.
            unit_detail = (f'<dt>{e(np.unit_label)}</dt><dd>{e(utext(r, np))}（商品名から算出）</dd>' if r.unit else '')
            history = sparkline(r.history) or '<span class="meta">価格推移は記録が2日以上になってから掲載</span>'
            cards.append(f'''
<article class="item" id="item{i}" aria-labelledby="item{i}-title">
 <h3 class="item-name" id="item{i}-title">{rank_display}<span>{e(name)}</span></h3>
 <div class="item-overview">{history}{action}</div>
 <details class="item-details"><summary>価格・評価・集計スコアの詳細</summary>
   <dl class="kv"><dt>ショップ</dt><dd>{e(it.shop_name)}</dd><dt>{price_label}</dt><dd>{yen(it.price)}</dd>{unit_detail}<dt>評価</dt><dd>{it.review_average:.2f}（{it.review_count:,}件）</dd><dt>集計スコア</dt><dd>{r.score:.1f}</dd><dt>送料・ポイント</dt><dd>{e(' ／ '.join(v for _, v in signals))}</dd></dl>
   <span class="note-title">データ上の確認事項</span><ul>{''.join(f'<li>{e(x)}</li>' for x in an['cons'][id(r)])}</ul>
 </details>
</article>''')

        author = self.site.get("author") or "運営者"
        pts = n.get("points", [])
        points_html = ("<ul class=\"points\">" + "".join(f"<li>{e(p)}</li>" for p in pts) + "</ul>") if pts else ""
        memo = f'<p class="memo">{e(n["comment"])}</p>' if n.get("comment") else ""
        low = "低い" if donation else "安い"
        ufaq = []
        if np.unit_items:
            b = np.unit_items[0]
            ufaq = [[f"{np.unit_label}で一番{low}のは？",
                     f"{self.dstr}時点では「{short_name(b.item.name, 40)}」が{utext(b, np)}で最も{low}、"
                     f"レビューは{b.item.review_count:,}件・評価{b.item.review_average:.2f}です。"
                     + ("寄附額や内容は変わることがあるため、申し込み前に商品ページで確認してください。" if donation
                        else "値段は毎日変わるため、購入前に商品ページで確認してください。")]]
        faq = [*ufaq, *n.get("faq", []),
               ["ランキングはどうやって決めている？",
                f"楽天市場で「{n['keyword']}」を検索し、レビュー{n.get('min_reviews', 0)}件以上の商品を、レビュー件数（売れ筋度）・件数で補正した平均評価・送料無料・ポイント倍率で点数化しています。広告費で順位は変わりません。"],
               (["申し込むタイミングは？",
                 "その年の控除の対象になるのは12月31日までの寄附です。年末は申し込みが集中し、発送も遅れやすいので早めが安心です。"
                 "なお、2025年10月からポータルサイトによるふるさと納税へのポイント付与はなくなりました（カード決済のポイントは別）。"]
                if donation else
                ["一番安く買うタイミングは？",
                 "楽天は「お買い物マラソン」「スーパーSALE」「5と0のつく日」にポイント倍率が上がる場合があります。最新の開催・適用条件は楽天市場で確認してください。"])]
        faq_html = "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in faq)
        drops = sum(1 for r in np.ranked if r.is_lowest or r.drop_rate >= 0.05)
        related = [q for q in pages if q is not np and q.niche["category"] == n["category"]]
        related += [q for q in pages if q is not np and q not in related]
        answer = self.answer_text(np, an)
        unit_html = ""
        compare_html = ""
        other = next((q for q in pages if q.niche["slug"] == n.get("compare_with")), None)
        if donation and np.unit_items and other and other.unit_items and other.niche.get("unit") == n.get("unit"):
            ul = UNITS[n["unit"]]["label"]
            mine = median(r.unit.price for r in np.unit_items)
            buy = median(r.unit.price for r in other.unit_items)
            compare_html = (f'<h2 id="compare-buy">楽天で買う場合と比べる</h2>'
                            f'<div class="unit-scroll" role="region" aria-labelledby="compare-buy" tabindex="0"><table class="unit-table"><thead><tr>'
                            f'<th scope="col"></th><th scope="col">{e(ul)}（中央値）</th><th scope="col">最も低い</th><th scope="col">件数</th></tr></thead><tbody>'
                            f'<tr><th scope="row">この返礼品（寄附額）</th><td class="num">約{_upnum(mine)}円</td><td class="num">約{_upnum(np.unit_items[0].unit.price)}円</td><td class="num">{len(np.unit_items)}</td></tr>'
                            f'<tr><th scope="row"><a href="{e(other.niche["slug"])}.html">楽天で買う場合（価格）</a></th><td class="num">約{_upnum(buy)}円</td><td class="num">約{_upnum(other.unit_items[0].unit.price)}円</td><td class="num">{len(other.unit_items)}</td></tr>'
                            f'</tbody></table></div>'
                            f'<p class="meta">量の目安として並べています。寄附額は商品の代金ではなく、自己負担額や控除の上限は収入・家族構成などで変わります。'
                            f'寄附の前に、各ポータルサイトの控除上限シミュレーションで確認してください。</p>')
        unit_link = ""
        if has_unit:
            urows = "".join(
                f'<tr><th scope="row" class="num">{k}</th><td><a class="n" href="#item{pos[id(r)]}">{e(display_name(r))}</a></td>'
                f'<td class="num">約{_upnum(r.unit.price)}円</td><td class="num">{e(r.unit.amount_text())}</td>'
                f'<td class="num">{yen(r.item.price)}</td><td class="num">{r.item.review_count:,}件</td></tr>'
                for k, r in enumerate(np.unit_items[:5], 1))
            unit_html = (f'<h2 id="unit-ranking">{e(np.unit_label)}が{low}順</h2>'
                         f'<p class="meta">商品名から総量を推定した掲載商品の上位{min(5,len(np.unit_items))}件。内容量や仕様が異なる場合があるため、商品ページでご確認ください。</p>'
                         f'<div class="unit-scroll" role="region" aria-labelledby="unit-ranking" tabindex="0"><table class="unit-table"><thead><tr><th scope="col">順</th><th scope="col">商品</th><th scope="col">{e(np.unit_label)}</th><th scope="col">量</th><th scope="col">{price_label}</th><th scope="col">レビュー</th></tr></thead>'
                         f'<tbody>{urows}</tbody></table></div>')
            unit_link = f'<a href="#unit-ranking">{e(np.unit_label)}の上位</a>'
        unit_summary = (f'<span>{e(np.unit_label)}の最安 <b>約{_upnum(unit_best.unit.price)}円</b></span>'
                        f'<span class="typical-value">掲載単価の中央値 <b>約{_upnum(median(r.unit.price for r in np.unit_items))}円</b></span>') if unit_best else ''
        unit_col = '<col class="unit-col">' if has_unit else ''
        unit_th = f'<th scope="col" role="columnheader">{e(np.unit_label)}<br><span class="muted">商品名から算出</span></th>' if has_unit else ''
        unit_option = f'<option value="unit">{e(np.unit_label)}が{low}順</option>' if has_unit else ''
        sort_options = [('rank', '総合順位'), ('price', f'{price_label}が{low}順')] + ([('unit', f'単価が{low}順')] if has_unit else []) + [('rating', '評価が高い順'), ('reviews', 'レビューが多い順')]
        sort_tabs = ''.join(f'<button type="button" data-sort="{key}" aria-pressed="{"true" if key == "rank" else "false"}">{e(label)}</button>' for key, label in sort_options)
        unit_explain = ' 単価は商品名の内容量から推定しています。算出できない商品は「算出不可」と表示します。' if has_unit else ''
        title_display = n['title'].replace('人気ランキング', '').replace('ランキング', '').strip() + (' 寄附額比較' if donation else ' 価格比較')
        source_label = 'デモデータ' if self.demo else '楽天市場の公開データ'

        body = f'''
<nav class="crumb" aria-label="パンくずリスト"><a href="index.html">トップ</a><span aria-hidden="true">›</span><span>{e(n['category'])}</span><span aria-hidden="true">›</span><span aria-current="page">{e(n['title'])}</span></nav>
<section class="comparison-head">
 <div class="comparison-head-text">
 <h1>{e(title_display)}</h1>
 <div class="article-meta"><span>{source_label}</span><span><time datetime="{self.today.isoformat()}">{self.dstr}</time> 更新</span><a href="#method">集計方法</a><a href="about.html">{e(author)}</a></div>
 </div>
 {self.category_photo(np)}
 <div class="comparison-head-disclosure">{self.disclose()}</div>
</section>
<p class="answer-line"><b>要点</b>{e(answer)}</p>
<div class="summary-strip"><span>掲載 <b>{rank_count}</b> 件</span><span>最安{price_label} <b>{yen(cheapest.item.price)}</b></span>{unit_summary}</div>
<div class="comparison-bar"><h2 id="ranking">商品一覧</h2><div class="sort-controls" hidden><span class="sort-label">表示順</span><div class="sort-tabs" role="group" aria-label="表示順">{sort_tabs}</div><label class="select-label" for="comparison-sort">並べ替え</label><select id="comparison-sort"><option value="rank">総合順位</option><option value="price">{price_label}が{low}順</option>{unit_option}<option value="rating">評価が高い順</option><option value="reviews">レビューが多い順</option></select></div><span class="sr-only" id="sort-status" role="status"></span></div>
<div class="table-wrap"><table class="comparison-table{' no-unit' if not has_unit else ''}" role="table" aria-labelledby="ranking">
 <colgroup><col class="rank-col"><col class="product-col"><col class="price-col">{unit_col}<col class="review-col"><col class="action-col"></colgroup>
 <thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">総合<br>順位</th><th scope="col" role="columnheader">商品名・ショップ</th><th scope="col" role="columnheader">{price_label}</th>{unit_th}<th scope="col" role="columnheader">評価・件数</th><th scope="col" role="columnheader">販売先</th></tr></thead>
 <tbody role="rowgroup">{''.join(rows)}</tbody>
</table></div>
<p class="table-note">掲載時点の情報です。価格、送料、在庫、ポイントは購入前に販売ページでご確認ください。{unit_explain} 並べ替えても総合順位の数字は変わりません。</p>
<nav class="section-links" aria-label="記事内の項目">{unit_link}<a href="#history">価格推移・商品詳細</a><a href="#guide">選ぶときの注意点</a><a href="#method">集計方法</a><a href="#faq">よくある質問</a></nav>
<div class="below-grid"><div class="below-main">
 {compare_html}
 {unit_html}
 <h2 id="history">価格推移・商品詳細</h2>
 <p class="meta">各商品の価格記録と集計に使った数値。詳細を開くと確認できます。</p>
 {''.join(cards)}
 <h2 id="faq">よくある質問</h2><div class="faq">{faq_html}</div>
 <h2>更新履歴</h2><p class="log"><time datetime="{self.today.isoformat()}">{self.dstr}</time>価格とランキングを更新（値下がり・最安値 {drops}件）。</p>
</div><aside class="rail">
 <h2 id="guide">選ぶときの注意点</h2><div class="notes-box">{points_html}{memo}<p>内容量・送料・発送時期など、販売ページの最新情報をご確認ください。</p></div>
 <h2 id="method">集計方法</h2><ol class="method">
 <li><b>対象商品</b><span>楽天市場で「{e(n['keyword'])}」を検索。レビュー{n.get('min_reviews', 0)}件以上の商品を対象。</span></li>
 <li><b>総合順位</b><span>レビュー数、件数で補正した平均評価、送料無料、ポイント倍率を点数化。広告費は順位に影響しません。</span></li>
 <li><b>価格推移</b><span>日々の価格を記録し、30日平均や最安値と比較します。</span></li>
 {f'<li><b>{e(np.unit_label)}</b><span>商品名から総量を推定し、価格÷総量で計算します。仕様や品質は単価に反映されません。</span></li>' if has_unit else ''}</ol>
 <p class="meta" style="margin-top:10px">実際に購入・使用してのレビューではありません。</p>
 <h2>ほかの商品比較</h2><div class="list">{''.join(self.theme_row(q) for q in related[:4])}</div>
</aside></div>
<script src="comparison.js" defer></script>
'''
        url = f"{self.base}/{n['slug']}.html"
        ld = [
            {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "トップ", "item": f"{self.base}/index.html"},
                {"@type": "ListItem", "position": 2, "name": n["title"], "item": url}]},
            {"@context": "https://schema.org", "@type": "Article", "headline": title, "description": answer,
             "datePublished": self.today.isoformat(), "dateModified": self.today.isoformat(),
             "author": self.author_ld(), "publisher": {"@type": "Organization", "name": self.site["name"]},
             "mainEntityOfPage": url, "inLanguage": "ja"},
            {"@context": "https://schema.org", "@type": "ItemList", "name": n["title"], "numberOfItems": len(np.ranked),
             "itemListOrder": "https://schema.org/ItemListOrderDescending",
             "itemListElement": [{"@type": "ListItem", "position": i, "item": {
                 "@type": "Product", "name": short_name(r.item.name, 80), "image": r.item.image_url if r.item.image_url.startswith("http") else None,
                 "url": r.item.url, "offers": {"@type": "Offer", "price": r.item.price, "priceCurrency": "JPY",
                                                "seller": {"@type": "Organization", "name": r.item.shop_name},
                                                "priceSpecification": ({"@type": "UnitPriceSpecification", "price": round(r.unit.price, 2), "priceCurrency": "JPY",
                                                                        "referenceQuantity": {"@type": "QuantitativeValue", "value": 1, "unitCode": UNITS[r.unit.unit]["code"]}}
                                                                       if r.unit else None)}}}
                 for i, r in enumerate(np.ranked, 1)]},
            {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
            {"@context": "https://schema.org", "@type": "Dataset", "name": f"{n['title']} 価格・評価データ",
             "description": f"楽天市場の「{n['keyword']}」上位商品の価格・レビュー件数・評価を毎日記録したデータ。",
             "dateModified": self.today.isoformat(), "creator": self.author_ld(), "isAccessibleForFree": True,
             "distribution": [{"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{self.base}/data/{n['slug']}.json"}]},
        ]
        desc = answer[:120]
        return self.layout(title, body, desc, f"{n['slug']}.html", ld)

    def theme_row(self, p: NichePage) -> str:
        top = p.ranked[0].item
        url = self.product_image(top)
        image = (f'<span class="theme-photo"><img src="{e(url)}" alt="" loading="lazy" width="82" height="58"></span>'
                 if url else '<span class="no-photo" aria-label="商品画像未取得">画像<br>未取得</span>')
        return (f'<a class="row theme-row" href="{e(p.niche["slug"])}.html">{image}'
                f'<div><b>{e(p.niche["title"])}</b><small>1位：{e(short_name(top.name, 44))}（{yen(top.price)}）</small></div>'
                f'<span class="go">TOP{len(p.ranked)}を見る ›</span></a>')

    # ---------- 値下がりページ ----------
    def deals_page(self, pages: list[NichePage], threshold: float) -> tuple[str, list]:
        deals = []
        for np in pages:
            for r in np.ranked:
                if r.drop_rate >= threshold or r.is_lowest:
                    deals.append((np.niche, r))
        deals.sort(key=lambda x: x[1].drop_rate, reverse=True)
        def deal_photo(item):
            url = self.product_image(item)
            return f'<img src="{e(url)}" alt="" loading="lazy">' if url else '<span class="no-photo" aria-label="商品画像未取得">画像<br>未取得</span>'
        rows = "".join(
            f'<a class="row" href="{e(r.item.affiliate_url)}" {LINK_ATTR}>{deal_photo(r.item)}'
            f'<div><b>{e(short_name(r.item.name, 44))}</b><small>{e(n["title"])} ／ <span class="num">{yen(r.item.price)}</span>{(" ／ " + e(r.unit.text())) if r.unit else ""}</small></div>'
            f'<span class="off">{"30日最安" if r.drop_rate < 0.01 else f"−{r.drop_rate:.0%}"}</span></a>'
            for n, r in deals[:40])
        body = (f'<section class="hero"><h1>今日の値下がり・最安値</h1>'
                f'<p class="lead">全ランキングの掲載商品から、過去30日の平均より安い商品を毎朝自動で抽出しています（{self.dstr}更新）。</p></section>'
                + self.disclose())
        body += f'<div class="list">{rows}</div>' if deals else '<p>本日は大きな値下がりはありませんでした。</p>'
        return self.layout("今日の値下がり・最安値", body, path="deals.html"), deals

    # ---------- トップ ----------
    def index_page(self, pages: list[NichePage], deal_count: int) -> str:
        month = self.today.month
        in_season = [p for p in pages if month in p.niche.get("season_months", [])
                     and len(p.niche.get("season_months", [])) < 12]
        cats: dict[str, list[NichePage]] = {}
        for p in pages:
            cats.setdefault(p.niche["category"], []).append(p)
        n_items = sum(len(p.ranked) for p in pages)
        # A seasonal editorial feature plus a complete, searchable-by-category directory.
        # The image always belongs to a listed product; category-level minimums remain separately labeled.
        category_order = ['日用品まとめ買い', 'ベビー', 'ペット', 'ふるさと納税', '季節イベント', 'ギフト']
        ordered_cats = sorted(cats, key=lambda cat: category_order.index(cat) if cat in category_order else len(category_order))
        directory = [p for cat in ordered_cats for p in cats[cat]]
        featured = (in_season + [p for p in directory if p not in in_season])[:3]

        def home_name(p):
            titles = {
                'toilet-paper': 'トイレットペーパー', 'water-matome': 'ミネラルウォーター',
                'furusato-kani': 'カニの返礼品', 'furusato-kome': 'お米の返礼品',
                'furusato-niku': 'お肉の返礼品', 'osechi': 'おせち料理',
                'oseibo-gift': 'お歳暮・冬ギフト', 'baby-diaper': '紙おむつ', 'pet-food-dog': 'ドッグフード',
            }
            return titles.get(p.niche['slug'], p.niche['title'].replace('ランキング','').strip())

        def home_image(p, featured=False, primary=False):
            rank, item = self.representative(p)
            if item is None:
                return '<div class="home-product-picture no-product-picture"><span>商品画像未取得</span></div>'
            priority = 'loading="eager" fetchpriority="high"' if primary else ('loading="eager"' if featured else 'loading="lazy"')
            return (f'<div class="home-product-picture"><img class="home-image" src="{e(self.product_image(item))}" alt="{e(item.name)}" '
                    f'width="300" height="300" {priority} decoding="async">'
                    f'<span class="home-product-caption">掲載商品・総合{rank}位</span></div>')

        def price_info(p):
            amount = min(r.item.price for r in p.ranked)
            label = '寄附額' if 'ふるさと納税' in p.niche['category'] else '価格'
            return label, yen(amount)

        feature_tiles = []
        for i, p in enumerate(featured):
            label, cheapest = price_info(p)
            subtitle = '今月の比較' if p in in_season else 'まとめ買いをチェック'
            feature_tiles.append(f'''
<a class="feature-tile feature-{i+1}" href="{e(p.niche['slug'])}.html">
  {home_image(p, featured=True, primary=i==0)}
  <div class="feature-copy"><span class="feature-category">{e(p.niche['category'])} · {e(subtitle)}</span>
   <strong>{e(home_name(p))}</strong><span class="feature-price">掲載最安{label} <b class="num">{cheapest}</b> <span class="feature-arrow" aria-hidden="true">→</span></span></div>
</a>''')
        cards = []
        anchors = {cat: f'category-{i+1}' for i, cat in enumerate(ordered_cats)}
        filters = ''.join(f'<a href="#{anchors[cat]}">{e(cat)}</a>' for cat in ordered_cats)
        for cat in ordered_cats:
            for i,p in enumerate(cats[cat]):
                label, cheapest = price_info(p)
                unit = (f'<span class="home-unit">{e(p.unit_label)} <b>約{_upnum(p.unit_items[0].unit.price)}円〜</b></span>' if p.unit_items else '')
                id_attr = f' id="{anchors[cat]}"' if i == 0 else ''
                cards.append(f'''
<a class="home-card"{id_attr} href="{e(p.niche['slug'])}.html"><div class="home-card-photo">{home_image(p)}</div>
 <div class="home-card-copy"><span class="home-category-label">{e(cat)}</span><h3>{e(home_name(p))}<span aria-hidden="true" class="home-card-arrow">↗</span></h3>
 <div class="home-card-data"><span class="home-min">掲載最安{label} <b class="num">{cheapest}</b></span>{unit}</div>
 <span class="home-card-count">{len(p.ranked)}商品を比較</span></div></a>''')
        headline = self.site.get('tagline') or self.site['name']
        headline_markup = ('<span>楽天の日用品、</span><span>いくらなら買い？</span>'
                           if headline == '楽天の日用品、いくらなら買い？を毎朝記録。' else e(headline))
        body = f'''
<section class="home-intro">
 <div class="home-intro-copy"><span class="home-kicker">暮らしの買い物ノート</span><h1>{headline_markup}</h1><p>{e(self.site['description'])}</p></div>
 <div class="home-metrics"><time datetime="{self.today.isoformat()}">{self.dstr} 更新</time><div><span><b>{len(pages)}</b>テーマ</span><span><b>{n_items}</b>商品</span></div></div>
</section>
<section class="home-feature" aria-labelledby="feature-heading"><div class="home-section-line"><h2 id="feature-heading"><span>{month}月</span> 今月のピックアップ</h2><a href="#home-directory">すべての比較を見る →</a></div>
 <div class="feature-grid feature-count-{len(featured)}">{''.join(feature_tiles)}</div>
 <p class="home-credit">{'デモでは実商品画像を取得していません。' if self.demo else '商品画像は楽天市場の掲載商品です。最安価格はテーマ全体の集計値です。'}<a href="about.html#photo-credits">画像の出典</a></p>
</section>
<a class="home-deal-banner" href="deals.html"><div class="home-deal-text"><small>毎朝更新 ／ 価格記録から抽出</small><strong>今日の値下がり・最安値</strong></div><div class="home-deal-number"><b>{deal_count}</b><span>件</span></div><span class="home-deal-link">値下がり一覧へ <span aria-hidden="true">→</span></span></a>
<section class="home-directory" id="home-directory" aria-labelledby="directory-heading">
 <div class="home-section-line"><h2 id="directory-heading">商品カテゴリから探す</h2><span>{len(pages)}テーマ</span></div>
 <nav class="home-filter" aria-label="比較カテゴリ">{filters}</nav>
 <div class="home-card-grid">{''.join(cards)}</div>
</section>
<div class="home-policy"><p>掲載情報・画像は楽天ウェブサービスの取得データを使用します。デモの商品・価格は架空です。</p><a href="about.html">データ・広告・画像について →</a></div>'''
        ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": self.site["name"], "url": f"{self.base}/",
               "description": self.site["description"], "inLanguage": "ja"}]
        return self.layout(self.site["name"], body, path="index.html", ld=ld)

    def about_page(self) -> str:
        credits = ''.join(f'<li><span>{e(info["alt"])}</span>：<a href="{e(info["source"])}">{e(info["author"])}</a> ／ '
                          f'<a href="{e(info["license_url"])}">{e(info["license"])}</a>。{e(info["modification"])}</li>'
                          for info in self.photo_credits.values())
        body = f"""<section class="hero"><h1>このサイトについて</h1></section>
<div class="prose">
<h2>運営者</h2><p>{e(self.site.get('author', ''))}</p>
<h2>ランキングの作り方</h2>
<p>楽天ウェブサービスの公開データから、テーマごとに商品のレビュー件数・平均評価・価格・送料・ポイント倍率を毎日取得し、決まった計算式で点数化しています。価格は毎日記録しており、過去30日の推移を掲載しています。</p>
<h2>広告について</h2>
<p>当サイトは楽天アフィリエイトに参加しており、掲載リンクから商品が購入された場合、運営者に報酬が支払われます。順位は広告主からの対価で決めたものではありません。</p>
<h2>掲載情報について</h2>
<p>価格・在庫・ポイント倍率は取得時点のもので、変動することがあります。購入前に必ず販売ページでご確認ください。</p>
<h2 id="photo-credits">写真素材について</h2>
<p>商品画像は楽天ウェブサービスから対象商品とともに取得した画像URLを使用します。画像がない場合は別商品の写真やイメージ素材で補わず、未取得と表示します。</p>
<details><summary>旧デザインの写真素材出典（現在は掲載していません）</summary><ul class="photo-credits">{credits}</ul></details>
</div>"""
        return self.layout("このサイトについて", body, path="about.html")

    # ---------- LLM向けの出力 ----------
    def niche_markdown(self, np: NichePage) -> str:
        n, an = np.niche, analyze(np.ranked, "ふるさと納税" in np.niche.get("category", ""))
        lines = [f"# {n['title']}（{self.dstr}更新）", "",
                 f"> {self.answer_text(np, an)}", "",
                 f"出典: 楽天市場の公開データを{self.site['name']}が毎日集計。広告（楽天アフィリエイト）を含みます。",
                 f"URL: {self.base}/{n['slug']}.html", "", "## ランキング", "",
                 f"| 順位 | 商品 | 価格(円) | {np.unit_label or '単価'}(円) | 評価 | レビュー件数 | 送料無料 | 過去30日最安 |",
                 "|---|---|---|---|---|---|---|---|"]
        for i, r in enumerate(np.ranked, 1):
            it = r.item
            lines.append(f"| {i} | {short_name(it.name, 60)} | {it.price} | {_upnum(r.unit.price) if r.unit else '-'} | {it.review_average:.2f} | {it.review_count} | "
                         f"{'はい' if it.postage_free else 'いいえ'} | {'はい' if r.is_lowest else 'いいえ'} |")
        if np.unit_items:
            low = "低い" if "ふるさと納税" in n.get("category", "") else "安い"
            lines += ["", f"## {np.unit_label}が{low}順（商品名の量から計算）", ""]
            lines += [f"{k}. {short_name(r.item.name, 60)}：{utext(r, np)}、{r.item.price}円、レビュー{r.item.review_count}件"
                      for k, r in enumerate(np.unit_items[:5], 1)]
        if n.get("points"):
            lines += ["", "## 選び方", ""] + [f"- {p}" for p in n["points"]]
        if n.get("faq"):
            lines += ["", "## よくある質問", ""] + [f"**Q. {q}**\nA. {a}\n" for q, a in n["faq"]]
        return "\n".join(lines) + "\n"

    def finish(self, pages: list[NichePage] | None = None, deals: list | None = None):
        pages = pages or []
        for p in pages:
            (self.out / f"{p.niche['slug']}.md").write_text(self.niche_markdown(p), encoding="utf-8")
            (self.out / "data").mkdir(exist_ok=True)
            (self.out / "data" / f"{p.niche['slug']}.json").write_text(json.dumps({
                "title": p.niche["title"], "updated": self.today.isoformat(), "source": "楽天市場（楽天ウェブサービス）",
                "items": [{"rank": i, "name": r.item.name, "price": r.item.price, "review_average": r.item.review_average,
                           "review_count": r.item.review_count, "postage_free": r.item.postage_free, "url": r.item.url,
                           "unit": r.unit.unit if r.unit else None, "amount": r.unit.amount if r.unit else None,
                           "unit_price": round(r.unit.price, 2) if r.unit else None,
                           "price_history": [{"date": d, "price": pr} for d, pr in r.history]}
                          for i, r in enumerate(p.ranked, 1)]}, ensure_ascii=False, indent=1), encoding="utf-8")
        llms = [f"# {self.site['name']}", "", f"> {self.site['description']}", "",
                f"毎朝、楽天市場の公開データ（レビュー件数・評価・価格）を集計し、1mあたり・1Lあたり・1kgあたりの値段と価格の推移も記録しています。最終更新: {self.today.isoformat()}。広告（楽天アフィリエイト）を含みます。", "",
                "## ランキング"]
        for p in pages:
            top = p.ranked[0].item
            ul = (f"。{p.unit_label}が最安は{short_name(p.unit_items[0].item.name, 30)}（約{_upnum(p.unit_items[0].unit.price)}円）"
                  if p.unit_items else "")
            llms.append(f"- [{p.niche['title']}]({self.base}/{p.niche['slug']}.md): 1位は{short_name(top.name, 40)}（{yen(top.price)}、評価{top.review_average:.2f}、レビュー{top.review_count:,}件）{ul}")
        llms += ["", "## データ"] + [f"- [{p.niche['title']} JSON]({self.base}/data/{p.niche['slug']}.json)" for p in pages]
        llms += ["", "## その他", f"- [今日の値下がり]({self.base}/deals.html)", f"- [このサイトについて]({self.base}/about.html)"]
        (self.out / "llms.txt").write_text("\n".join(llms) + "\n", encoding="utf-8")

        urls = "".join(f"<url><loc>{e(self.base)}/{e(p)}</loc><lastmod>{self.today.isoformat()}</lastmod></url>"
                       for p in self.pages)
        (self.out / "sitemap.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
            encoding="utf-8")
        ai_bots = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
                   "PerplexityBot", "Perplexity-User", "Google-Extended", "Applebot-Extended", "Bingbot"]
        robots = "".join(f"User-agent: {b}\nAllow: /\n\n" for b in ai_bots)
        (self.out / "robots.txt").write_text(f"{robots}User-agent: *\nAllow: /\n\nSitemap: {self.base}/sitemap.xml\n", encoding="utf-8")
        for source, destination in [('comparison.css', 'style.css'), ('comparison.js', 'comparison.js')]:
            (self.out / destination).write_text((ASSETS / source).read_text(encoding="utf-8"), encoding="utf-8")
        # Retired stock-photo sources are kept in the project for attribution/history,
        # but are no longer copied into generated sites. Real listing images use their API URLs.
        (self.out / ".nojekyll").write_text("", encoding="utf-8")


def _in_season(p: NichePage, month: int) -> bool:
    m = p.niche.get("season_months", [])
    return month in m and len(m) < 12


def _room_head(label: str, who: str) -> str:
    lbl = label.replace("（総合1位）", "")
    head = lbl + ("。" if lbl.endswith("これ") else "これ。")
    if "人" in who:
        return head + who.replace("人", "方", 1) + "におすすめ。"
    return head + who + "。"


# 人が書いたような口調にする：説明しすぎない、宣言しない、「〜です。〜です。」を続けない
X_DEAL_TEMPLATES = [
    "{name}、いま{price}になってました。{why}{unit}\nレビュー{rev}件で★{avg}。ストックが切れそうな人はどうぞ\n{url}\n#PR",
    "これ値下がりしてました👀\n{name}\n{price}（{why}）{unit}\n★{avg}・レビュー{rev}件\n{url}\n#PR",
    "{hook}\n{name}\n{price}／レビュー{rev}件・★{avg}{unit}\n{url}\n#PR",
]
X_RANK_TEMPLATES = [   # リンク付き（下書き用）
    "{title}、レビューの件数と評価で並べると1位は{name}でした。\n★{avg}でレビュー{rev}件。2位以下と気になる点も載せてます\n{url}\n#PR",
    "{title}で迷ったら、まずは{name}。\nレビュー{rev}件で★{avg}なので、大きく外すことは少なそうです\n{url}\n#PR",
]
X_UNIT_TEMPLATES = [   # 単価の比較（リンクなし）。かいだめ帖の一番の強み
    "{title}、{label}で比べると一番{low}のは{name}でした。\n約{up}円（{amount}）で、レビュー{rev}件。\n量が違う商品は、総額より単価で見ると分かりやすいです\n#PR",
    "{title}を{label}で並べてみました。\n1位 {name}：約{up}円\n2位 {name2}：約{up2}円\n1単位あたりにすると、けっこう差が出ます\n#PR",
]
X_RANK_NOLINK_TEMPLATES = [   # 自動投稿用（URLなしは投稿料金が安い）
    "{title}、レビューの件数と評価で並べると1位は{name}でした。\n★{avg}でレビュー{rev}件。比較表はプロフィールのリンクからどうぞ📝\n#PR",
    "{title}で迷ったら、まずは{name}。\nレビュー{rev}件で★{avg}なので、大きく外すことは少なそうです\n#PR",
]


def x_candidates(pages: list[NichePage], deals: list, site: dict, today: date) -> list[dict]:
    """Xに出せる投稿の候補。has_link=True は値下がり（リンク付き）、False はランキング（リンクなし）。"""
    base = site["base_url"].rstrip("/")
    seed = today.toordinal()
    out = []
    # サイトの順位は料率で変えない。SNSでどれを紹介するかだけ、見込み報酬の高い順にする
    for i, (n, r) in enumerate(promo_sort(deals)[:3]):
        it = r.item
        if "ふるさと納税" in n.get("category", ""):   # 返礼品は「安い」と書かない
            why = "寄附額がここ30日でいちばん低いです" if r.is_lowest else f"寄附額が30日平均より{r.drop_rate:.0%}低いです"
            hook = "寄附額がここ30日でいちばん下がってました" if r.is_lowest else f"寄附額が30日平均より{r.drop_rate:.0%}下がってました"
        else:
            why = "ここ30日でいちばん安いです" if r.is_lowest else f"30日平均より{r.drop_rate:.0%}安いです"
            hook = "ここ30日でいちばん安くなってました" if r.is_lowest else f"30日平均より{r.drop_rate:.0%}下がってました"
        tpl = X_DEAL_TEMPLATES[(seed + i) % len(X_DEAL_TEMPLATES)]
        unit = (f"\n{'寄附額' if 'ふるさと納税' in n.get('category', '') else ''}{r.unit.text()}" if r.unit else "")
        out.append({"kind": "deal", "has_link": True, "text": tpl.format(
            hook=hook, name=short_name(it.name, 30), price=yen(it.price), why=why, unit=unit,
            avg=f"{it.review_average:.2f}", rev=f"{it.review_count:,}", url=it.affiliate_url)})
    season = [p for p in pages if p.ranked and _in_season(p, today.month)] or [p for p in pages if p.ranked]
    with_unit = [p for p in pages if len(p.unit_items) >= 2]
    if with_unit:   # 単価の投稿を夜の枠の先頭に（リンクなし）
        p = with_unit[seed % len(with_unit)]
        a, b = p.unit_items[0], p.unit_items[1]
        tpl = X_UNIT_TEMPLATES[seed % len(X_UNIT_TEMPLATES)]
        out.append({"kind": "unit", "has_link": False, "text": tpl.format(
            title=p.niche["title"].replace("ランキング", "").strip(), label=p.unit_label,
            low="低い" if "ふるさと納税" in p.niche.get("category", "") else "安い", name=short_name(a.item.name, 26), up=_upnum(a.unit.price), amount=a.unit.amount_text(),
            rev=f"{a.item.review_count:,}", name2=short_name(b.item.name, 26), up2=_upnum(b.unit.price))})
    for k in range(min(2, len(season))):
        p = season[(seed + k) % len(season)]
        top = p.ranked[0].item
        kw = dict(title=p.niche["title"].replace("ランキング", "").strip(), name=short_name(top.name, 28),
                  rev=f"{top.review_count:,}", avg=f"{top.review_average:.2f}",
                  url=f"{base}/{p.niche['slug']}.html")
        out.append({"kind": "rank", "has_link": False,
                    "text": X_RANK_NOLINK_TEMPLATES[(seed + k) % len(X_RANK_NOLINK_TEMPLATES)].format(**kw)})
        out.append({"kind": "rank_link", "has_link": True, "draft_only": True,
                    "text": X_RANK_TEMPLATES[(seed + k) % len(X_RANK_TEMPLATES)].format(**kw)})
    return out


def sns_drafts(pages: list[NichePage], deals: list, site: dict, today: date) -> str:
    """X と楽天ROOM の投稿下書き。Xは post_x.py が予定表（日付.json）に沿って自動投稿する。
    楽天ROOMは公式の投稿手段がないため、この下書きを見て人が投稿する。"""
    seed = today.toordinal()
    month = today.month
    out = [f"# 投稿下書き {today.isoformat()}",
           "# Xは自動投稿（予定は 日付.json）。ここに載っているXの文は確認用・手動投稿用",
           "# ルール：#PR は消さない／同じ文面の連投はしない／ROOMは朝・昼・夜に分けて投稿", ""]

    out += ["■ X（候補）", ""]
    for c in x_candidates(pages, deals, site, today):
        out += [c["text"], "-" * 20]
    season = [p for p in pages if p.ranked and _in_season(p, month)] or [p for p in pages if p.ranked]

    # ---- 楽天ROOM ----
    out += ["", "■ 楽天ROOM（商品ページの「ROOMに投稿」から。1日5〜10件を時間を分けて）",
            "# #オリジナル写真 は自分で撮った写真を使う時だけ付ける", ""]
    rooms = season + [p for p in pages if p not in season and p.ranked]
    picked = rooms[:3] if len(rooms) <= 3 else [rooms[(seed + k) % len(rooms)] for k in range(3)]
    slots = ["朝", "昼", "夜"]
    uniq = [q for i, q in enumerate(picked) if all(q is not x for x in picked[:i])]
    for k, p in enumerate(uniq):
        an = analyze(p.ranked, "ふるさと納税" in p.niche.get("category", ""))
        kw = [t for t in p.niche["keyword"].split() if not t.isdigit() and t not in ("送料無料",)][:2]
        tags = " ".join(f"#{t}" for t in dict.fromkeys([*kw, p.niche["category"].replace(" ", ""), "楽天ROOM"]))
        out.append(f"【{slots[k % 3]}】コレクション名：{p.niche['title'].replace('ランキング', '').strip()}")
        for label, r in an["picks"]:
            it = r.item
            ws = an["who"][id(r)]
            price_w = [w for w in ws if "安く" in w]
            other_w = [w for w in ws if "安く" not in w]
            who = (price_w or ws)[0] if "安さ" in label else (other_w or ws)[0]
            con = an["cons"][id(r)][0]
            ship = "・送料無料" if it.postage_free else ""
            out += [f"商品：{it.url}",
                    "コメント：",
                    _room_head(label, who),
                    f"レビュー{it.review_count:,}件・★{it.review_average:.2f}{ship}",
                    f"注意点：{con}",
                    tags, ""]
        out.append("-" * 20)
    return "\n".join(out)


def dump_json(pages: list[NichePage], path: Path):
    data = {p.niche["slug"]: [
        {"name": r.item.name, "price": r.item.price, "score": r.score,
         "reviews": r.item.review_count, "avg": r.item.review_average, "url": r.item.affiliate_url}
        for r in p.ranked] for p in pages}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
