"""X（旧Twitter）への自動投稿。公式API v2（POST /2/tweets、OAuth 2.0 ユーザー認証）を標準ライブラリだけで呼ぶ。

料金（2026年、第三者の料金表による。課金前に公式で確認すること）：
  リンクなしの投稿 1件 約$0.015、URLを含む投稿 1件 約$0.20。
  → リンク付きは1日の上限を設定で決める（max_link_posts_per_day）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

API_URL = "https://api.x.com/2/tweets"
URL_RE = re.compile(r"https?://\S+")


# ---------------------------------------------------------------- 文字数

def weighted_len(text: str) -> int:
    """Xの文字数の数え方：URLは23、ラテン文字など一部は1、日本語などそれ以外は2。上限280。"""
    n = 0
    for part in URL_RE.split(text):
        for ch in unicodedata.normalize("NFC", part):
            c = ord(ch)
            light = (c <= 0x10FF or 0x2000 <= c <= 0x200D or 0x2010 <= c <= 0x201F
                     or 0x2032 <= c <= 0x2037)
            n += 1 if light else 2
    return n + 23 * len(URL_RE.findall(text))


def check_post(text: str, banned: list[str]) -> list[str]:
    """投稿前の確認。問題があれば理由の一覧を返す（空なら投稿してよい）。"""
    probs = []
    if not text.strip():
        probs.append("本文が空")
    if weighted_len(text) > 280:
        probs.append(f"長すぎる（{weighted_len(text)}/280）")
    if URL_RE.search(text) and "#PR" not in text:
        probs.append("リンク付きなのに #PR がない")
    if len(URL_RE.findall(text)) > 1:
        probs.append("リンクが2本以上")
    for w in banned:
        if w in text:
            probs.append(f"使わない言葉「{w}」")
    return probs


def text_key(text: str) -> str:
    """同じ文面の連投を防ぐための指紋（URLと数字を除いて比べる）。"""
    t = URL_RE.sub("", text)
    t = re.sub(r"[\d,，.]+", "#", t)
    return hashlib.sha1(re.sub(r"\s+", "", t).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 予定表

def build_queue(today: date, xcfg: dict, candidates: list[dict], tips: list,
                recent_keys: set[str]) -> list[dict]:
    """その日の投稿予定を作る。candidates は site.x_candidates() の結果（リンク付き・リンクなし）。
    慣らし期間（warmup_until まで）はリンクなしの役立ち投稿だけにする。"""
    slots = xcfg.get("slots", ["07:40", "12:20", "20:30"])[: int(xcfg.get("max_posts_per_day", 3))]
    max_link = int(xcfg.get("max_link_posts_per_day", 1))
    warm = xcfg.get("warmup_until")
    in_warmup = bool(warm) and today <= date.fromisoformat(warm)
    if in_warmup:   # 慣らし期間は1日1〜2件だけ（出しすぎると宣伝用に見える）
        slots = slots[-int(xcfg.get("warmup_posts_per_day", 1)):]

    # 役立ち投稿は x_tips.json の上から順（期限つきのものが先）。最近出したものは飛ばす
    # tips は文字列か {"text", "topic", "ask"}（xlearn で並べ替え・問いかけの有無を決めたもの）
    tips = [t if isinstance(t, dict) else {"text": t} for t in tips]
    tip_iter = iter([t for t in tips if (t.get("base_key") or text_key(t["text"])) not in recent_keys])
    if max_link <= 0:   # 本文にリンクを入れない設定：リンク付きの候補はURLを外して、プロフィールへ案内する
        candidates = [dict(c, has_link=False, text=_unlink(c["text"])) if c["has_link"] else c for c in candidates]
    links = [c for c in candidates if c["has_link"] and text_key(c["text"]) not in recent_keys]
    nolinks = [c for c in candidates if not c["has_link"] and text_key(c["text"]) not in recent_keys]

    # 並び：朝＝役立ち、昼＝値下がり（リンク）、夜＝ランキング（リンクなし）→足りなければ役立ち
    plan = []
    for i, slot in enumerate(slots):
        item = None
        if not in_warmup:
            if slot == slots[1 % len(slots)] and len(slots) > 1 and links and max_link > 0:
                item = links.pop(0)
                max_link -= 1
            elif len(slots) > 2 and slot == slots[2] and nolinks:
                item = nolinks.pop(0)
        if item is None:
            t = next(tip_iter, None)
            if t is None:
                continue
            item = {"kind": "tip", "has_link": False, **t}
        plan.append({"slot": slot, **item, "status": "pending"})
    return plan


def _unlink(text: str) -> str:
    t = re.sub(r"\n?" + URL_RE.pattern, "", text).rstrip()
    lines = t.split("\n")
    tail = lines.pop() if lines and lines[-1].strip() == "#PR" else ""
    return "\n".join([*lines, "比較表はプロフィールのリンクから", tail]).rstrip()


# ---------------------------------------------------------------- 認証（OAuth 2.0 ユーザー認証）
# 2026年12月1日以降に作ったアプリは OAuth 1.0a が使えないため、OAuth 2.0（PKCE）で認証する。
# アクセストークンは約2時間で切れ、リフレッシュトークンは使うたびに新しいものに変わる。
# そのため最新のトークンを data/x_token.enc に暗号化して保存し、GitHub Actions でも共有する。

AUTH_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
ME_URL = "https://api.x.com/2/users/me"
SCOPES = "tweet.read tweet.write users.read offline.access"


def _keys(secret: str) -> tuple[bytes, bytes]:
    k = hashlib.sha256(("kaidamecho-x-token:" + secret).encode()).digest()
    return hmac.new(k, b"enc", hashlib.sha256).digest(), hmac.new(k, b"mac", hashlib.sha256).digest()


def seal(data: dict, secret: str) -> str:
    """標準ライブラリだけの暗号化（HMAC-SHA256 のカウンタ方式で鍵の流れを作り XOR、改ざん検知つき）。"""
    ek, mk = _keys(secret)
    nonce = secrets.token_bytes(16)
    plain = json.dumps(data).encode()
    stream = b"".join(hmac.new(ek, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                      for i in range(len(plain) // 32 + 1))
    ct = bytes(a ^ b for a, b in zip(plain, stream))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()
    return json.dumps({"v": 1, "n": base64.b64encode(nonce).decode(),
                       "c": base64.b64encode(ct).decode(), "t": base64.b64encode(tag).decode()})


def unseal(blob: str, secret: str) -> dict:
    ek, mk = _keys(secret)
    d = json.loads(blob)
    nonce, ct, tag = (base64.b64decode(d[k]) for k in ("n", "c", "t"))
    if not hmac.compare_digest(tag, hmac.new(mk, nonce + ct, hashlib.sha256).digest()):
        raise RuntimeError("トークンファイルを開けません（X_TOKEN_KEY が違うか、ファイルが壊れています）")
    stream = b"".join(hmac.new(ek, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
                      for i in range(len(ct) // 32 + 1))
    return json.loads(bytes(a ^ b for a, b in zip(ct, stream)))


def _request(url: str, data: bytes | None = None, headers: dict | None = None, method: str = "GET") -> dict:
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": "kaidamecho-bot/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        hint = {
            400: "認証の情報が合っていません。ログインをやり直してください（python x_auth.py）",
            401: "トークンが無効です。ログインをやり直してください（python x_auth.py）",
            402: "クレジット残高が足りない可能性があります（Developer Consoleで確認）",
            403: "権限が足りないか、同じ文面の重複投稿の可能性があります",
            429: "回数制限です。しばらく待ってください",
        }.get(e.code, "")
        raise RuntimeError(f"X API {e.code}: {hint}\n{detail}") from None


def _basic(client_id: str, client_secret: str) -> str:
    return "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()


def exchange_code(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> dict:
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                                   "code_verifier": verifier, "client_id": client_id}).encode()
    tok = _request(TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                     "Authorization": _basic(client_id, client_secret)}, "POST")
    return _stamp(tok)


def _stamp(tok: dict) -> dict:
    return {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token", ""),
            "expires_at": int(time.time()) + int(tok.get("expires_in", 7200)), "scope": tok.get("scope", "")}


class TokenStore:
    """data/x_token.enc の読み書きと、期限切れ前の自動更新。"""

    def __init__(self, path, key: str, client_id: str, client_secret: str):
        self.path, self.key, self.cid, self.csec = path, key, client_id, client_secret

    def load(self) -> dict:
        if not self.path.exists():
            raise RuntimeError("Xのログインがまだです（python x_auth.py を実行）")
        return unseal(self.path.read_text(encoding="utf-8"), self.key)

    def save(self, tok: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(seal(tok, self.key), encoding="utf-8")

    def access_token(self) -> str:
        tok = self.load()
        if tok["expires_at"] - time.time() > 300:
            return tok["access_token"]
        body = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                                       "client_id": self.cid}).encode()
        new = _stamp(_request(TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded",
                                                "Authorization": _basic(self.cid, self.csec)}, "POST"))
        new["refresh_token"] = new["refresh_token"] or tok["refresh_token"]
        self.save(new)   # 新しいリフレッシュトークンをすぐ保存（古いものはもう使えない）
        return new["access_token"]


def me(access_token: str) -> dict:
    return _request(ME_URL, headers={"Authorization": f"Bearer {access_token}"})["data"]


class XClient:
    def __init__(self, store: TokenStore):
        self.store = store

    def post(self, text: str) -> str:
        tok = self.store.access_token()
        res = _request(API_URL, json.dumps({"text": text}).encode(),
                       {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}, "POST")
        return res["data"]["id"]

    def metrics(self, ids: list[str]) -> dict:
        """投稿の表示回数・いいね・返信・リンクのクリック等。自分の投稿の読み取りは1件 約$0.001（2026年の料金表）。"""
        out = {}
        tok = self.store.access_token()
        fields = "public_metrics,non_public_metrics"   # non_public（リンクのクリック等）は自分の30日以内の投稿だけ
        for k in range(0, len(ids), 100):
            chunk = ",".join(ids[k:k + 100])
            try:
                res = _request(f"https://api.x.com/2/tweets?{urllib.parse.urlencode({'ids': chunk, 'tweet.fields': fields})}",
                               headers={"Authorization": f"Bearer {tok}"})
            except Exception:
                fields = "public_metrics"
                res = _request(f"https://api.x.com/2/tweets?{urllib.parse.urlencode({'ids': chunk, 'tweet.fields': fields})}",
                               headers={"Authorization": f"Bearer {tok}"})
            for t in res.get("data", []):
                out[t["id"]] = {**t.get("public_metrics", {}), **t.get("non_public_metrics", {})}
        return out
