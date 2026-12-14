"""楽天ウェブサービス（2026年以降の openapi.rakuten.co.jp）商品検索クライアント。

標準ライブラリのみで動作。仕様が流動的なため、エンドポイントや accessKey の渡し方は
config.json で切り替えられるようにしてある。
- accessKey_in: "header" / "query" / "both"
- formatVersion=1 / 2 どちらのレスポンスでも読めるように正規化する
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field


class RakutenAPIError(RuntimeError):
    pass


@dataclass
class Item:
    item_code: str
    name: str
    price: int
    url: str
    affiliate_url: str
    image_url: str
    shop_name: str
    review_average: float
    review_count: int
    point_rate: int = 1
    affiliate_rate: float = 0.0   # 楽天APIの affiliateRate（%）。料率アップ中の商品を見つけるのに使う
    postage_free: bool = False
    caption: str = ""
    extra: dict = field(default_factory=dict)


def build_affiliate_link(affiliate_id: str, item_url: str) -> str:
    """APIが affiliateUrl を返さない場合の手動アフィリエイトリンク生成。"""
    if not affiliate_id:
        return item_url
    pc = urllib.parse.quote(item_url, safe="")
    return f"https://hb.afl.rakuten.co.jp/hgc/{affiliate_id}/?pc={pc}&m={pc}"


def _first_image(raw: dict) -> str:
    for key in ("mediumImageUrls", "smallImageUrls"):
        imgs = raw.get(key) or []
        if imgs:
            first = imgs[0]
            url = first.get("imageUrl", "") if isinstance(first, dict) else str(first)
            # 画像サイズを大きめにする（?_ex=128x128 → 300x300）
            return url.replace("_ex=128x128", "_ex=300x300")
    return ""


def normalize_item(raw: dict, affiliate_id: str = "") -> Item:
    if "Item" in raw and isinstance(raw["Item"], dict):  # formatVersion=1
        raw = raw["Item"]
    url = raw.get("itemUrl", "")
    aff = raw.get("affiliateUrl") or build_affiliate_link(affiliate_id, url)
    return Item(
        item_code=raw.get("itemCode", url),
        name=raw.get("itemName", ""),
        price=int(raw.get("itemPrice") or 0),
        url=url,
        affiliate_url=aff,
        image_url=_first_image(raw),
        shop_name=raw.get("shopName", ""),
        review_average=float(raw.get("reviewAverage") or 0),
        review_count=int(raw.get("reviewCount") or 0),
        point_rate=int(raw.get("pointRate") or 1),
        affiliate_rate=float(raw.get("affiliateRate") or 0),
        postage_free=int(raw.get("postageFlag", 1)) == 0,
        caption=(raw.get("itemCaption") or "")[:300],
    )


class RakutenClient:
    def __init__(self, application_id: str, access_key: str, affiliate_id: str = "",
                 referer: str = "", search_endpoint: str = "",
                 access_key_in: str = "both", interval: float = 1.6,
                 max_retries: int = 4):
        if not application_id or not access_key:
            raise RakutenAPIError(
                "applicationId / accessKey が未設定です。.env か config.json を確認してください。")
        self.application_id = application_id
        self.access_key = access_key
        self.affiliate_id = affiliate_id
        self.referer = referer
        self.search_endpoint = search_endpoint or \
            "https://openapi.rakuten.co.jp/ichibams/api/IchibaItem/Search/20220601"
        self.access_key_in = access_key_in
        self.interval = interval
        self.max_retries = max_retries
        self._last_call = 0.0

    def _wait(self):
        elapsed = time.monotonic() - self._last_call
        if elapsed < self.interval:
            time.sleep(self.interval - elapsed)
        self._last_call = time.monotonic()

    def _get(self, endpoint: str, params: dict) -> dict:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        params["applicationId"] = self.application_id
        params.setdefault("format", "json")
        params.setdefault("formatVersion", 2)
        if self.affiliate_id:
            params["affiliateId"] = self.affiliate_id
        headers = {"User-Agent": "rakuten-affi-builder/1.0"}
        if self.access_key_in in ("query", "both"):
            params["accessKey"] = self.access_key
        if self.access_key_in in ("header", "both"):
            headers["accessKey"] = self.access_key
        if self.referer:
            headers["Referer"] = self.referer
            origin = urllib.parse.urlsplit(self.referer)
            headers["Origin"] = f"{origin.scheme}://{origin.netloc}"
        url = endpoint + "?" + urllib.parse.urlencode(params)

        delay = 2.0
        for attempt in range(self.max_retries + 1):
            self._wait()
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=20) as res:
                    return json.loads(res.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:300]
                if e.code in (429, 500, 502, 503) and attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                hint = {
                    400: "パラメータ不足（applicationId/accessKey の渡し方を config の access_key_in で切替）",
                    401: "認証エラー（キーを再発行・再確認）",
                    403: "キーの誤り、または楽天側アプリ設定の許可ドメイン/IP と referer が不一致",
                    404: "エンドポイントURL/バージョンが変更された可能性（公式ドキュメントを確認）",
                }.get(e.code, "")
                raise RakutenAPIError(f"HTTP {e.code}: {body} {hint}") from None
            except urllib.error.URLError as e:
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise RakutenAPIError(f"接続エラー: {e.reason}") from None
        raise RakutenAPIError("リトライ上限に達しました")

    def search(self, keyword: str, *, hits: int = 30, sort: str = "-reviewCount",
               min_price: int | None = None, max_price: int | None = None,
               genre_id: int | None = None, page: int = 1) -> list[Item]:
        data = self._get(self.search_endpoint, {
            "keyword": keyword,
            "hits": min(hits, 30),
            "page": page,
            "sort": sort,
            "minPrice": min_price,
            "maxPrice": max_price,
            "genreId": genre_id,
            "availability": 1,
            "imageFlag": 1,
        })
        if "error" in data:
            raise RakutenAPIError(f"{data.get('error')}: {data.get('error_description')}")
        return [normalize_item(r, self.affiliate_id) for r in data.get("Items", [])]
