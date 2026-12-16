"""Xへの自動投稿。1回の実行で「時間になった投稿」を最大1件だけ出す。

  python post_x.py            予定どおり投稿（config の x.enabled が false なら投稿せず表示だけ）
  python post_x.py --dry-run  投稿せず、次に出る予定の文と確認結果を表示
  python post_x.py --show     今日の予定表を表示

予定表は data/posts/日付.json。main.py が毎朝作る。まだ無い日（楽天のキー登録前など）は、
x_tips.json の役立ち投稿だけで作る。投稿済みの記録は data/posts/posted.json。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from rakuten_affi import xlearn  # noqa: E402
from rakuten_affi.xpost import TokenStore, XClient, build_queue, check_post, text_key  # noqa: E402

JST = timezone(timedelta(hours=9))
GRACE_MIN = 180          # 予定時刻から3時間を過ぎた投稿は出さない（時間外の連投を防ぐ）
DEFAULT_BANNED = ["絶対", "最強", "誰でも稼", "必ず儲", "使ってみた"]

for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except Exception:
        pass


def load_env():
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def load_tips(today: date) -> list[dict]:
    data = json.loads((ROOT / "x_tips.json").read_text(encoding="utf-8"))
    out = []
    for t in data["tips"]:
        if t.get("months") and today.month not in t["months"]:
            continue
        if t.get("until") and today > date.fromisoformat(t["until"]):
            continue
        out.append(t)
    return out


def tip_items(today: date, posted: list[dict] | None = None, metrics: dict | None = None) -> list[dict]:
    """予定表に入れる役立ち投稿。反応のよい話題を先に、問いかけで終えるかは xlearn が決める。"""
    an = xlearn.analyze(posted or [], metrics if metrics is not None else load_metrics())
    ask = xlearn.use_ask(an, today)
    return [{"text": xlearn.with_ask(t, ask), "topic": t.get("topic", "その他"),
             "ask": bool(ask and t.get("ask")),
             "base_key": t.get("id") or text_key(t["text"])}   # id は書き直しても変わらない連投防止の目印
            for t in xlearn.order_tips(load_tips(today), an)]


METRICS_PATH = ROOT / "data" / "posts" / "metrics.json"


def load_metrics() -> dict:
    return json.loads(METRICS_PATH.read_text(encoding="utf-8")) if METRICS_PATH.exists() else {}


def collect_metrics(posted: list[dict], now: datetime, live: bool) -> int:
    """24時間後・72時間後の反応を取って metrics.json に足す。"""
    metrics = load_metrics()
    ids = xlearn.due_for_metrics(posted, metrics, now)
    if not ids:
        print("反応を取る投稿はありません")
        return 0
    if not live:
        print(f"反応を取る予定：{len(ids)}件（確認のみ）")
        return 0
    store = make_store()
    if store is None:
        print("Xの鍵がないので反応を取れません", file=sys.stderr)
        return 1
    try:
        got = XClient(store).metrics(ids)
    except Exception as e:   # 取れなくても投稿には影響させない
        print(f"反応を取れませんでした：{e}", file=sys.stderr)
        return 0
    METRICS_PATH.write_text(json.dumps(xlearn.merge_metrics(metrics, got, posted, now), ensure_ascii=False, indent=1),
                            encoding="utf-8")
    print(f"反応を記録しました：{len(got)}件")
    return 0


def load_posted(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def recent_keys(posted: list[dict], today: date, days: int = 21) -> set[str]:
    since = (today - timedelta(days=days)).isoformat()
    return {p["key"] for p in posted if p["date"] >= since}


def get_queue(today: date, xcfg: dict, posted: list[dict], qpath: Path) -> list[dict]:
    if qpath.exists():
        return json.loads(qpath.read_text(encoding="utf-8"))
    q = build_queue(today, xcfg, [], tip_items(today, posted), recent_keys(posted, today))
    qpath.parent.mkdir(parents=True, exist_ok=True)
    qpath.write_text(json.dumps(q, ensure_ascii=False, indent=1), encoding="utf-8")
    return q


TOKEN_PATH = ROOT / "data" / "x_token.enc"   # 暗号化して保存（公開リポジトリに置いても中身は読めない）


def make_store() -> TokenStore | None:
    cid, csec, key = (os.environ.get(k, "") for k in ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_TOKEN_KEY"))
    if not (cid and csec and key):
        return None
    return TokenStore(TOKEN_PATH, key, cid, csec)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--at", help="時刻を指定して試す（例 12:30）。確認用")
    ap.add_argument("--metrics", action="store_true", help="24時間後・72時間後の反応を取って記録する（1件 約$0.001）")
    a = ap.parse_args()

    load_env()
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    xcfg = cfg.get("x", {})
    banned = xcfg.get("banned_words", DEFAULT_BANNED)
    now = datetime.now(JST)
    if a.at:
        h, m = map(int, a.at.split(":"))
        now = now.replace(hour=h, minute=m)
    today = now.date()

    posts_dir = ROOT / "data" / "posts"
    posted_path = posts_dir / "posted.json"
    qpath = posts_dir / f"{today.isoformat()}.json"
    posted = load_posted(posted_path)
    if a.metrics:
        return collect_metrics(posted, now, xcfg.get("enabled", False) and xcfg.get("collect_metrics", True) and not a.dry_run)
    queue = get_queue(today, xcfg, posted, qpath)

    if a.show:
        print(f"{today} の予定（{len(queue)}件）")
        for q in queue:
            print(f"\n[{q['slot']}] {q['kind']} / {q['status']}")
            print(q["text"])
        return 0

    hhmm = now.strftime("%H:%M")
    due = [q for q in queue if q["status"] == "pending" and q["slot"] <= hhmm]
    if not due:
        print(f"{hhmm} 時点で出す投稿はありません")
        return 0
    target = due[-1]
    late = (now - now.replace(hour=int(target["slot"][:2]), minute=int(target["slot"][3:]))).total_seconds() / 60
    live = xcfg.get("enabled", False) and not a.dry_run and not a.at

    # 古い予定は飛ばす（PCを起動していなかった時などに、まとめて出さない）
    for q in due[:-1]:
        if live:
            q["status"] = "skipped"
    if late > GRACE_MIN:
        print(f"[{target['slot']}] は予定から{int(late)}分過ぎているので出しません")
        if live:
            target["status"] = "skipped"
            qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0

    text = target["text"]
    probs = check_post(text, banned)
    key = target.get("base_key") or text_key(text)
    if key in recent_keys(posted, today):
        probs.append("21日以内に同じ文面を投稿済み")
    sent_today = [p for p in posted if p["date"] == today.isoformat()]
    if len(sent_today) >= int(xcfg.get("max_posts_per_day", 3)):
        probs.append("今日の上限に達している")
    if target["has_link"] and sum(p.get("has_link", False) for p in sent_today) >= int(xcfg.get("max_link_posts_per_day", 1)):
        probs.append("今日のリンク付き投稿の上限に達している")

    print(f"[{target['slot']}] {target['kind']}{'（リンク付き）' if target['has_link'] else ''}")
    print(text)
    print("-" * 20)
    if probs:
        print("出しません：" + "／".join(probs))
        if live:
            target["status"] = "blocked"
            qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    if not live:
        why = "--dry-run" if a.dry_run or a.at else "config の x.enabled が false"
        print(f"確認のみ（{why}）。実際には投稿していません")
        return 0

    store = make_store()
    if store is None:
        print("X_CLIENT_ID / X_CLIENT_SECRET / X_TOKEN_KEY が .env（または GitHub Secrets）にありません", file=sys.stderr)
        return 1
    try:
        tid = XClient(store).post(text)
    except Exception as e:
        print(f"投稿に失敗：{e}", file=sys.stderr)
        target["status"] = "failed"
        qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
        return 1
    target["status"] = "posted"
    target["id"] = tid
    posted.append({"date": today.isoformat(), "slot": target["slot"], "id": tid,
                   "key": key, "has_link": target["has_link"], "kind": target["kind"], "text": text,
                   "features": xlearn.features(text, target["kind"], target["slot"],
                                               target.get("topic", ""), target.get("ask", False))})
    qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
    posted_path.write_text(json.dumps(posted[-500:], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"投稿しました：https://x.com/i/web/status/{tid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
