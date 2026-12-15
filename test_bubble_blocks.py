import unittest

from reply_actions import text_bubbles


class BubbleBlocks(unittest.TestCase):
    def test_action(self):
        for left, right in [("(", ")"), ("（", "）"), ("（（", "））")]:
            body = "窗外下起了小雨。桌上的书还摊开着。他把书签放进去，合上书。"
            text = "等一下\n" + left + body + "\n他走到窗边。\n" + right + "\n好了"
            self.assertEqual(text_bubbles(text), ["等一下", "（窗外下起了小雨。）", "（桌上的书还摊开着。）", "（他把书签放进去，合上书。）", "（他走到窗边。）", "好了"])

    def test_separate_actions(self):
        self.assertEqual(text_bubbles("（\n抬头\n）\n(低头)"), ["（抬头）", "（低头）"])

    def test_short_and_nested(self):
        self.assertEqual(text_bubbles("（抬头。笑了。）"), ["（抬头。）", "（笑了。）"])
        self.assertEqual(text_bubbles("（念着“好。好。”又笑了。点头（很轻。））"),
                         ["（念着“好。好。”又笑了。）", "（点头（很轻。））"])
        self.assertEqual(text_bubbles("（" + "点头。" * 8 + "）"), ["（点头。）"] * 8)

    def test_plain(self):
        self.assertEqual(text_bubbles("（未完\n下一句\n？"), ["（未完", "下一句", "？"])
        self.assertEqual(text_bubbles("好（明天）\n！"), ["好（明天）", "！"])
