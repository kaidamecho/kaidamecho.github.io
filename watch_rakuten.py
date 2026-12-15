"""楽天ウェブサービスの管理画面（アプリIDとアクセスキーを作る画面）の再開を見張る。

2026年11月9日から管理画面が止まっていて、新しいキーが作れない（公式ブログで「復旧時期：未定」）。
毎日1回、次の2つを確かめ、変化があったら知らせる。
  1. 管理画面 https://webservice.rakuten.co.jp/ が開けるか（止まっている間は 503）
  2. 公式ブログ https://rakuten-webservice.tumblr.com/ にいちばん新しいお知らせが増えたか

  python watch_rakuten.py          確かめて data/rakuten_portal.json に記録する
  python watch_rakuten.py --show   記録を表示するだけ

GitHub Actions（watch-rakuten.yml）では、変化があったときにリポジトリの Issue を作る。
Issue ができると GitHub からメールが届く。ネットワークの失敗では知らせない（誤報を防ぐ）。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "rakuten_portal.json"
PORTAL = "https://webservice.rakuten.co.jp/"
BLOG = "https://rakuten-webservice.tumblr.com/"
UA = "Mozilla/5.0 (compatible; site-status-check)"
JST = timezone(timedelta(hours=9))
GOOD_WORDS = ("再開", "復旧", "ご利用いただけるようになりました", "available again", "restored", "resumed")

for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except Exception:
        pass


def fetch(url: str) -> tuple[int, str]:
    """(HTTPの状態コード, 本文)。つながらなければ (0, "")。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


def latest_post(page: str) -> str:
    """公式ブログのいちばん上の日本語のお知らせの見出し（【メンテナンス】… のような形）。"""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page))
    for line in (ln.strip() for ln in text.splitlines()):
        if line.startswith("【") and "】" in line and len(line) < 120:
            return line
    return ""


def judge(prev: dict, portal: int, post: str) -> list[str]:
    """前回の記録と比べて、知らせることの一覧（なければ空）。"""
    msgs = []
    if portal == 200 and prev.get("portal_status") != 200:
        msgs.append(f"管理画面 {PORTAL} が開けるようになりました（前回の状態：{prev.get('portal_status', '未記録')}）。"
                    "アプリIDとアクセスキーを作れるか確かめてください。")
    if post and prev.get("blog_latest") and post != prev["blog_latest"]:
        good = any(w in post for w in GOOD_WORDS)
        msgs.append(f"公式ブログに新しいお知らせ：「{post}」" + ("（再開のお知らせの可能性が高いです）" if good else ""))
    return msgs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    prev = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if a.show:
        print(json.dumps(prev, ensure_ascii=False, indent=1))
        return 0

    portal, _ = fetch(PORTAL)
    code, page = fetch(BLOG)
    post = latest_post(page) if code == 200 else ""
    msgs = judge(prev, portal, post)

    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    # 毎日のコミットを増やさないよう、確かめた時刻は残さない（状態が変わった時だけファイルが変わる）
    state = {
        "_説明": "楽天ウェブサービスの管理画面の見張り（watch_rakuten.py）。503 の間は新しいキーを作れない。公式の停止開始は 2026-11-09 00:00。",
        "portal_status": portal or prev.get("portal_status"),   # つながらなかった日は前回の値を残す
        "blog_latest": post or prev.get("blog_latest", ""),
        "notified": prev.get("notified", []) + ([{"at": now, "msgs": msgs}] if msgs else []),
    }
    if state["portal_status"] == 200:
        state["reopened"] = prev.get("reopened") or now
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    print(f"{now} 管理画面：{portal or 'つながらず'} ／ 公式ブログの最新：{post or '取得できず'}")
    for m in msgs:
        print("★ " + m)

    out = os.environ.get("GITHUB_OUTPUT")   # Actions では Issue を作るかどうかを次の手順に渡す
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"notify={'true' if msgs else 'false'}\n")
        if msgs:
            (ROOT / "data" / "rakuten_portal_notice.md").write_text(
                "\n\n".join(msgs) + "\n\n（watch_rakuten.py が自動で作った Issue です。確認したら閉じてください）\n",
                encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
