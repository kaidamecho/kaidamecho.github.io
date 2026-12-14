"""Offline regression tests for the daily comparison-page generator."""
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from rakuten_affi.demo import demo_items
from rakuten_affi.scoring import rank
from rakuten_affi.site import NichePage, RankedItem, SiteBuilder


ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 13)


class ComparisonTemplateTest(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((ROOT / 'config.example.json').read_text(encoding='utf-8'))
        self.niches = json.loads((ROOT / 'niches.json').read_text(encoding='utf-8'))['niches']

    def page(self, slug, demo=True):
        niche = next(n for n in self.niches if n['slug'] == slug)
        items = demo_items(niche, TODAY)
        if not demo:
            items = [replace(i, item_code=f'test:{k}', name='商品 <限定> & ' + str(k) + ' 100m×12ロール',
                             url=f'https://example.invalid/product/{k}',
                             affiliate_url=f'https://example.invalid/affiliate/{k}?a=1&b=2',
                             image_url=f'https://example.invalid/image/{k}.jpg') for k, i in enumerate(items)]
        return NichePage(niche, [RankedItem(i, score, {'min': i.price, 'days': 4}, [('2026-12-12', i.price+100), ('2026-12-13', i.price)])
                                 for i, score in rank(items, niche.get('min_reviews', 0), 10)])

    def test_all_enabled_niches_and_assets(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            sb = SiteBuilder(self.cfg, out, TODAY, demo=True)
            pages = [self.page(n['slug']) for n in self.niches if n.get('enabled', True)]
            for p in pages:
                content = sb.niche_page(p, pages)
                self.assertIn('comparison-table', content)
                self.assertIn('name="robots" content="noindex,nofollow"', content)
                self.assertIn('src="comparison.js"', content)
                self.assertNotIn('src="images/', content)
                self.assertNotIn('data:image/', content)
                self.assertEqual(content.count('data-rank="'), len(p.ranked))
                self.assertEqual(content.count('class="item" id="item'), len(p.ranked))
                self.assertEqual(content.count('<polyline'), len(p.ranked))
                self.assertEqual('value="unit"' in content, bool(p.unit_items))
                sb.write(p.niche['slug'] + '.html', content)
            index=sb.index_page(pages, 12)
            self.assertEqual(index.count('class="home-card"'),len(pages))
            self.assertEqual(index.count('class="feature-tile feature-'),min(3,len(pages)))
            self.assertIn('class="home-deal-banner" href="deals.html"',index)
            self.assertIn('about.html#photo-credits',index)
            self.assertIn('商品画像未取得',index)
            self.assertNotIn('src="images/',index)
            self.assertNotIn('data:image/',index)
            for p in pages:
                self.assertIn(f'href="{p.niche["slug"]}.html"',index)
            sb.finish(pages, [])
            self.assertIn('Noto Sans JP', (out / 'style.css').read_text(encoding='utf-8'))
            self.assertIn('data-sort', (out / 'comparison.js').read_text(encoding='utf-8'))
            self.assertTrue((out / 'data' / 'toilet-paper.json').exists())
            self.assertFalse((out / 'images').exists())
            self.assertIn('CC BY 2.0',sb.about_page())

    def test_production_affiliate_and_escaping(self):
        with TemporaryDirectory() as tmp:
            sb = SiteBuilder(self.cfg, Path(tmp), TODAY)
            p = self.page('toilet-paper', demo=False)
            content = sb.niche_page(p, [p])
            self.assertNotIn('name="robots" content="noindex', content)
            self.assertNotIn('デモ表示', content)
            self.assertIn('楽天で確認', content)
            self.assertIn('商品 &lt;限定&gt; &amp;', content)
            for r in p.ranked:
                self.assertIn(r.item.affiliate_url.replace('&', '&amp;'), content)
                self.assertIn(r.item.image_url, content)
            self.assertIn('rel="nofollow sponsored noopener"', content)
            actual = p.ranked[0].item
            self.assertIn(f'<img src="{actual.image_url}"',content)
            index=sb.index_page([p],0)
            self.assertIn(f'src="{actual.image_url}"',index)
            self.assertIn('掲載商品・総合1位',index)
            self.assertNotIn('src="images/',index)
            self.assertNotIn('イメージ写真',index)


if __name__ == '__main__':
    unittest.main()
