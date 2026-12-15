"""商品名から量を読み取り、1単位あたりの値段（1mあたり・1Lあたり・1kgあたり・1枚あたり・1個あたり）を出す。

商品名は店ごとに書き方がばらばらなので、読み取れたときだけ値を返し、迷ったら None を返す
（間違った単価を出すより、出さないほうがよい）。表示するときは「商品名から計算」と必ず添える。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# 単位ごとの表示名・schema.org の単位コード・ありえる単価の範囲（円）
UNITS = {
    "m":  {"label": "1mあたり",  "code": "MTR", "range": (0.2, 15)},
    "L":  {"label": "1Lあたり",  "code": "LTR", "range": (10, 1000)},
    "kg": {"label": "1kgあたり", "code": "KGM", "range": (100, 60000)},
    "枚": {"label": "1枚あたり", "code": "H87", "range": (5, 150)},
    "個": {"label": "1個あたり", "code": "H87", "range": (5, 300)},   # カイロなど
}

_NUM = r"(\d+(?:\.\d+)?)"
_COUNT_WORDS = r"(?:ロール|r(?![a-z])|本|袋|パック|p(?![a-z])|個|セット|ケース|箱|缶|入)"
# 「×4」のように、後ろに量の単位が続かない掛け算
_TIMES = re.compile(r"[×x\*]\s*(\d+)(?!\s*(?:\.\d|mm|cm|m|ml|l|kg|g|枚|\d))")
_COUNT = re.compile(r"(?<![\d.])(\d+)\s*" + _COUNT_WORDS)
_ROLLS = re.compile(r"(?<![\d.])(\d+)\s*(?:ロール|r(?![a-z]))")


@dataclass
class UnitPrice:
    unit: str          # m / L / kg / 枚 / 個
    amount: float      # 合計の量（例：300.0 m）
    price: float       # 1単位あたりの値段（円）

    @property
    def label(self) -> str:
        return UNITS[self.unit]["label"]

    def text(self) -> str:
        p = self.price
        v = f"{p:.2f}" if p < 10 else (f"{p:.1f}" if p < 100 else f"{p:,.0f}")
        return f"{self.label} 約{v}円"

    def amount_text(self) -> str:
        a = self.amount
        n = f"{a:,.0f}" if a >= 10 or a == int(a) else f"{a:g}"
        return f"計{n}{self.unit}"


def _norm(name: str) -> str:
    s = unicodedata.normalize("NFKC", name).lower()
    s = s.replace(",", "").replace("リットル", "l").replace("メートル", "m").replace("キロ", "kg")
    return re.sub(r"\s+", " ", s)


def _bases(s: str, unit: str) -> list[tuple[int, float]]:
    """(位置, 量) の一覧。単位はそろえる（ml→L、g→kg）。"""
    out = []
    if unit == "m":
        for m in re.finditer(r"(?<![\d.])" + _NUM + r"\s*m(?![ml])", s):
            out.append((m.start(), float(m.group(1))))
    elif unit == "L":
        for m in re.finditer(r"(?<![\d.])" + _NUM + r"\s*ml", s):
            out.append((m.start(), float(m.group(1)) / 1000))
        for m in re.finditer(r"(?<![\d.])" + _NUM + r"\s*l(?![a-z])", s):
            out.append((m.start(), float(m.group(1))))
    elif unit == "kg":
        for m in re.finditer(r"(?<![\d.])" + _NUM + r"\s*kg", s):
            out.append((m.start(), float(m.group(1))))
        for m in re.finditer(r"(?<![\d.])" + _NUM + r"\s*g(?![a-z])", s):
            out.append((m.start(), float(m.group(1)) / 1000))
    elif unit in ("枚", "個"):
        for m in re.finditer(r"(?<![\d.])(\d+)\s*" + unit, s):
            out.append((m.start(), float(m.group(1))))
    return sorted(out)


def _counts(s: str) -> dict[int, int]:
    """数量（ロール数・本数・袋数など）。同じ数字を二重に数えないよう、数字の位置で重複を除く。"""
    found: dict[int, int] = {}
    for rx in (_TIMES, _COUNT):
        for m in rx.finditer(s):
            found.setdefault(m.start(1), int(m.group(1)))
    return {k: v for k, v in found.items() if 1 <= v <= 500}


def parse_amount(name: str, unit: str) -> float | None:
    s = _norm(name)
    bases = _bases(s, unit)
    if not bases:
        return None
    base_pos = {p for p, _ in bases}
    counts = {p: v for p, v in _counts(s).items() if p not in base_pos}
    if unit == "m" and not _ROLLS.search(s):
        return None          # ロール数が書いていないと、何ロール入りか分からない
    mult = 1
    for v in counts.values():
        mult *= v
    values = sorted({v for _, v in bases})
    if len(values) == 1:
        total = values[0] * mult
    else:
        # 「10kg(5kg×2袋)」のように内訳が書いてある場合だけ採用。「500g/1kg」のような選択肢は不明扱い
        small, big = values[0], values[-1]
        if abs(small * mult - big) < 1e-6 or (len(values) == 2 and abs(small * (mult or 1) - big) < 1e-6):
            total = big
        else:
            return None
    return total if total > 0 else None


def unit_price(name: str, price: int | float, unit: str | None) -> UnitPrice | None:
    if not unit or unit not in UNITS or not price:
        return None
    amount = parse_amount(name, unit)
    if not amount:
        return None
    up = price / amount
    lo, hi = UNITS[unit]["range"]
    if not lo <= up <= hi:
        return None          # ありえない単価は読み違いとみなして出さない
    return UnitPrice(unit, amount, up)
