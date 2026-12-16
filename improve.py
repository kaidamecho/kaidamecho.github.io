"""週1回の改善レポート：実績を集めて「次に何をすると稼ぎが上がるか」を出す。

使い方:
  python improve.py                  # reports/改善レポート_日付.md を作る
  python improve.py --demo           # デモのデータで試す

材料:
  1. 楽天アフィリエイトの成果CSV … 楽天アフィリエイトの「成果報告」画面からダウンロードして reports/rakuten/ に入れる
  2. 毎日の稼ぎの手がかり … data/signals/日付.json（main.py が毎朝作る。料率・見込み報酬）
  3. Xの投稿記録 … data/posts/posted.json と、取った反応 data/posts/metrics.json
  4. 季節の売れ筋 … trends.json、セール日程 … config.json の sale_events
reports/ は報酬額を含むので GitHub には送らない（.gitignore 済み）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
COLS = {   # 楽天の画面の表記ゆれに強くするため、見出しに含まれる言葉で列を探す
    "date": ["注文日", "成果発生日", "日付", "日時"],
    "item": ["商品名"],
    "shop": ["ショップ", "店舗"],
    "clicks": ["クリック"],
    "count": ["件数", "個数", "成果数"],
    "sales": ["売上", "購入金額", "注文金額"],
    "reward": ["報酬", "成果報酬"],
}


# ---------- 1. 楽天の成果CSV ----------
def read_csv(path: Path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return []
    rows = list(csv.reader(io.StringIO(text)))
    for h, row in enumerate(rows[:10]):
        if any(k in c for c in row for ks in COLS.values() for k in ks):
            header = row
            break
    else:
        return []
    pos = {}
    for key, words in COLS.items():
        for i, c in enumerate(header):
            if any(w in c for w in words) and i not in pos.values():
                # 「報酬」は「報酬率」「料率」を避ける
                if key == "reward" and ("率" in c):
                    continue
                pos[key] = i
                break
    out = []
    for row in rows[h + 1:]:
        if not any(row):
            continue
        rec = {}
        for key, i in pos.items():
            v = row[i].strip() if i < len(row) else ""
            if key in ("clicks", "count", "sales", "reward"):
                v = v.replace(",", "").replace("円", "").replace("¥", "")
                try:
                    v = float(v)
                except ValueError:
                    v = 0.0
            rec[key] = v
        out.append(rec)
    return out


def match_theme(name: str, niches: list[dict]) -> str:
    best, score = "その他", 0
    for n in niches:
        toks = [t for t in n["keyword"].split() if t not in ("送料無料", "まとめ買い", "大容量") and not t.isdigit()]
        hit = sum(1 for t in toks if t in name)
        if hit > score:
            best, score = n["title"], hit
    return best


def section_results(niches: list[dict]) -> tuple[list[str], dict]:
    files = sorted((ROOT / "reports" / "rakuten").glob("*.csv"))
    out = ["## 1. 実績（楽天アフィリエイトの成果CSV）", ""]
    if not files:
        out += ["まだCSVがありません。楽天アフィリエイトの「成果報告」からダウンロードして、",
                "`reports/rakuten/` に入れてください（ファイル名は自由）。入れると、テーマ別の売上・報酬と、",
                "実際の購入率がここに出ます。", ""]
        return out, {}
    rows = [r for f in files for r in read_csv(f)]
    if not rows:
        out += [f"CSVを読めませんでした（{', '.join(f.name for f in files)}）。列の名前が想定と違う可能性があります。"
                "ファイルを見せてもらえれば読み取りを直します。", ""]
        return out, {}
    tot = {k: sum(r.get(k, 0) or 0 for r in rows) for k in ("clicks", "count", "sales", "reward")}
    out += [f"- 読み込んだファイル：{len(files)}件（{len(rows)}行）",
            f"- 報酬 **{tot['reward']:,.0f}円** ／ 売上 {tot['sales']:,.0f}円 ／ 件数 {tot['count']:,.0f}"
            + (f" ／ クリック {tot['clicks']:,.0f}" if tot["clicks"] else "")]
    info = {"reward": tot["reward"]}
    if tot["clicks"] and tot["count"]:
        cvr = tot["count"] / tot["clicks"]
        info["cvr"] = cvr
        out.append(f"- 実際の購入率：**{cvr:.1%}**（見込みの計算では5%と仮定。差が大きければ計算を合わせます）")
    by = defaultdict(lambda: [0.0, 0.0, 0])
    for r in rows:
        t = match_theme(r.get("item", ""), niches)
        by[t][0] += r.get("reward", 0) or 0
        by[t][1] += r.get("sales", 0) or 0
        by[t][2] += 1
    out += ["", "| テーマ | 報酬 | 売上 | 行数 |", "|---|---|---|---|"]
    for t, (rw, sl, c) in sorted(by.items(), key=lambda x: -x[1][0]):
        out.append(f"| {t} | {rw:,.0f}円 | {sl:,.0f}円 | {c} |")
    items = Counter()
    for r in rows:
        items[r.get("item", "")[:40]] += r.get("reward", 0) or 0
    out += ["", "報酬が多かった商品：", *[f"- {n}（{v:,.0f}円）" for n, v in items.most_common(5) if n], ""]
    info["by_theme"] = {t: v[0] for t, v in by.items()}
    info["other_share"] = by["その他"][0] / tot["reward"] if tot["reward"] else 0
    return out, info


# ---------- 2. 稼ぎやすさ（毎日の料率と見込み報酬） ----------
def latest_signals(data_dir: Path) -> tuple[str, dict]:
    files = sorted((data_dir / "signals").glob("*.json"))
    if not files:
        return "", {}
    return files[-1].stem, json.loads(files[-1].read_text(encoding="utf-8"))


def section_signals(data_dir: Path) -> tuple[list[str], dict]:
    day, sig = latest_signals(data_dir)
    out = ["## 2. 稼ぎやすさ（テーマ別）", ""]
    if not sig:
        out += ["まだデータがありません（楽天APIのキーが入ると毎朝たまります）。", ""]
        return out, {}
    th = sorted(sig["themes"], key=lambda t: -t["epc_100"])
    out += [f"{day} のデータ。「100クリックの見込み」＝ 価格×料率×買われやすさ の中央値（推定）。", "",
            "| テーマ | 100クリックの見込み | 料率（中央・最大） | 値下がり | 単価が出せた割合 |", "|---|---|---|---|---|"]
    for t in th:
        rate = f"{t['median_rate']:.0f}%・{t['max_rate']:.0f}%" if t["median_rate"] else "－"
        cov = f"{t['unit_coverage']:.0%}" if t.get("has_unit", True) else "（単価なし）"
        out.append(f"| {t['title']} | {t['epc_100']:,}円 | {rate} | {t['deals']}件 | {cov} |")
    ups = [(t["title"], u) for t in th for u in t["rate_up"]]
    out += ["", "### 料率アップ中の商品（通常の4%を超えるもの）", ""]
    if ups:
        out += ["ランキングの順位は変えずに、ROOMとXで優先して紹介する候補です。", ""]
        out += [f"- {u['rate']:.0f}%｜{title} {u['rank']}位｜{u['name'][:40]}（{u['price']:,}円）" for title, u in ups[:10]]
    else:
        out.append("いまはありません。")
    out.append("")
    return out, {"themes": th, "rate_up": ups}


# ---------- 3. X ----------
def section_x() -> tuple[list[str], dict]:
    """Xの反応。投稿の24時間後・72時間後に post_x.py --metrics が取った数字を読むだけ（ここでは料金はかからない）。"""
    from rakuten_affi import xlearn
    posts_dir = ROOT / "data" / "posts"
    pp, mp = posts_dir / "posted.json", posts_dir / "metrics.json"
    posted = json.loads(pp.read_text(encoding="utf-8")) if pp.exists() else []
    metrics = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
    out = ["## 3. X の反応", ""]
    since = (date.today() - timedelta(days=28)).isoformat()
    recent = [p for p in posted if p["date"] >= since]
    out.append(f"直近4週の投稿：{len(recent)}件（" + "・".join(f"{k} {v}" for k, v in Counter(p.get('kind', '?') for p in recent).items()) + "）"
               if recent else "直近4週の投稿はまだありません。")
    an = xlearn.analyze(posted, metrics)
    kinds = {}
    if not an["n"]:
        out += ["反応の数字はまだありません（投稿の24時間後から自動で記録されます）。", ""]
        return out, {"kinds": kinds, "recent": len(recent), "findings": []}
    out.append(f"反応を取れた投稿：{an['n']}件。表示回数の中央値 {an['median']:,.0f}、反応率（いいね・返信・リポスト・保存 ÷ 表示）{an['engage_rate']:.1%}")
    for f, vals in an["groups"].items():
        if len(vals) < 2:
            continue
        out += ["", f"**{xlearn.FEATURE_NAMES[f]}別**", "", "| | 件数 | 表示（中央値） | 全体比 | 反応率 |", "|---|---|---|---|---|"]
        for v, st in sorted(vals.items(), key=lambda kv: -kv[1]["lift"]):
            out.append(f"| {xlearn._label(f, v)} | {st['n']} | {st['median']:,.0f} | {st['lift']:.2f}倍 | {st['engage']:.1%} |")
        if f == "kind":
            kinds = {v: st["median"] for v, st in vals.items()}
    found = xlearn.findings(an)
    out += ["", "**分かったこと**（各5件以上たまったものだけ）"]
    out += [f"- {x}" for x in found] or ["- まだ件数が足りません。投稿を続けると出てきます"]
    out += ["", "**表示が多かった投稿**"] + [f"- {b['date']} {b['slot']} {b['kind']}：{b['imp']:,}回「{b['text']}…」" for b in an["best"]]
    out.append("")
    return out, {"kinds": kinds, "recent": len(recent), "findings": found}


# ---------- 4. 季節とセール ----------
def section_season(today: date, niches: list[dict], cfg: dict) -> tuple[list[str], list]:
    trends = json.loads((ROOT / "trends.json").read_text(encoding="utf-8"))["seasons"]
    have = " ".join(n["keyword"] + n["title"] for n in niches)
    out = ["## 4. これから来る季節・セール", ""]
    todo = []
    for s in trends:
        start = None
        for add in range(0, 13):
            m = (today.month - 1 + add) % 12 + 1
            if m in s["months"]:
                y = today.year + (today.month - 1 + add) // 12
                start = date(y, m, 1)
                break
        if start is None:
            continue
        # 「おせち {next_year}」の年は、その季節が始まる年に合わせる（12月のレポートなら福袋は翌年）
        s = {**s, "keywords": [k.format(year=start.year, next_year=start.year + 1) for k in s["keywords"]]}
        in_season = today.month in s["months"]
        weeks = (start - today).days / 7
        if not in_season and weeks > s["lead_weeks"]:
            continue
        generic = {"まとめ買い", "送料無料", "セット", "ギフト", "大容量", "定期便"}
        missing = [k for k in s["keywords"]
                   if any(t not in have for t in k.split() if t not in generic and not t.isdigit())]
        state = "今が時期" if in_season else f"{max(0, int(weeks))}週後から"
        out.append(f"- **{s['name']}**（{state}）：{s['note']}")
        if missing:
            out.append(f"  - まだテーマがない候補：{'、'.join(missing)}")
            todo.append((s["name"], missing))
    ev = [e for e in cfg.get("sale_events", []) if e.get("end", "") >= today.isoformat()]
    out += ["", "楽天のセール："]
    if ev:
        out += [f"- {e['name']}：{e['start']} 〜 {e['end']}"
                + ("" if e.get("confirmed") else "（**未確認**。公式ページで確かめて confirmed を true に。それまでサイトには出ません）")
                for e in ev]
    else:
        out.append("- 予定が入っていません。楽天の公式ページで次のセール日程を確認して config.json に入れてください")
    out.append("")
    return out, todo


def room_switch(today: date, niches: list[dict]) -> list[str]:
    """来月にコレクションの入れ替えが要るもの（季節が終わる・入れる先が変わる）。"""
    from rakuten_affi.room import collection_name
    nxt = date(today.year + today.month // 12, today.month % 12 + 1, 1)
    moves: dict[tuple, list[str]] = {}
    ends: list[str] = []
    for n in niches:
        if not n.get("room_collection") or not n.get("enabled", True):
            continue
        now, then = collection_name(n, today), collection_name(n, nxt)
        m = n.get("season_months") or []
        if now != then:
            moves.setdefault((now, then), []).append(n["title"].replace("ランキング", "").strip())
        elif m and today.month in m and nxt.month not in m and now not in ends:
            ends.append(now)
    out = [f"{nxt.month}月から「{then}」へ入れる（{'、'.join(ts)}）。「{now}」は締め切り後に新しい投稿を止める"
           for (now, then), ts in moves.items()]
    out += [f"「{c}」は{today.month}月で時期が終わる。{nxt.month}月からは新しい投稿を止め、コレクションは翌年用に残す" for c in ends]
    return out


def section_room(today: date, niches: list[dict] | None = None) -> list[str]:
    from rakuten_affi.room import load_posted
    posted = load_posted(ROOT / "data" / "room_posted.json")
    sw = room_switch(today, niches or [])
    head = ["## 5. 楽天ROOM", "", f"投稿済み：{sum(1 for x in posted if not x.get('deleted'))}件（削除済み{sum(1 for x in posted if x.get('deleted'))}件は別。data/room_posted.json）。下書きは毎日の data/posts/日付.txt に出ます。", ""]
    if sw:
        head += ["来月の入れ替え：", *[f"- {x}" for x in sw], ""]
    return head + ["### ランクの条件（毎月）", "",
            "Bランク以上で報酬に+1%（Aは+2%、Sは+3%）が付くと紹介されています（条件は変わることがあるので公式で確認）。",
            f"{today.month}月にやること：",
            "- [ ] オリジナル写真（自分で撮った写真）で1件以上投稿",
            "- [ ] ほかの人の投稿に「いいね」",
            "- [ ] 気になる人をフォロー",
            "- [ ] ROOMで検索",
            "- [ ] 料率アップ中の商品（上の2.）をコレクションに追加", ""]


def actions(res: dict, sig: dict, xinfo: dict, season_todo: list) -> list[str]:
    acts = []
    if not res:
        acts.append("楽天アフィリエイトの成果CSVを `reports/rakuten/` に入れる（実績がないと改善の判断ができない）")
    if sig.get("rate_up"):
        t, u = sig["rate_up"][0]
        acts.append(f"料率{u['rate']:.0f}%の「{u['name'][:30]}」（{t}）をROOMで紹介する")
    if sig.get("themes"):
        top = sig["themes"][0]
        acts.append(f"見込みが一番高い「{top['title']}」のページに、自分の言葉の『ひとこと』を足す（niches.json の comment）")
        low = [t for t in sig["themes"] if t.get("has_unit") and t["unit_coverage"] < 0.5]
        if low:
            acts.append(f"「{low[0]['title']}」は単価を出せた商品が{low[0]['unit_coverage']:.0%}。キーワードを量の書いてある商品が出やすい形に見直す")
    if res.get("other_share", 0) > 0.3:
        acts.append(f"報酬の{res['other_share']:.0%}が既存テーマ以外の商品から。売れている商品を見て新しいテーマを作る")
    for name, kws in season_todo[:2]:
        acts.append(f"「{name}」のテーマを作る（候補：{kws[0]}）")
    if xinfo.get("findings"):   # 話題・問いかけの割合は post_x が自動で寄せる。時間帯は手で変える
        acts.append("X：" + xinfo["findings"][0] + "。時間帯の差なら config.json の x.slots と post-x.yml の時刻を合わせて変える")
    elif xinfo.get("kinds"):
        best = max(xinfo["kinds"], key=xinfo["kinds"].get)
        acts.append(f"Xは「{best}」の投稿の反応が一番。この種類の割合を増やす")
    return acts[:6]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    sys.path.insert(0, str(ROOT))
    from main import load_config, load_env
    load_env(ROOT / ".env")
    cfg = load_config()
    niches = [n for n in json.loads((ROOT / "niches.json").read_text(encoding="utf-8"))["niches"] if n.get("enabled", True)]
    today = date.today()
    data_dir = ROOT / ("data_demo" if a.demo else "data")

    r_lines, res = section_results(niches)
    s_lines, sig = section_signals(data_dir)
    x_lines, xinfo = section_x()
    t_lines, todo = section_season(today, niches, cfg)
    acts = actions(res, sig, xinfo, todo)

    doc = [f"# 改善レポート {today.isoformat()}", "",
           "## 今週やること（上ほど効果が大きい見込み）", "",
           *[f"{i}. {t}" for i, t in enumerate(acts, 1)], "",
           *r_lines, *s_lines, *x_lines, *t_lines, *section_room(today, niches),
           f"_作成：{datetime.now().strftime('%Y-%m-%d %H:%M')}。見込みの数字は推定です。_"]
    out = ROOT / "reports" / f"改善レポート_{today.isoformat()}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    (ROOT / "reports" / "rakuten").mkdir(exist_ok=True)
    out.write_text("\n".join(doc) + "\n", encoding="utf-8")
    print(f"改善レポート：{out}")
    print("今週やること：")
    for i, t in enumerate(acts, 1):
        print(f"  {i}. {t}")


if __name__ == "__main__":
    main()
