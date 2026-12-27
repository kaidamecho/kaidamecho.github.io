"""Xの反応（表示回数など）を記録して、次に何を投稿するかに反映する。

流れ
  1. 投稿したとき：posted.json に投稿の特徴（種類・時間帯・話題・問いかけの有無・長さ）を残す
  2. 24時間後と72時間後：自分の投稿の反応を取る（自分の投稿の読み取りは1件 約$0.001。1日数件なので月数十円）
  3. 毎回の予定づくり：反応のよい話題・書き方を少し多めに出す。まだ試していないものも一定の割合で出す
     （反応のよいものだけに寄せると、ほかを試せなくなるため）

調べた傾向（2026年。公式の数字ではなく、解説記事の多くが一致している点）
  - 外部リンクを本文に入れると表示が大きく減る → 本文にはリンクを入れない
  - 返信（会話）が一番効く → 一部の投稿を問いかけで終える。どちらがよいかは自分の数字で決める
  - 新しい投稿はまず少人数に見せ、反応がよいと広がる → 投稿の時間帯も数字で比べる
数字が少ないうちは決めつけない（各グループ5件以上たまってから差を見る）。
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median

from .xpost import URL_RE, weighted_len

JST = timezone(timedelta(hours=9))
MIN_N = 5            # この件数に満たない比べ方は「まだ分からない」とする
MEASURE_AT_H = (24, 72)
MAX_AGE_D = 29       # 自分の投稿の詳しい数字（クリック等）は30日以内しか取れない
ENGAGE = ("like_count", "reply_count", "retweet_count", "quote_count", "bookmark_count")


# ---------------------------------------------------------------- 特徴

def features(text: str, kind: str, slot: str, topic: str = "", ask: bool = False) -> dict:
    n = weighted_len(text)
    return {"kind": kind, "slot": slot, "topic": topic or "その他", "ask": bool(ask),
            "has_link": bool(URL_RE.search(text)),
            "length": "短い" if n < 120 else ("ふつう" if n < 200 else "長い")}


FEATURE_NAMES = {"kind": "種類", "slot": "時間帯", "topic": "話題", "ask": "問いかけ", "length": "長さ", "has_link": "リンク"}


# ---------------------------------------------------------------- 反応の取得

def _age_h(p: dict, now: datetime) -> float:
    t = datetime.fromisoformat(f"{p['date']}T{p.get('slot', '12:00')}:00").replace(tzinfo=JST)
    return (now - t).total_seconds() / 3600


def due_for_metrics(posted: list[dict], metrics: dict, now: datetime, limit: int = 20) -> list[str]:
    """反応を取る投稿のID。24時間後に1回、72時間後にもう1回。30日を過ぎたら取らない。"""
    out = []
    for p in posted:
        if not p.get("id"):
            continue
        age = _age_h(p, now)
        if age < MEASURE_AT_H[0] or age > MAX_AGE_D * 24:
            continue
        m = metrics.get(p["id"])
        if m is None or (m.get("age_h", 0) < MEASURE_AT_H[1] <= age):
            out.append(p["id"])
    return out[-limit:]


def merge_metrics(metrics: dict, got: dict, posted: list[dict], now: datetime) -> dict:
    ages = {p["id"]: _age_h(p, now) for p in posted if p.get("id")}
    for tid, m in got.items():
        metrics[tid] = {**m, "at": now.date().isoformat(), "age_h": round(ages.get(tid, 0))}
    return metrics


def impressions(m: dict) -> int:
    return int(m.get("impression_count") or 0)


def engagements(m: dict) -> int:
    return sum(int(m.get(k) or 0) for k in ENGAGE)


# ---------------------------------------------------------------- 分析

def measured(posted: list[dict], metrics: dict) -> list[tuple[dict, dict]]:
    return [(p, metrics[p["id"]]) for p in posted if p.get("id") in metrics]


def analyze(posted: list[dict], metrics: dict) -> dict:
    """特徴ごとの表示回数（中央値）と、全体の中央値に対する倍率。"""
    rows = measured(posted, metrics)
    if not rows:
        return {"n": 0, "median": 0, "groups": {}, "best": [], "engage_rate": 0.0}
    base = median(impressions(m) for _, m in rows) or 1
    groups: dict[str, dict] = {}
    for f in FEATURE_NAMES:
        by = defaultdict(list)
        for p, m in rows:
            v = (p.get("features") or {}).get(f, p.get(f))
            if v is None:
                continue
            by[str(v)].append(m)
        groups[f] = {v: {"n": len(ms), "median": median(impressions(m) for m in ms),
                         "lift": round(median(impressions(m) for m in ms) / base, 2),
                         "engage": round(sum(engagements(m) for m in ms) / max(1, sum(impressions(m) for m in ms)), 4)}
                     for v, ms in by.items()}
    total_imp = sum(impressions(m) for _, m in rows)
    best = sorted(((p, m) for p, m in rows), key=lambda x: impressions(x[1]), reverse=True)[:3]
    return {"n": len(rows), "median": base, "groups": groups,
            "best": [{"date": p["date"], "slot": p.get("slot"), "kind": p.get("kind"), "imp": impressions(m),
                      "text": (p.get("text") or "")[:40]} for p, m in best],
            "engage_rate": round(sum(engagements(m) for _, m in rows) / max(1, total_imp), 4)}


def findings(an: dict) -> list[str]:
    """数字から言えること（件数が足りるものだけ）。"""
    out = []
    for f, vals in an.get("groups", {}).items():
        ok = {v: s for v, s in vals.items() if s["n"] >= MIN_N}
        if len(ok) < 2:
            continue
        hi = max(ok, key=lambda v: ok[v]["lift"])
        lo = min(ok, key=lambda v: ok[v]["lift"])
        if ok[hi]["lift"] >= ok[lo]["lift"] * 1.3:
            name = FEATURE_NAMES[f]
            out.append(f"{name}は「{_label(f, hi)}」が「{_label(f, lo)}」より表示が多い"
                       f"（中央値 {ok[hi]['median']:,.0f} 対 {ok[lo]['median']:,.0f}、各{ok[hi]['n']}・{ok[lo]['n']}件）")
    return out


def _label(f: str, v: str) -> str:
    if f in ("ask", "has_link"):
        return "あり" if v == "True" else "なし"
    return v


# ---------------------------------------------------------------- 次の投稿の選び方

def topic_scores(an: dict) -> dict[str, float]:
    """話題ごとの点数。反応の倍率に、試した回数が少ないほど上乗せする（まだ試していない話題も出るように）。"""
    out = {}
    for topic, s in an.get("groups", {}).get("topic", {}).items():
        prior = 2   # 少ない件数で決めつけないよう、平均（倍率1.0）に寄せる
        out[topic] = (s["lift"] * s["n"] + 1.0 * prior) / (s["n"] + prior) + 0.3 / math.sqrt(s["n"] + 1)
    return out


def order_tips(tips: list[dict], an: dict) -> list[dict]:
    """first の付いたものを番号順に最初、次に期限つき（季節もの）。ほかは話題の点数の高い順（同点は元の順）。"""
    sc = topic_scores(an)
    untried = 1.0 + 0.3   # まだ一度も出していない話題の点数
    first = sorted((t for t in tips if t.get("first")), key=lambda t: t["first"])
    tips = [t for t in tips if not t.get("first")]
    dated = [t for t in tips if t.get("until")]
    rest = [t for t in tips if not t.get("until")]
    rest = sorted(rest, key=lambda t: -sc.get(t.get("topic", "その他"), untried))
    return first + dated + rest


def use_ask(an: dict, today: date) -> bool:
    """問いかけで終えるか。数字がたまるまでは日によって交互、たまったら良いほうを4日に3日使う。"""
    g = an.get("groups", {}).get("ask", {})
    yes, no = g.get("True"), g.get("False")
    if yes and no and yes["n"] >= MIN_N and no["n"] >= MIN_N:
        better = yes["lift"] >= no["lift"]
        return better if today.toordinal() % 4 else not better
    return today.toordinal() % 2 == 0


def with_ask(tip: dict, ask: bool) -> str:
    return tip["text"] + ("\n" + tip["ask"] if ask and tip.get("ask") else "")
