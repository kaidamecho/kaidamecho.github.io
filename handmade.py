"""手作りの比較ページ（楽天APIなし）。handmade.json の値段から docs と同じ見た目のページを作る。

  python handmade.py               # 確認用に demo_site/handmade へ作る
  python handmade.py --out docs    # 公開用（docs に作る。push すると公開される）

値段・容量は人が楽天市場の商品ページで確かめたもの。1単位あたりの値段はここで計算する。
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from html import escape as e
from pathlib import Path

from rakuten_affi.site import SiteBuilder

ROOT = Path(__file__).resolve().parent
ROOM = "https://room.rakuten.co.jp/kaidamecho/"
AD = 'target="_blank" rel="nofollow sponsored noopener"'
PLAIN = 'target="_blank" rel="nofollow noopener"'


def unit_price(item: dict, page: dict) -> float:
    """1単位あたりの値段。per は「100組あたり」の 100 のような、まとめる数。"""
    return item["price"] / item["amount"] * page.get("per", 1)


def fmt(v: float) -> str:
    return f"{v:.2f}" if v < 10 else (f"{v:.1f}" if v < 100 else f"{v:,.0f}")


def ranked(page: dict) -> list[dict]:
    return sorted(page["items"], key=lambda i: unit_price(i, page))


def link(item: dict) -> tuple[str, str, str]:
    """(URL, 属性, ボタンの文字)。ROOMに載せた商品はROOMへ（広告）、ほかは商品ページへ（広告ではない）。"""
    if item.get("room"):
        return ROOM + item["room"], AD, "ROOMで見る"
    return f"https://item.rakuten.co.jp/{item['key']}/", PLAIN, "楽天で見る"


class HandmadeSite(SiteBuilder):
    NAV = [("index.html", "商品比較一覧"), ("about.html", "このサイトについて")]
    FOOT_LINKS = ""
    HAS_MD = False

    def table(self, page: dict) -> str:
        rows = []
        for i, it in enumerate(ranked(page), 1):
            url, attr, label = link(it)
            notes = "".join(f'<span class="signal">{e(n)}</span>' for n in ["送料無料", *it.get("notes", [])])
            rows.append(f'''<tr role="row">
 <th scope="row" role="rowheader"><span class="rank-number{" first" if i == 1 else ""}">{i}</span></th>
 <td class="product-cell" role="cell"><div class="product-main"><div><span class="product-name">{e(it["name"])}</span><span class="product-shop">{e(it["shop"])}</span><div class="signals">{notes}</div></div></div></td>
 <td class="price-cell" role="cell"><span class="cell-label">価格</span><span class="price-value num">{it["price"]:,}<span class="currency">円</span></span></td>
 <td class="unit-cell" role="cell"><span class="cell-label">{e(page["unit_label"])}</span><span class="unit-value num">約{fmt(unit_price(it, page))}円</span><span class="unit-amount">{e(it["amount_text"])}</span></td>
 <td class="review-cell" role="cell"><span class="review-count num">レビュー{it["reviews"]:,}件</span></td>
 <td class="action-cell" role="cell"><a class="btn" href="{e(url)}" {attr} aria-label="{e(it["name"])}を{label}（新しいタブ）">{label}</a></td>
</tr>''')
        return f'''<div class="table-wrap"><table class="comparison-table" role="table" aria-labelledby="ranking">
 <colgroup><col class="rank-col"><col class="product-col"><col class="price-col"><col class="unit-col"><col class="review-col"><col class="action-col"></colgroup>
 <thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">順</th><th scope="col" role="columnheader">商品名・ショップ</th><th scope="col" role="columnheader">価格</th><th scope="col" role="columnheader">{e(page["unit_label"])}</th><th scope="col" role="columnheader">レビュー</th><th scope="col" role="columnheader">リンク</th></tr></thead>
 <tbody role="rowgroup">{"".join(rows)}</tbody></table></div>'''

    def page_html(self, page: dict, pages: list[dict]) -> str:
        d = date.fromisoformat(page["checked"])
        day = f"{d.year}年{d.month}月{d.day}日"
        best = ranked(page)[0]
        answer = (f"{day}に見た{len(page['items'])}件のうち、{page['unit_label']}がいちばん安かったのは"
                  f"「{best['name']}」で約{fmt(unit_price(best, page))}円（{best['price']:,}円・{best['amount_text']}）。{page['answer']}")
        secs = "".join(f"<h2>{e(h)}</h2>" + "".join(f"<p>{e(x)}</p>" for x in ps) for h, ps in page["sections"])
        faq = "".join(f"<details><summary>{e(q)}</summary><p>{e(a)}</p></details>" for q, a in page["faq"])
        others = "".join(self.row(p) for p in pages if p is not page)
        body = f'''
<nav class="crumb" aria-label="パンくずリスト"><a href="index.html">トップ</a><span aria-hidden="true">›</span><span aria-current="page">{e(page["short"])}</span></nav>
<section class="comparison-head"><div class="comparison-head-text"><h1>{e(page["title"])}</h1>
 <div class="article-meta"><span><time datetime="{page["checked"]}">{day}</time>に値段を確認</span><a href="#method">調べ方</a></div></div>
 <div class="comparison-head-disclosure">{self.disclose()}</div></section>
<p class="answer-line"><b>要点</b>{e(answer)}</p>
<div class="comparison-bar"><h2 id="ranking">{e(page["unit_label"])}が安い順</h2></div>
{self.table(page)}
<p class="table-note">{day}に商品ページで見た値段です。クーポンやポイントは入れていません。離島や一部の地域は、追加の送料がかかることがあります。</p>
<div class="below-grid"><div class="below-main"><div class="prose">{secs}</div>
 <h2 id="faq">よくある質問</h2><div class="faq">{faq}</div></div>
<aside class="rail"><h2 id="method">調べ方</h2><div class="notes-box"><p>楽天市場で検索し、レビューが多い商品を中心に選んで、商品ページで値段・容量・送料を1つずつ確かめました。市場の全商品を調べたものではありません。</p><p>順番は{e(page["unit_label"])}の値段だけで決めています。広告かどうかは関係ありません。</p><p>実際に買って使ったレビューではありません。</p></div>
 <h2>ほかの比較</h2><div class="list">{others}</div></aside></div>'''
        url = f"{self.base}/{page['slug']}.html"
        ld = [{"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
                  {"@type": "ListItem", "position": 1, "name": "トップ", "item": f"{self.base}/"},
                  {"@type": "ListItem", "position": 2, "name": page["short"], "item": url}]},
              {"@context": "https://schema.org", "@type": "Article", "headline": page["title"], "description": answer,
               "datePublished": page["published"], "dateModified": page["checked"], "author": self.author_ld(),
               "publisher": {"@type": "Organization", "name": self.site["name"]}, "mainEntityOfPage": url, "inLanguage": "ja"}]
        return self.layout(page["title"], body, answer[:120], f"{page['slug']}.html", ld)

    def disclose(self) -> str:
        return ('<p class="disclose"><strong>広告</strong>「ROOMで見る」は広告リンクです。購入されると運営者に報酬が入ることがあります。'
                '「楽天で見る」は広告ではありません。</p>')

    def row(self, p: dict) -> str:
        b = ranked(p)[0]
        return (f'<a class="row" href="{p["slug"]}.html"><div><b>{e(p["short"])}</b>'
                f'<small>{e(p["unit_label"])} 約{fmt(unit_price(b, p))}円〜 ／ {len(p["items"])}件を比較</small></div><span class="go">見る ›</span></a>')

    def index_html(self, pages: list[dict]) -> str:
        body = f'''<section class="hero"><h1>楽天の日用品、いくらなら買い？</h1>
<p class="lead">ロール数や本数がちがうと、どれが安いのかわからない。だから「1mあたり」「1Lあたり」にそろえて比べています。値段は商品ページで1つずつ確かめて、調べた日を書いています。</p></section>
{self.disclose()}
<h2>比べたもの</h2><div class="list">{"".join(self.row(p) for p in pages)}</div>
<p class="meta">ほかの買いだめ品は<a href="{ROOM}items" {AD}>楽天ROOM</a>にまとめています（広告）。</p>'''
        ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": self.site["name"], "url": f"{self.base}/", "inLanguage": "ja"}]
        return self.layout("楽天の日用品を1mあたり・1Lあたりで比較", body, DESC, "index.html", ld)

    def about_page(self) -> str:
        body = f'''<section class="hero"><h1>このサイトについて</h1></section><div class="prose">
<h2>運営者</h2><p>{e(self.site["author"])}（<a href="https://x.com/kaidamecho">X</a>・<a href="{ROOM}items" {AD}>楽天ROOM</a>）</p>
<h2>比べ方</h2><p>楽天市場の商品ページで値段・容量・送料を確かめ、同じ量あたりの値段を計算して並べています。レビューが多い商品を中心に選んでいて、市場の全商品を調べたものではありません。買って使った感想ではありません。</p>
<h2>広告について</h2><p>楽天アフィリエイト（楽天ROOM）に参加しています。「ROOMで見る」のリンクから購入されると、運営者に報酬が入ることがあります。並び順は、報酬があるかどうかでは変えていません。</p>
<h2>値段について</h2><p>値段は、各ページに書いた日に見たものです。その後に変わることがあるので、買う前に商品ページでご確認ください。</p></div>'''
        return self.layout("このサイトについて", body, "かいだめ帖の比べ方と、広告についての説明です。", "about.html")


DESC = "楽天市場の日用品と食品を、1mあたり・1Lあたり・1kgあたりの値段で比べるサイト。値段は商品ページで確かめ、調べた日を書いています。"


# 商品写真を載せないので、写真の列をなくす
EXTRA_CSS = """
.product-main{display:block}
.list .row{display:grid;grid-template-columns:minmax(0,1fr) auto}
.comparison-bar{margin-top:24px}
.below-main .prose h2:first-child{margin-top:0}
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="demo_site/handmade")
    out = ROOT / ap.parse_args().out
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    pages = json.loads((ROOT / "handmade.json").read_text(encoding="utf-8"))["pages"]
    sb = HandmadeSite(cfg, out, date.fromisoformat(max(p["checked"] for p in pages)))
    sb.write("index.html", sb.index_html(pages))
    for p in pages:
        sb.write(f"{p['slug']}.html", sb.page_html(p, pages))
    sb.write("about.html", sb.about_page())
    (out / "style.css").write_text((ROOT / "rakuten_affi" / "comparison.css").read_text(encoding="utf-8") + EXTRA_CSS, encoding="utf-8")
    last = {f"{p['slug']}.html": p["checked"] for p in pages}
    urls = "".join(f"<url><loc>{sb.base}/{'' if r == 'index.html' else r}</loc><lastmod>{last.get(r, sb.today.isoformat())}</lastmod></url>" for r in sb.pages)
    (out / "sitemap.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>', encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {sb.base}/sitemap.xml\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    for p in pages:
        print(p["slug"], [(i["name"][:18], fmt(unit_price(i, p))) for i in ranked(p)])
    print(f"完了: {len(sb.pages)}ページ → {out}")


if __name__ == "__main__":
    main()
