"""楽天ROOMの下書き・1月の切り替えのテスト。"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import improve
from rakuten_affi import room
from rakuten_affi.demo import demo_items
from rakuten_affi.scoring import rank
from rakuten_affi.site import NichePage, RankedItem, active_events
from rakuten_affi.unitprice import unit_price

ROOT = Path(__file__).resolve().parents[1]
NICHES = json.loads((ROOT / 'niches.json').read_text(encoding='utf-8'))['niches']
DEC, JAN = date(2026, 12, 15), date(2027, 1, 10)


def page(slug, day=DEC):
    niche = next(n for n in NICHES if n['slug'] == slug)
    return NichePage(niche, [RankedItem(i, s, {'min': i.price, 'days': 4}, []) for i, s in rank(demo_items(niche, day), 0, 10)])


class RoomTest(unittest.TestCase):
    def test_item_key(self):
        self.assertEqual(room.item_key('https://item.rakuten.co.jp/kibun-shop/10000107/?variantId=1'), 'kibun-shop/10000107')
        wrapped = 'https://hb.afl.rakuten.co.jp/hgc/x/?pc=https%3A%2F%2Fitem.rakuten.co.jp%2Fshop-a%2Fabc-1%2F'
        self.assertEqual(room.item_key(wrapped), 'shop-a/abc-1')

    def test_rounded_numbers(self):
        self.assertEqual(room.reviews_text(352), '350件以上')
        self.assertEqual(room.reviews_text(2456), '2,400件以上')
        self.assertEqual(room.reviews_text(14321), '14,000件以上')
        self.assertEqual(room.reviews_text(85), '85件')
        self.assertEqual(room.rating_text(4.46), '★4.4台')

    def test_comment_rules(self):
        for slug in ('furusato-kani', 'toilet-paper', 'osechi'):
            p = page(slug)
            for r in p.ranked[:3]:
                text = room.comment(p.niche, r)
                self.assertEqual(room.check_text(text, room.is_donation(p.niche)), [], text)
        self.assertTrue(room.check_text('寄附額が安いです', True))
        self.assertTrue(room.check_text('今なら1,980円', False))

    def test_skips_posted_and_off_season(self):
        pages = [page('osechi'), page('toilet-paper'), page('furusato-kani')]
        first = room.pick(pages, DEC, set())
        self.assertTrue(first)
        self.assertEqual(first[0][0]['slug'] in ('osechi', 'furusato-kani'), True)   # 季節ものが先
        done = {room.item_key(r.item.url) for _, r in first}
        self.assertFalse({room.item_key(r.item.url) for _, r in room.pick(pages, DEC, done)} & done - {''})
        jan = room.pick([page('osechi', JAN), page('kairo', JAN)], JAN, set())
        self.assertTrue(jan)
        self.assertTrue(all(n['slug'] != 'osechi' for n, _ in jan))

    def test_collection_switches_in_january(self):
        kani = next(n for n in NICHES if n['slug'] == 'furusato-kome')
        self.assertEqual(room.collection_name(kani, DEC), 'ふるさと納税｜年末の駆け込み')
        self.assertEqual(room.collection_name(kani, JAN), 'ふるさと納税｜日用品と食べもの')
        msgs = improve.room_switch(DEC, NICHES)
        self.assertTrue(any('日用品と食べもの' in m for m in msgs))
        self.assertTrue(any('おせち 2027' in m for m in msgs))

    def test_record_ledger(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / 'room_posted.json'
            room.record(f, 'https://item.rakuten.co.jp/a/b/', 'x', 'n', DEC)
            room.record(f, 'https://item.rakuten.co.jp/a/b/?v=2', 'x', 'n', DEC)
            self.assertEqual(len(room.load_posted(f)), 1)

    def test_real_ledger_is_valid(self):
        posted = room.load_posted(ROOT / 'data' / 'room_posted.json')
        self.assertGreaterEqual(len(posted), 6)
        self.assertIn('kibun-shop/10000107', room.posted_keys(posted))


class JanuaryTest(unittest.TestCase):
    def test_kairo_unit_price(self):
        u = unit_price('貼るカイロ 10個入×24袋', 4800, '個')
        self.assertEqual(u.amount, 240)
        self.assertAlmostEqual(u.price, 20)
        self.assertIsNotNone(page('kairo', JAN).unit_items)

    def test_unconfirmed_sales_hidden(self):
        from datetime import datetime
        ev = [{'name': 'お買い物マラソン', 'start': '2026-12-19 20:00', 'end': '2026-12-26 01:59', 'confirmed': False}]
        now = datetime(2026, 12, 20, 12, 0)
        self.assertFalse([m for m in active_events(ev, now) if 'マラソン' in m])
        ev[0]['confirmed'] = True
        self.assertTrue([m for m in active_events(ev, now) if 'マラソン' in m])

    def test_trend_years(self):
        cfg = {'sale_events': []}
        dec, _ = improve.section_season(DEC, NICHES, cfg)
        jan, _ = improve.section_season(JAN, NICHES, cfg)
        self.assertTrue(any('福袋 2027' in l for l in dec))
        self.assertTrue(any('福袋 2027' in l for l in jan))


if __name__ == '__main__':
    unittest.main()
