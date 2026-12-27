"""Xの反応の記録と、次の投稿の選び方のテスト。"""
from datetime import date, datetime
import json
import unittest
from pathlib import Path

import post_x
from rakuten_affi import xlearn
from rakuten_affi.xpost import build_queue, text_key

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=xlearn.JST)


def post(i, d, slot='20:30', topic='単価の比べ方', ask=False, kind='tip'):
    text = f'投稿{i}' + ('？' if ask else '')
    return {'date': d, 'slot': slot, 'id': str(i), 'kind': kind, 'key': f'k{i}', 'text': text,
            'features': xlearn.features(text, kind, slot, topic, ask)}


class MeasureTest(unittest.TestCase):
    def test_due_at_24h_and_72h(self):
        posted = [post(1, '2026-12-19', '20:30'), post(2, '2026-12-19', '07:40'), post(3, '2026-12-16')]
        self.assertEqual(xlearn.due_for_metrics(posted, {}, NOW), ['2', '3'])   # 1はまだ24時間たっていない
        metrics = {'3': {'impression_count': 10, 'age_h': 30}, '2': {'impression_count': 5, 'age_h': 28}}
        self.assertEqual(xlearn.due_for_metrics(posted, metrics, NOW), ['3'])     # 3だけ72時間を過ぎた
        old = [post(9, '2026-11-01')]
        self.assertEqual(xlearn.due_for_metrics(old, {}, NOW), [])                 # 30日を過ぎたものは取らない

    def test_merge_keeps_age(self):
        m = xlearn.merge_metrics({}, {'2': {'impression_count': 50}}, [post(2, '2026-12-19', '07:40')], NOW)
        self.assertEqual(m['2']['age_h'], 28)


class LearnTest(unittest.TestCase):
    def setUp(self):
        self.posted, self.metrics = [], {}
        for i in range(12):   # 問いかけありは表示が多い、という数字を作る
            ask = i % 2 == 0
            topic = 'ふるさと納税' if i < 6 else 'セール'
            self.posted.append(post(i, '2026-12-10', topic=topic, ask=ask))
            self.metrics[str(i)] = {'impression_count': 300 if ask else 100, 'like_count': 3}

    def test_analyze_and_findings(self):
        an = xlearn.analyze(self.posted, self.metrics)
        self.assertEqual(an['n'], 12)
        self.assertGreater(an['groups']['ask']['True']['lift'], an['groups']['ask']['False']['lift'])
        self.assertTrue(any(f.startswith('問いかけは「あり」') for f in xlearn.findings(an)))

    def test_no_findings_with_few_posts(self):
        an = xlearn.analyze(self.posted[:4], self.metrics)
        self.assertEqual(xlearn.findings(an), [])

    def test_ask_prefers_better_but_keeps_testing(self):
        an = xlearn.analyze(self.posted, self.metrics)
        days = [date(2027, 1, d) for d in range(1, 29)]
        used = [xlearn.use_ask(an, d) for d in days]
        self.assertGreater(sum(used), len(days) * 0.6)
        self.assertLess(sum(used), len(days))
        self.assertEqual({xlearn.use_ask({}, d) for d in days[:2]}, {True, False})   # 数字がない間は交互

    def test_order_tips_puts_good_and_untried_first(self):
        for i in range(12):
            self.metrics[str(i)]['impression_count'] = 400 if i < 6 else 50   # ふるさと納税の話題が強い
        an = xlearn.analyze(self.posted, self.metrics)
        tips = [{'text': 'a', 'topic': 'セール'}, {'text': 'b', 'topic': 'ふるさと納税'},
                {'text': 'c', 'topic': 'レビューの見方'}, {'text': 'd', 'topic': 'セール', 'until': '2026-12-31'}]
        order = [t['text'] for t in xlearn.order_tips(tips, an)]
        self.assertEqual(order[0], 'd')               # 期限つきは先頭のまま
        self.assertLess(order.index('b'), order.index('a'))
        self.assertLess(order.index('c'), order.index('a'))   # まだ試していない話題は弱い話題より先

    def test_first_comes_before_dated(self):
        tips = [{'text': 'a'}, {'text': 'b', 'until': '2026-12-31'}, {'text': 'c', 'first': 2, 'until': '2027-01-10'},
                {'text': 'd', 'first': 1}]
        self.assertEqual([t['text'] for t in xlearn.order_tips(tips, {})], ['d', 'c', 'b', 'a'])


class QueueTest(unittest.TestCase):
    def test_links_removed_when_not_allowed(self):
        cand = [{'kind': 'deal', 'has_link': True, 'text': '値下がり\n商品A\nhttps://hb.afl.rakuten.co.jp/x\n#PR'}]
        q = build_queue(date(2027, 1, 5), {'slots': ['07:40', '12:20', '20:30'], 'max_link_posts_per_day': 0},
                        cand, [{'text': 't1'}, {'text': 't2'}], set())
        self.assertTrue(all('http' not in x['text'] for x in q))
        self.assertTrue(all(not x['has_link'] for x in q))

    def test_tip_with_question_counts_as_same_tip(self):
        tip = {'text': '本文', 'ask': '？', 'topic': 'x'}
        item = {'text': xlearn.with_ask(tip, True), 'base_key': text_key('本文')}
        q = build_queue(date(2027, 1, 5), {'slots': ['20:30']}, [], [item], {text_key('本文')})
        self.assertEqual(q, [])

    def test_real_tips_have_topics_and_no_fake_experience(self):
        tips = json.loads((ROOT / 'x_tips.json').read_text(encoding='utf-8'))['tips']
        self.assertTrue(all(t.get('topic') for t in tips))
        for t in tips:
            for w in ('でした', 'ました', '使ってみた'):
                self.assertNotIn(w, t['text'], t['text'][:30])
        items = post_x.tip_items(date(2027, 1, 5), [], {})
        self.assertTrue(items and all('base_key' in i for i in items))

    def test_tip_id_survives_rewrite(self):
        # 書き直した豆知識も、id があれば前と同じ連投防止の目印になる
        tips = json.loads((ROOT / 'x_tips.json').read_text(encoding='utf-8'))['tips']
        ids = [t['id'] for t in tips if 'id' in t]
        self.assertEqual(len(ids), len(set(ids)))
        keys = {i['base_key'] for i in post_x.tip_items(date(2027, 1, 5), [], {})}
        self.assertTrue(keys <= set(ids) | {text_key(t['text']) for t in tips})
        self.assertTrue(keys & set(ids))


if __name__ == '__main__':
    unittest.main()
