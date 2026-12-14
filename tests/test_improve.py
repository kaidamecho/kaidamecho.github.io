"""稼ぎの手がかり（料率・見込み報酬）と改善レポートのテスト。"""
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import improve
from rakuten_affi.api import normalize_item
from rakuten_affi.demo import demo_items
from rakuten_affi.earnings import epc, promo_sort, theme_signals
from rakuten_affi.scoring import rank
from rakuten_affi.site import NichePage, RankedItem

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 14)


def page(slug):
    niche = next(n for n in json.loads((ROOT / 'niches.json').read_text(encoding='utf-8'))['niches'] if n['slug'] == slug)
    return NichePage(niche, [RankedItem(i, s, {'min': i.price, 'days': 4}, []) for i, s in rank(demo_items(niche, TODAY), 0, 10)])


class EarningsTest(unittest.TestCase):
    def test_api_rate_is_read(self):
        it = normalize_item({'itemName': 'x', 'itemPrice': 1000, 'itemUrl': 'u', 'affiliateRate': 8.0})
        self.assertEqual(it.affiliate_rate, 8.0)
        self.assertEqual(normalize_item({'itemName': 'x', 'itemPrice': 1, 'itemUrl': 'u'}).affiliate_rate, 0.0)

    def test_higher_rate_promoted_but_ranking_unchanged(self):
        p = page('toilet-paper')
        before = [r.item.item_code for r in p.ranked]
        low, high = p.ranked[0], p.ranked[1]
        high.item = replace(high.item, affiliate_rate=20.0, price=low.item.price)
        low.item = replace(low.item, affiliate_rate=2.0)
        self.assertGreater(epc(high.item), epc(low.item))
        self.assertIs(promo_sort([({}, low), ({}, high)])[0][1], high)
        self.assertEqual([r.item.item_code for r in p.ranked], before)

    def test_signals(self):
        p = page('furusato-kani')
        sig = theme_signals([p], [(p.niche, p.ranked[0])])
        t = sig['themes'][0]
        self.assertEqual(t['deals'], 1)
        self.assertTrue(t['has_unit'])
        self.assertTrue(all(u['rate'] > 4 for u in t['rate_up']))


class ReportTest(unittest.TestCase):
    def test_csv_cp932_and_columns(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / 'r.csv'
            f.write_bytes('成果発生日,商品名,クリック数,件数,売上金額,成果報酬,料率\n'
                          '2026/12/01,ふるさと納税 カニ 1kg,"1,000",2,"24,000円",960,4%\n'.encode('cp932'))
            rows = improve.read_csv(f)
        self.assertEqual(rows[0]['reward'], 960)
        self.assertEqual(rows[0]['sales'], 24000)
        self.assertEqual(rows[0]['clicks'], 1000)

    def test_theme_match(self):
        niches = json.loads((ROOT / 'niches.json').read_text(encoding='utf-8'))['niches']
        self.assertIn('カニ', improve.match_theme('【ふるさと納税】カニ ポーション', niches))
        self.assertEqual(improve.match_theme('加湿器 スチーム', niches), 'その他')


if __name__ == '__main__':
    unittest.main()
