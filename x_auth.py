"""Xにログインして、投稿用のトークンを data/x_token.enc に暗号化して保存する（最初に1回だけ）。

  python x_auth.py

ブラウザが開くので、@kaidamecho でログインしていることを確かめてから「許可」を押す。
事前に、developer の User authentication settings のコールバックURIに
  http://127.0.0.1:8765/callback
を追加しておくこと。権限は「投稿の読み書き・自分のプロフィールの読み取り・ログインの継続」だけ（DMは含まない）。
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import secrets
import sys
import threading
import urllib.parse
import webbrowser

from post_x import TOKEN_PATH, load_env, make_store
from rakuten_affi.xpost import AUTH_URL, SCOPES, exchange_code, me

REDIRECT = "http://127.0.0.1:8765/callback"
EXPECTED = "kaidamecho"

for s in (sys.stdout, sys.stderr):
    try:
        s.reconfigure(encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    load_env()
    store = make_store()
    if store is None:
        print(".env に X_CLIENT_ID と X_CLIENT_SECRET を貼ってから実行してください", file=sys.stderr)
        return 1

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": store.cid, "redirect_uri": REDIRECT, "scope": SCOPES,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})

    got: dict = {}
    done = threading.Event()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if not self.path.startswith("/callback"):
                self.send_response(404); self.end_headers(); return
            got.update({k: v[0] for k, v in q.items()})
            msg = "完了しました。このタブは閉じて大丈夫です。" if "code" in got else "許可されませんでした。"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<p style='font:16px sans-serif;margin:40px'>{msg}</p>".encode())
            done.set()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 8765), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("ブラウザでXの許可画面を開きます。@kaidamecho でログインしているか確かめてから「許可」を押してください。")
    print("開かない場合は、次のURLをブラウザに貼ってください：\n" + url)
    webbrowser.open(url)
    if not done.wait(timeout=600):
        print("10分以内に許可されなかったため終了しました", file=sys.stderr)
        return 1
    srv.shutdown()

    if got.get("state") != state or "code" not in got:
        print(f"許可されませんでした：{got.get('error', '不明')}", file=sys.stderr)
        return 1
    tok = exchange_code(store.cid, store.csec, got["code"], verifier, REDIRECT)
    user = me(tok["access_token"])
    if user.get("username", "").lower() != EXPECTED:
        print(f"@{user.get('username')} で許可されました。@{EXPECTED} ではないため保存しません。"
              "ブラウザのXを @kaidamecho に切り替えてから、もう一度実行してください。", file=sys.stderr)
        return 1
    if "tweet.write" not in tok["scope"]:
        print(f"投稿の権限がありません（{tok['scope']}）。アプリの権限を「読み取りと書き込み」にしてください", file=sys.stderr)
        return 1
    store.save(tok)
    print(f"@{user['username']} でログインできました。権限：{tok['scope']}")
    print(f"トークンを暗号化して保存しました：{TOKEN_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
