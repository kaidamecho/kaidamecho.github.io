"""楽天ウェブサービスの再開の見張り（watch_rakuten.py）のテスト。ネットワークは使わない。"""
import unittest

import watch_rakuten as w

STOPPED = '【メンテナンス】楽天ウェブサービス 管理画面（UIポータル）の一時停止のお知らせ'
PAGE = ('<html><body><a>楽天ウェブサービスへ戻る</a><h2>[Maintenance] Portal Unavailable</h2><p>...</p>'
        f'<h2>{STOPPED}</h2><p>開始日時：2026年11月9日</p><h2>【メンテナンス】2026/11/07 お知らせ</h2></body></html>')


class WatchTest(unittest.TestCase):
    def test_latest_post_is_first_japanese_title(self):
        self.assertEqual(w.latest_post(PAGE), STOPPED)
        self.assertEqual(w.latest_post(''), '')

    def test_no_notice_while_still_stopped(self):
        prev = {'portal_status': 503, 'blog_latest': STOPPED}
        self.assertEqual(w.judge(prev, 503, STOPPED), [])
        self.assertEqual(w.judge(prev, 0, ''), [])          # つながらない日は知らせない

    def test_notice_when_portal_opens(self):
        msgs = w.judge({'portal_status': 503, 'blog_latest': STOPPED}, 200, STOPPED)
        self.assertEqual(len(msgs), 1)
        self.assertIn('開けるようになりました', msgs[0])
        self.assertEqual(w.judge({'portal_status': 200, 'blog_latest': STOPPED}, 200, STOPPED), [])   # 2回目は知らせない

    def test_notice_on_new_blog_post(self):
        new = '【お知らせ】楽天ウェブサービス 管理画面（UIポータル）再開のお知らせ'
        msgs = w.judge({'portal_status': 503, 'blog_latest': STOPPED}, 503, new)
        self.assertEqual(len(msgs), 1)
        self.assertIn('再開のお知らせの可能性が高い', msgs[0])
        other = w.judge({'portal_status': 503, 'blog_latest': STOPPED}, 503, '【メンテナンス】別のお知らせ')
        self.assertTrue(other and '可能性が高い' not in other[0])


if __name__ == '__main__':
    unittest.main()
