"""楽天アフィリエイト 自動ランキングサイト生成ツール

使い方:
  python main.py --demo                 # APIキーなしでダミーデータで試す
  python main.py --demo --backfill 14   # ダミーで14日分の価格履歴を作って値下がり機能も試す
  python main.py                        # 本番（楽天APIから取得 → docs/ にサイト生成）
  python main.py --only furusato-kani   # 1テーマだけ
  python main.py --check                # APIキーの疎通確認だけ
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from rakuten_affi.api import RakutenAPIError, RakutenClient
from rakuten_affi.demo import demo_items
from rakuten_affi.scoring import rank
from rakuten_affi.room import load_posted as load_room_posted
from rakuten_affi.site import NichePage, RankedItem, SiteBuilder, dump_json, sns_drafts, x_candidates
from rakuten_affi.xpost import build_queue
from rakuten_affi.earnings import theme_signals
from rakuten_affi.store import Store

ROOT = Path(__file__).resolve().parent
ROOM_LEDGER = ROOT / "data" / "room_posted.json"   # 楽天ROOMに投稿済みの商品（下書きで二度出さない）


def load_env(path: Path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


def load_config() -> dict:
    p = ROOT / "config.json"
    if not p.exists():
        p = ROOT / "config.example.json"
        print("※ config.json がないため config.example.json を使います", file=sys.stderr)
    cfg = json.loads(p.read_text(encoding="utf-8"))
    r = cfg["rakuten"]
    r["application_id"] = os.environ.get("RAKUTEN_APPLICATION_ID") or r.get("application_id", "")
    r["access_key"] = os.environ.get("RAKUTEN_ACCESS_KEY") or r.get("access_key", "")
    r["affiliate_id"] = os.environ.get("RAKUTEN_AFFILIATE_ID") or r.get("affiliate_id", "")
    return cfg


def make_client(cfg: dict) -> RakutenClient:
    r = cfg["rakuten"]
    return RakutenClient(
        r["application_id"], r["access_key"], r["affiliate_id"],
        referer=r.get("referer", ""), search_endpoint=r.get("search_endpoint", ""),
        access_key_in=r.get("access_key_in", "both"),
        interval=float(r.get("request_interval_sec", 1.6)))


def fetch(niche, client, demo, day, hits):
    if demo:
        return demo_items(niche, day)
    return client.search(niche["keyword"], hits=hits, sort="-reviewCount",
                         min_price=niche.get("min_price"), max_price=niche.get("max_price"),
                         genre_id=niche.get("genre_id"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="ダミーデータで実行")
    ap.add_argument("--backfill", type=int, default=0, help="(デモ用) 過去N日分の価格履歴を作る")
    ap.add_argument("--only", help="指定slugのテーマだけ処理")
    ap.add_argument("--check", action="store_true", help="API疎通確認のみ")
    ap.add_argument("--out", help="出力先フォルダ（既定: config の build.output_dir）")
    args = ap.parse_args()
    for s in (sys.stdout, sys.stderr):  # Windowsのコンソールで記号が文字化け/例外にならないように
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass

    load_env(ROOT / ".env")
    cfg = load_config()
    build = cfg["build"]
    niches = json.loads((ROOT / "niches.json").read_text(encoding="utf-8"))["niches"]
    niches = [n for n in niches if n.get("enabled", True) and (not args.only or n["slug"] == args.only)]

    client = None
    if not args.demo:
        try:
            client = make_client(cfg)
            if args.check:
                items = client.search("ミネラルウォーター", hits=3)
                print(f"OK: {len(items)}件取得")
                for it in items:
                    print(f"  {it.price:>7,}円 ★{it.review_average} ({it.review_count}件) {it.name[:40]}")
                    print(f"    リンク: {it.affiliate_url[:90]}")
                if items and "afl.rakuten" not in items[0].affiliate_url:
                    print("⚠ アフィリエイトリンクになっていません。RAKUTEN_AFFILIATE_ID を設定してください。")
                return
        except RakutenAPIError as ex:
            sys.exit(f"楽天APIエラー: {ex}")

    today = date.today()
    out_dir = Path(args.out) if args.out else ROOT / build.get("output_dir", "docs")
    if args.demo:
        out_dir = Path(args.out) if args.out else ROOT / "demo_site"
    data_dir = ROOT / ("data_demo" if args.demo else "data")
    store = Store(data_dir / "prices.sqlite")

    # (デモ) 過去の価格履歴を作る
    for back in range(args.backfill, 0, -1):
        d = today - timedelta(days=back)
        for n in niches:
            store.save(n["slug"], demo_items(n, d), d)

    pages: list[NichePage] = []
    errors = 0
    for n in niches:
        try:
            items = fetch(n, client, args.demo, today, int(cfg["rakuten"].get("hits", 30)))
        except RakutenAPIError as ex:
            print(f"✗ {n['slug']}: {ex}", file=sys.stderr)
            errors += 1
            continue
        store.save(n["slug"], items, today)
        ranked = [RankedItem(it, sc,
                             store.price_stats(it.item_code, build.get("price_history_days", 30), today),
                             store.history(it.item_code))
                  for it, sc in rank(items, n.get("min_reviews", 0), build.get("top_n", 10))]
        if not ranked:
            print(f"- {n['slug']}: 条件に合う商品なし（min_reviews/min_price を緩めてください）")
            continue
        pages.append(NichePage(n, ranked))
        print(f"✓ {n['slug']}: {len(items)}件取得 → TOP{len(ranked)}  1位 {ranked[0].item.name[:30]}")

    if not pages:
        sys.exit("生成できるページがありませんでした。")

    sb = SiteBuilder(cfg, out_dir, today, demo=args.demo)
    for p in pages:
        sb.write(f"{p.niche['slug']}.html", sb.niche_page(p, pages))
    deals_html, deals = sb.deals_page(pages, float(build.get("price_drop_threshold", 0.10)))
    sb.write("deals.html", deals_html)
    sb.write("index.html", sb.index_page(pages, len(deals)))
    sb.write("about.html", sb.about_page())
    sb.finish(pages, deals)

    (data_dir / "posts").mkdir(parents=True, exist_ok=True)
    (data_dir / "posts" / f"{today.isoformat()}.txt").write_text(
        sns_drafts(pages, deals, cfg["site"], today, load_room_posted(ROOM_LEDGER)), encoding="utf-8")
    dump_json(pages, data_dir / "latest.json")
    sig_dir = data_dir / "signals"
    sig_dir.mkdir(parents=True, exist_ok=True)
    (sig_dir / f"{today.isoformat()}.json").write_text(
        json.dumps(theme_signals(pages, deals), ensure_ascii=False, indent=1), encoding="utf-8")
    store.close()

    # Xの自動投稿の予定表（post_x.py が時間になったら1件ずつ出す）
    import post_x
    qpath = data_dir / "posts" / f"{today.isoformat()}.json"
    started = qpath.exists() and any(q["status"] != "pending" for q in json.loads(qpath.read_text(encoding="utf-8")))
    if not started:
        posted = post_x.load_posted(data_dir / "posts" / "posted.json")
        cands = [c for c in x_candidates(pages, deals, cfg["site"], today) if not c.get("draft_only")]
        queue = build_queue(today, cfg.get("x", {}), cands, post_x.tip_items(today, posted),
                            post_x.recent_keys(posted, today))
        qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n完了: {len(pages)}ページ / 値下がり{len(deals)}件 → {out_dir}")
    print(f"SNS下書き: {data_dir / 'posts' / (today.isoformat() + '.txt')}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
