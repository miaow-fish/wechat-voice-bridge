from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import channel_state as st
import moments_daily


class MomentsTest(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name)
        state = patch.object(st, "ROOT", path)
        state.start()
        self.addCleanup(state.stop)
        self.now = datetime.fromisoformat("2026-01-06T11:00:00+08:00").timestamp()
        self.token = path / "moments.token"
        self.token.touch()
        st.init()
        with st.database() as db:
            st.put(db, "peer", "friend")
            st.put(db, "profile", {"moments_mode": "auto"})
            st.put(db, "moments_enabled_at", self.now - 120)

    def post(self, ident, delta, author="friend"):
        return {"id": ident, "authorId": author, "text": "今天去公园了", "media": [],
                "createdAt": datetime.fromtimestamp(self.now + delta, timezone.utc).isoformat()}

    def test_first_private_chat_reads_once_and_claims_only_new_bound_posts(self):
        scans, sent = [], []
        posts = [self.post("1", -150), self.post("2", -60), self.post("3", -40, "other")]

        def wx(path, *args, **kwargs):
            if path == "":
                return {"authenticated": True, "ownUsername": "assistant"}
            if "fresh=true" in path:
                scans.append(path)
                return {"source": "wechat", "items": posts}
            sent.append((path, args, kwargs["credential"]))
            return {"state": "verified"}

        with (patch.object(moments_daily, "wx", side_effect=wx),
              patch.object(moments_daily, "TOKEN_PATH", self.token),
              patch.object(moments_daily.providers, "chat", return_value='{"like":true,"comment":"玩得开心"}'),
              patch.object(moments_daily.time, "time", return_value=self.now) as clock):
            self.assertIsNone(moments_daily.launch("other", self.now))
            self.assertIsNone(moments_daily.launch("friend", self.now - 86400))
            worker = moments_daily.launch("friend", self.now)
            self.assertIsNotNone(worker)
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertIsNone(moments_daily.launch("friend", self.now))
            self.assertEqual(1, len(scans))
            self.assertEqual(["like", "comment"], [row[1][0]["kind"] for row in sent])
            self.assertTrue(all(row[0].endswith("/2/reaction") and row[2] == self.token for row in sent))
            clock.return_value = self.now + 86400
            moments_daily.launch("friend", self.now + 86400).join(3)
            self.assertEqual(2, len(scans))
            self.assertEqual(2, len(sent))

    def test_cached_context_is_sent_only_after_the_private_model_requests_it(self):
        with st.database() as db:
            st.put(db, "moments_daily", {"peer": "friend", "owner": "assistant",
                                       "posts": [{"id": "2", "published": "today", "text": "公园"}]})
        messages = [{"role": "user", "content": "刚才朋友圈那个\n\n〔当前北京时间〕11:00"}]
        account = {"authenticated": True, "ownUsername": "assistant"}
        with (patch.object(moments_daily, "wx", return_value=account) as wx,
              patch.object(moments_daily.providers, "chat", side_effect=["普通回复", moments_daily.LOOKUP, "是公园"]) as chat):
            self.assertEqual("普通回复", moments_daily.chat({}, "friend", messages, vision=False))
            wx.assert_not_called()
            self.assertEqual("是公园", moments_daily.chat({}, "friend", messages, vision=False))
            self.assertNotIn("公园", chat.call_args_list[1].args[1][-1]["content"])
            self.assertIn("公园", chat.call_args_list[2].args[1][-1]["content"])
