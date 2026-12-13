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


def load_tips(today: date) -> list[str]:
    data = json.loads((ROOT / "x_tips.json").read_text(encoding="utf-8"))
    out = []
    for t in data["tips"]:
        if t.get("months") and today.month not in t["months"]:
            continue
        if t.get("until") and today > date.fromisoformat(t["until"]):
            continue
        out.append(t)
    out.sort(key=lambda t: 0 if t.get("until") else 1)   # 期限つき（季節もの）を先に
    return [t["text"] for t in out]


def load_posted(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def recent_keys(posted: list[dict], today: date, days: int = 21) -> set[str]:
    since = (today - timedelta(days=days)).isoformat()
    return {p["key"] for p in posted if p["date"] >= since}


def get_queue(today: date, xcfg: dict, posted: list[dict], qpath: Path) -> list[dict]:
    if qpath.exists():
        return json.loads(qpath.read_text(encoding="utf-8"))
    q = build_queue(today, xcfg, [], load_tips(today), recent_keys(posted, today))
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
    if text_key(text) in recent_keys(posted, today):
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
                   "key": text_key(text), "has_link": target["has_link"], "kind": target["kind"]})
    qpath.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
    posted_path.write_text(json.dumps(posted[-500:], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"投稿しました：https://x.com/i/web/status/{tid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
