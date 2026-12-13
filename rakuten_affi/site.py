"""静的サイト（HTML）生成。GitHub Pages / Cloudflare Pages にそのまま置ける。"""
from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .api import Item
from .scoring import bayes_rating, short_name
from .unitprice import UNITS, UnitPrice, unit_price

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


def analyze(ranked: list[RankedItem]) -> dict:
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
        picks.append((f"{units[0].unit.label}で安いのは", units[0]))
    elif cheapest is not ranked[0]:
        picks.append(("安さ重視なら", cheapest))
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
            w.append(f"{r.unit.label}の値段で選びたい人（単価が安い）")
        if it.point_rate >= 5:
            w.append("ポイントを重視する人")
        if r.is_lowest or r.drop_rate >= 0.05:
            w.append("今が買い時（過去30日で安い水準）")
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
            c.append("価格の変動が大きい（安い日を狙うのがおすすめ）")
        if not c:
            c.append("データ上の目立った弱点はなし。内容量・発送時期は商品ページで確認を")
        who[id(r)], cons[id(r)] = w, c
    return {"picks": picks, "who": who, "cons": cons}


CSS = """
:root{
  --ink:#262626;--sub:#6b6b6b;--mute:#9a9a9a;--line:#e5e5e5;--line2:#f0f0f0;--bg2:#f7f7f7;
  --accent:#d1401f;--rakuten:#bf0000;--good:#1a7f5a;--warn:#b26a00;
  --gold:#d4a017;--silver:#9aa4ae;--bronze:#b87333;
}
*{box-sizing:border-box}
body{margin:0;background:#fff;color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Hiragino Kaku Gothic ProN","BIZ UDPGothic","Meiryo",sans-serif;font-size:15px;line-height:1.75;-webkit-font-smoothing:antialiased}
a{color:inherit}
img{display:block;max-width:100%}
.num{font-variant-numeric:tabular-nums}
.wrap{max-width:760px;margin:0 auto;padding:0 16px}

.site-h{border-bottom:1px solid var(--line);background:#fff}
.site-h .wrap{display:flex;align-items:center;height:56px;gap:12px}
.logo{display:flex;align-items:center;gap:8px;text-decoration:none;font-weight:800;font-size:18px;letter-spacing:.06em;white-space:nowrap;flex:none}
.logo-mark{width:26px;height:26px;border-radius:6px;background:var(--ink);color:#fff;display:grid;place-items:center;font-size:14px;font-weight:700}
.logo small{font-size:11px;color:var(--sub);font-weight:400;letter-spacing:0;margin-left:4px}
.nav{margin-left:auto;display:flex;gap:16px;font-size:13px;white-space:nowrap}
.nav a{text-decoration:none;color:var(--sub)}.nav a:hover{color:var(--ink)}

.crumb{font-size:12px;color:var(--mute);margin:14px 0 0}.crumb a{text-decoration:none}.crumb a:hover{text-decoration:underline}
h1{font-size:26px;line-height:1.45;font-weight:800;margin:10px 0 10px;letter-spacing:.01em}
h2{font-size:21px;line-height:1.5;font-weight:800;margin:56px 0 16px;padding-top:14px;border-top:3px solid var(--ink)}
h2 .eyebrow{display:block;font-size:12px;font-weight:700;color:var(--sub);margin-bottom:2px}
h3{font-size:16px;line-height:1.55;font-weight:800;margin:0}
p{margin:0 0 12px}
.meta{font-size:12px;color:var(--sub)}
.disclose{background:var(--bg2);font-size:12px;color:var(--sub);padding:10px 12px;border-radius:4px;margin:12px 0}
.notice{font-size:13px;margin:12px 0 0;padding:8px 12px;border:1px solid #f2c9bd;background:#fff6f3;border-radius:4px;color:#8a2c14}
.notice b{margin-right:6px}

.answer{border:1px solid var(--line);border-left:4px solid var(--ink);padding:14px 16px;margin:16px 0;font-size:14px;line-height:1.8}
.answer b.k{display:block;font-size:12px;color:var(--sub);margin-bottom:4px}

.method{counter-reset:m;list-style:none;padding:0;margin:0;border-top:1px solid var(--line)}
.method li{counter-increment:m;display:grid;grid-template-columns:28px 1fr;gap:10px;padding:12px 0;border-bottom:1px solid var(--line)}
.method li::before{content:counter(m);width:24px;height:24px;border-radius:50%;background:var(--ink);color:#fff;font-size:12px;font-weight:700;display:grid;place-items:center;margin-top:2px}
.method li b{display:block}
.method li span{font-size:13px;color:var(--sub)}

.picks{display:grid;grid-template-columns:repeat(3,1fr);gap:0;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.pick{padding:14px;display:flex;flex-direction:column;gap:8px;border-right:1px solid var(--line)}
.pick:last-child{border-right:0}
.pick .label{font-size:12px;font-weight:800;color:var(--accent)}
.pick img{width:100%;aspect-ratio:1;object-fit:contain;background:#fff}
.pick a.name{font-size:13px;font-weight:700;line-height:1.5;text-decoration:none;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.pick a.name:hover{text-decoration:underline}
.pick .pr{font-weight:800;font-size:16px;margin-right:4px}
.pick .btn{margin-top:auto}

.btn{display:flex;align-items:center;justify-content:center;background:var(--rakuten);color:#fff;text-decoration:none;font-weight:700;font-size:13px;height:38px;border-radius:4px;padding:0 14px;white-space:nowrap}
.btn:hover{opacity:.88}
.btn.sm{height:30px;font-size:12px;padding:0 10px}

.memo{display:grid;grid-template-columns:40px 1fr;gap:12px;margin:20px 0;padding:14px 16px;background:var(--bg2);border-radius:6px;font-size:14px}
.memo .av{width:40px;height:40px;border-radius:50%;background:#fff;border:1px solid var(--line);display:grid;place-items:center;font-size:12px;font-weight:800}
.memo b{display:block;font-size:12px;color:var(--sub)}

.points{list-style:none;padding:0;margin:0}
.points li{padding:14px 0;border-bottom:1px solid var(--line)}
.points li b{display:block;font-size:15px;margin-bottom:2px}
.points li b::before{content:"✓";color:var(--good);margin-right:8px}

.tbl{overflow-x:auto;border:1px solid var(--line);border-radius:6px;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;min-width:640px;font-size:13px}
th{background:var(--bg2);font-size:11px;font-weight:700;color:var(--sub);text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:10px;border-bottom:1px solid var(--line2);vertical-align:middle}
td.nw{white-space:nowrap}
tr:last-child td{border-bottom:0}
td img{width:48px;height:48px;object-fit:contain}
td a.n{font-weight:700;text-decoration:none;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;max-width:220px}
td a.n:hover{text-decoration:underline}
td .score{font-weight:800;font-size:15px;color:var(--accent)}
.rk{width:22px;height:22px;border-radius:50%;display:inline-grid;place-items:center;font-size:11px;font-weight:800;background:#fff;color:var(--sub);border:1px solid var(--line)}
.rk.r1{background:var(--gold);border-color:var(--gold);color:#fff}.rk.r2{background:var(--silver);border-color:var(--silver);color:#fff}.rk.r3{background:var(--bronze);border-color:var(--bronze);color:#fff}
.stars{color:#f0a020;letter-spacing:-1px;font-size:12px}

.item{border:1px solid var(--line);border-radius:6px;margin:16px 0;scroll-margin-top:16px}
.item-h{display:flex;align-items:center;gap:10px;padding:12px 16px;border-bottom:1px solid var(--line2)}
.item-h .rk{width:30px;height:30px;font-size:14px;border-radius:4px}
.tags{display:flex;gap:6px;flex-wrap:wrap}
.tag{font-size:11px;font-weight:700;padding:1px 8px;border-radius:3px;border:1px solid var(--line);color:var(--sub);background:#fff}
.tag.good{border-color:#bfe3d4;color:var(--good);background:#f1faf6}
.tag.hot{border-color:#f2c9bd;color:var(--accent);background:#fff6f3}
.item-b{display:grid;grid-template-columns:180px 1fr;gap:20px;padding:16px}
.item-b img{width:180px;height:180px;object-fit:contain}
.item h3{margin-bottom:6px}
.shop{font-size:12px;color:var(--mute)}
.kv{display:grid;grid-template-columns:auto 1fr;gap:2px 14px;font-size:13px;margin:10px 0}
.kv dt{color:var(--sub)}.kv dd{margin:0;font-weight:700}
.kv dd.p{font-size:20px;font-weight:800}
.pc{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:0 16px 14px;font-size:13px}
.pc b{display:block;font-size:12px;margin-bottom:2px}
.pc ul{list-style:none;margin:0;padding:0}
.pc li{padding-left:1.4em;text-indent:-1.4em;margin:2px 0}
.pc .pro li::before{content:"○ ";color:var(--good);font-weight:800}
.pc .con li::before{content:"△ ";color:var(--warn);font-weight:800}
.item-f{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-top:1px solid var(--line2);background:#fcfcfc}
.spark{display:flex;align-items:center;gap:10px;font-size:11px;color:var(--sub);line-height:1.5}

.faq{border-top:1px solid var(--line)}
.faq details{border-bottom:1px solid var(--line)}
.faq summary{cursor:pointer;list-style:none;padding:14px 32px 14px 0;font-weight:700;position:relative}
.faq summary::-webkit-details-marker{display:none}
.faq summary::before{content:"Q. ";color:var(--accent)}
.faq summary::after{content:"＋";position:absolute;right:4px;color:var(--mute)}
.faq details[open] summary::after{content:"－"}
.faq details p{color:var(--sub);font-size:14px;padding:0 0 14px 1.6em}

.log{font-size:13px;border-top:1px solid var(--line)}
.log div{padding:8px 0;border-bottom:1px solid var(--line2)}
.log time{color:var(--sub);margin-right:10px}

.list{border-top:1px solid var(--line)}
.row{display:grid;grid-template-columns:72px 1fr auto;gap:14px;align-items:center;padding:12px 0;border-bottom:1px solid var(--line);text-decoration:none}
.row img{width:72px;height:72px;object-fit:contain;border:1px solid var(--line2);border-radius:4px}
.row b{display:block;font-size:15px;line-height:1.5}
.row small{display:block;font-size:12px;color:var(--sub);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:440px}
.row .go{font-size:12px;color:var(--mute);white-space:nowrap}
.row:hover b{text-decoration:underline}
.row .off{font-weight:800;color:var(--good);font-size:14px;text-align:right}

.lead{font-size:15px;color:var(--sub)}
.hero{padding:28px 0 4px}
.hero h1{font-size:28px}
.facts{display:flex;gap:18px;flex-wrap:wrap;font-size:12px;color:var(--sub);margin-top:8px}
.facts b{color:var(--ink);font-size:14px;margin-right:2px}

.prose h2:first-of-type{margin-top:28px}

.site-f{margin-top:72px;border-top:1px solid var(--line);padding:28px 0 40px;font-size:12px;color:var(--sub)}
.site-f a{color:var(--sub)}
.site-f .wrap{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}

@media(max-width:860px){.logo small{display:none}}
@media(max-width:640px){
  h1{font-size:22px}.hero h1{font-size:23px}h2{font-size:19px}
  .picks{grid-template-columns:1fr}.pick{border-right:0;border-bottom:1px solid var(--line);display:grid;grid-template-columns:88px 1fr;column-gap:12px}
  .pick img{grid-row:1/6;width:88px}.pick:last-child{border-bottom:0}
  .item-b{grid-template-columns:110px 1fr;gap:12px}.item-b img{width:110px;height:110px}
  .pc{grid-template-columns:1fr}
  .nav .hide-sp{display:none}
  .row{grid-template-columns:60px 1fr}.row img{width:60px;height:60px}.row .go{display:none}
}
"""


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
    def __init__(self, cfg: dict, out_dir: Path, today: date):
        self.cfg = cfg
        self.site = cfg["site"]
        self.base = self.site["base_url"].rstrip("/")
        self.out = out_dir
        self.today = today
        self.now = datetime.combine(today, datetime.now().time())
        self.pages: list[str] = []

    @property
    def dstr(self) -> str:
        return f"{self.today.year}年{self.today.month}月{self.today.day}日"

    def author_ld(self) -> dict:
        return {"@type": "Person", "name": self.site.get("author") or self.site["name"], "url": f"{self.base}/about.html"}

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
        return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}｜{e(name)}</title>
<meta name="description" content="{e(desc or self.site['description'])}">
<link rel="canonical" href="{e(canonical)}">{alt}
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc or self.site['description'])}">
<meta property="og:type" content="article"><meta property="og:site_name" content="{e(name)}"><meta property="og:url" content="{e(canonical)}">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="style.css">
{lds}
</head><body>
<header class="site-h"><div class="wrap">
<a class="logo" href="index.html"><span class="logo-mark">{e(mark)}</span>{e(name)}<small class="hide-sp">まとめ買い・ふるさと納税の比較</small></a>
<nav class="nav"><a href="index.html" class="hide-sp">ランキング一覧</a><a href="deals.html">今日の値下がり</a><a href="about.html">このサイトについて</a></nav>
</div></header>
<main class="wrap">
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
        return (f'<div class="disclose">【PR】本ページは楽天アフィリエイトを利用しており、リンク経由の購入で運営者に報酬が発生します。'
                f'ランキングは広告費ではなく、楽天市場の公開データ（レビュー件数・評価・価格）を一定のルールで集計して決めています。'
                f'価格・在庫は{self.dstr}時点のものです。</div>')

    def answer_text(self, np: NichePage, an: dict) -> str:
        """LLM・検索エンジンがそのまま引用できる「答え」の文章。"""
        n = np.niche
        parts = []
        for label, r in an["picks"]:
            it = r.item
            ut = f"、{utext(r, np, amount=False)}" if r.unit else ""
            parts.append(f"{label.replace('（総合1位）', '')}「{short_name(it.name, 40)}」"
                         f"（{yen(it.price)}{ut}、評価{it.review_average:.2f}、レビュー{it.review_count:,}件）")
        how = "レビュー件数・評価・価格推移" + ("・1単位あたりの値段" if np.unit_items else "")
        return (f"{self.dstr}時点で、楽天市場の「{n['keyword']}」を{how}で比較した結果、"
                + "、".join(parts) + "です。")

    # ---------- 個別ランキング記事 ----------
    def niche_page(self, np: NichePage, pages: list[NichePage]) -> str:
        n = np.niche
        title = f"{n['title']}｜おすすめTOP{len(np.ranked)}【{self.today.year}年{self.today.month}月】"
        an = analyze(np.ranked)
        pos = {id(r): i for i, r in enumerate(np.ranked, 1)}

        rows, cards = [], []
        has_unit = bool(np.unit_items)
        for i, r in enumerate(np.ranked, 1):
            it = r.item
            tags = []
            if r.is_lowest:
                tags.append(("good", "過去30日最安"))
            elif r.drop_rate >= 0.05:
                tags.append(("good", f"平均より{r.drop_rate:.0%}安い"))
            if it.point_rate > 1:
                tags.append(("hot", f"ポイント{it.point_rate}倍"))
            if it.postage_free:
                tags.append(("", "送料無料"))
            tg = "".join(f'<span class="tag {c}">{e(x)}</span>' for c, x in tags)
            nm = short_name(it.name)
            rows.append(
                f'<tr><td>{rk(i)}</td><td><img src="{e(it.image_url)}" alt="" loading="lazy"></td>'
                f'<td><a class="n" href="#item{i}">{e(short_name(it.name, 40))}</a><span class="meta">{e(it.shop_name)}</span></td>'
                f'<td><span class="score num">{r.score:.0f}</span></td>'
                f'<td class="num nw"><b>{yen(it.price)}</b></td>'
                + (f'<td class="num nw">{"約" + _upnum(r.unit.price) + "円" if r.unit else "－"}</td>' if has_unit else '') +
                f'<td class="num nw">{stars(it.review_average)}<br>{it.review_average:.2f}<span class="meta">（{it.review_count:,}）</span></td>'
                f'<td><a class="btn sm" href="{e(it.affiliate_url)}" {LINK_ATTR}>楽天で見る</a></td></tr>')
            cards.append(f"""
<article class="item" id="item{i}">
  <div class="item-h">{rk(i)}<div class="tags">{tg}</div></div>
  <div class="item-b">
    <a href="{e(it.affiliate_url)}" {LINK_ATTR}><img src="{e(it.image_url)}" alt="{e(nm)}" loading="lazy"></a>
    <div>
      <h3>{e(nm)}</h3>
      <div class="shop">{e(it.shop_name)}</div>
      <dl class="kv">
        <dt>価格</dt><dd class="p num">{yen(it.price)}</dd>
        {f'<dt>{e(np.unit_label)}</dt><dd class="num">{e(utext(r, np).replace(np.unit_label + " ", "").replace(r.unit.label + " ", ""))}<span class="meta">（商品名の量から計算）</span></dd>' if r.unit else ''}
        <dt>評価</dt><dd class="num">{stars(it.review_average)} {it.review_average:.2f}（{it.review_count:,}件）</dd>
        <dt>スコア</dt><dd class="num">{r.score:.1f}</dd>
      </dl>
      {sparkline(r.history)}
    </div>
  </div>
  <div class="pc">
    <div class="pro"><b>こんな人におすすめ</b><ul>{''.join(f'<li>{e(x)}</li>' for x in an['who'][id(r)])}</ul></div>
    <div class="con"><b>気になる点</b><ul>{''.join(f'<li>{e(x)}</li>' for x in an['cons'][id(r)])}</ul></div>
  </div>
  <div class="item-f"><span class="meta">{self.dstr}時点の価格</span><a class="btn" href="{e(it.affiliate_url)}" {LINK_ATTR}>楽天市場で詳細を見る</a></div>
</article>""")

        picks = "".join(f"""
<div class="pick">
  <span class="label">{e(label)}</span>
  <a href="#item{pos[id(r)]}"><img src="{e(r.item.image_url)}" alt="" loading="lazy"></a>
  <a class="name" href="#item{pos[id(r)]}">{e(short_name(r.item.name, 44))}</a>
  <div><span class="pr num">{yen(r.item.price)}</span> <span class="meta">{stars(r.item.review_average)} {r.item.review_average:.2f}</span></div>
  {f'<div class="meta">{e(utext(r, np, amount=False))}</div>' if r.unit else ''}
  <a class="btn sm" href="{e(r.item.affiliate_url)}" {LINK_ATTR}>楽天市場で見る</a>
</div>""" for label, r in an["picks"])

        author = self.site.get("author") or "運営者"
        memo = (f'<div class="memo"><span class="av">{e(author[:2])}</span>'
                f'<div><b>{e(author)}のひとこと</b>{e(n["comment"])}</div></div>') if n.get("comment") else ""
        pts = n.get("points", [])
        points_html = ("<h2><span class=\"eyebrow\">買う前に</span>失敗しない選び方</h2><ol class=\"points\">"
                       + "".join(f"<li><b>{e(p.split('：')[0] if '：' in p else p)}</b>"
                                 f"{e(p.split('：', 1)[1]) if '：' in p else ''}</li>" for p in pts)
                       + "</ol>") if pts else ""
        ufaq = []
        if np.unit_items:
            b = np.unit_items[0]
            ufaq = [[f"{np.unit_label}で一番安いのは？",
                     f"{self.dstr}時点では「{short_name(b.item.name, 40)}」が{utext(b, np)}で最も安く、"
                     f"レビューは{b.item.review_count:,}件・評価{b.item.review_average:.2f}です。値段は毎日変わるため、購入前に商品ページで確認してください。"]]
        faq = [*ufaq, *n.get("faq", []),
               ["ランキングはどうやって決めている？",
                f"楽天市場で「{n['keyword']}」を検索し、レビュー{n.get('min_reviews', 0)}件以上の商品を、レビュー件数（売れ筋度）・件数で補正した平均評価・送料無料・ポイント倍率で点数化しています。広告費で順位は変わりません。"],
               ["一番安く買うタイミングは？",
                "楽天は「お買い物マラソン」「スーパーSALE」「5と0のつく日」にポイント倍率が上がります。急ぎでなければ合わせると実質価格が下がります。"]]
        faq_html = "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in faq)
        drops = sum(1 for r in np.ranked if r.is_lowest or r.drop_rate >= 0.05)
        top = np.ranked[0]
        related = [q for q in pages if q is not np and q.niche["category"] == n["category"]]
        related += [q for q in pages if q is not np and q not in related]
        answer = self.answer_text(np, an)
        unit_html = ""
        if has_unit:
            urows = "".join(
                f'<tr><td class="num">{k}</td><td><a class="n" href="#item{pos[id(r)]}">{e(short_name(r.item.name, 40))}</a></td>'
                f'<td class="num nw"><b>約{_upnum(r.unit.price)}円</b></td><td class="num nw">{e(r.unit.amount_text())}</td>'
                f'<td class="num nw">{yen(r.item.price)}</td><td class="num nw">{r.item.review_count:,}件</td></tr>'
                for k, r in enumerate(np.unit_items[:5], 1))
            unit_html = (f'<h2><span class="eyebrow">単価で比べる</span>{e(np.unit_label)}が安い順</h2>'
                         f'<p class="meta">商品名に書かれた量（長さ・容量・重さ・枚数）から計算しています。量が読み取れない商品は除いています。'
                         f'正確な内容量は商品ページで確認してください。</p>'
                         f'<div class="tbl"><table><thead><tr><th>順</th><th>商品</th><th>{e(np.unit_label)}</th><th>量</th><th>価格</th><th>レビュー</th></tr></thead>'
                         f'<tbody>{urows}</tbody></table></div>')

        body = f"""
<div class="crumb"><a href="index.html">トップ</a> › {e(n['category'])} › {e(n['title'])}</div>
<h1>{e(title)}</h1>
<div class="meta">更新日 <time datetime="{self.today.isoformat()}">{self.dstr}</time>（毎日自動更新）／ 文：{e(author)}</div>
{self.disclose()}
<div class="answer"><b class="k">この記事の結論</b>{e(answer)}</div>

<h2><span class="eyebrow">用途別</span>迷ったらこの{len(an['picks'])}つ</h2>
<div class="picks">{picks}</div>
{memo}

<h2><span class="eyebrow">ランキングの決め方</span>比較のポイント</h2>
<ol class="method">
<li><div><b>売れ筋度（レビュー件数）</b><span>楽天市場で「{e(n['keyword'])}」を検索し、レビュー{n.get('min_reviews', 0)}件以上の商品だけを対象にしています。</span></div></li>
<li><div><b>評価（件数で補正した平均点）</b><span>レビューが少ない商品の高評価は割り引いて計算し、偶然の高得点を除いています。</span></div></li>
<li><div><b>価格の推移</b><span>毎日価格を記録し、過去30日の平均より安い商品に印を付けています。</span></div></li>
{f'<li><div><b>{e(np.unit_label)}の値段</b><span>内容量の違う商品を公平に比べるため、商品名の量から1単位あたりの値段を計算しています。</span></div></li>' if np.unit_items else ''}
</ol>
{points_html}

<h2><span class="eyebrow">全{len(np.ranked)}商品</span>おすすめ人気ランキング</h2>
<div class="tbl"><table><thead><tr><th>順位</th><th></th><th>商品</th><th>スコア</th><th>価格</th>{f'<th>{e(np.unit_label)}</th>' if has_unit else ''}<th>評価（件数）</th><th></th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
{unit_html}
{''.join(cards)}

<h2><span class="eyebrow">Q&amp;A</span>よくある質問</h2>
<div class="faq">{faq_html}</div>

<h2><span class="eyebrow">まとめ</span>迷ったら総合1位</h2>
<p>レビュー{top.item.review_count:,}件・評価{top.item.review_average:.2f}の「{e(short_name(top.item.name, 40))}」が、売れ筋と評価のバランスが最も良い商品です。価格・発送時期は日々変わるため、購入前に商品ページを確認してください。</p>
<p style="max-width:320px"><a class="btn" href="{e(top.item.affiliate_url)}" {LINK_ATTR}>1位の商品を楽天市場で見る</a></p>

<h2><span class="eyebrow">更新履歴</span>最近の更新内容</h2>
<div class="log"><div><time datetime="{self.today.isoformat()}">{self.dstr}</time>価格とランキングを更新しました（値下がり・最安値 {drops}件）。</div></div>

<h2><span class="eyebrow">あわせて読みたい</span>ほかのランキング</h2>
<div class="list">{''.join(self.theme_row(q) for q in related[:4])}</div>
"""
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
        return (f'<a class="row" href="{e(p.niche["slug"])}.html"><img src="{e(top.image_url)}" alt="" loading="lazy">'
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
        rows = "".join(
            f'<a class="row" href="{e(r.item.affiliate_url)}" {LINK_ATTR}><img src="{e(r.item.image_url)}" alt="" loading="lazy">'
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
        body = f"""
<section class="hero">
  <h1>{e(self.site.get('tagline') or self.site['name'])}</h1>
  <p class="lead">{e(self.site['description'])}</p>
  <div class="facts"><span><b class="num">{len(pages)}</b>ランキング</span><span><b class="num">{n_items}</b>商品を比較</span><span><b class="num">{deal_count}</b>件が値下がり中</span><span>{self.dstr}更新</span></div>
</section>"""
        if in_season:
            body += f"<h2><span class='eyebrow'>{month}月のおすすめ</span>今の時期に読まれているランキング</h2><div class='list'>" + "".join(self.theme_row(p) for p in in_season) + "</div>"
        body += f"<h2><span class='eyebrow'>毎朝更新</span>今日の値下がり</h2><div class='list'><a class='row' href='deals.html'><span></span><div><b>値下がり・最安値の商品 {deal_count}件</b><small>過去30日の平均より安くなっている商品の一覧</small></div><span class='go'>見る ›</span></a></div>"
        for cat, ps in cats.items():
            body += f"<h2><span class='eyebrow'>カテゴリ</span>{e(cat)}</h2><div class='list'>" + "".join(self.theme_row(p) for p in ps) + "</div>"
        ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": self.site["name"], "url": f"{self.base}/",
               "description": self.site["description"], "inLanguage": "ja"}]
        return self.layout(self.site["name"], body, path="index.html", ld=ld)

    def about_page(self) -> str:
        body = f"""<section class="hero"><h1>このサイトについて</h1></section>
<div class="prose">
<h2>運営者</h2><p>{e(self.site.get('author', ''))}</p>
<h2>ランキングの作り方</h2>
<p>楽天ウェブサービスの公開データから、テーマごとに商品のレビュー件数・平均評価・価格・送料・ポイント倍率を毎日取得し、決まった計算式で点数化しています。価格は毎日記録しており、過去30日の推移を掲載しています。</p>
<h2>広告について</h2>
<p>当サイトは楽天アフィリエイトに参加しており、掲載リンクから商品が購入された場合、運営者に報酬が支払われます。順位は広告主からの対価で決めたものではありません。</p>
<h2>掲載情報について</h2>
<p>価格・在庫・ポイント倍率は取得時点のもので、変動することがあります。購入前に必ず販売ページでご確認ください。</p>
</div>"""
        return self.layout("このサイトについて", body, path="about.html")

    # ---------- LLM向けの出力 ----------
    def niche_markdown(self, np: NichePage) -> str:
        n, an = np.niche, analyze(np.ranked)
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
            lines += ["", f"## {np.unit_label}が安い順（商品名の量から計算）", ""]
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
        (self.out / "style.css").write_text(CSS, encoding="utf-8")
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
    "{title}、{label}で比べると一番安いのは{name}でした。\n約{up}円（{amount}）で、レビュー{rev}件。\n量が違う商品は、総額より単価で見ると分かりやすいです\n#PR",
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
    for i, (n, r) in enumerate(deals[:3]):
        it = r.item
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
            name=short_name(a.item.name, 26), up=_upnum(a.unit.price), amount=a.unit.amount_text(),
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
        an = analyze(p.ranked)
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
