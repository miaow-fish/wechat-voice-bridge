from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import channel_state as st
import conversation_prompt
import moments_daily

PHOTO = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aVFoAAAAASUVORK5CYII="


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
        def native(path):
            if path:
                raise OSError("temporary network error")
            return account
        with (patch.object(moments_daily, "wx", side_effect=native) as wx,
              patch.object(moments_daily.providers, "chat", side_effect=["普通回复", moments_daily.LOOKUP, "是公园"]) as chat):
            settings = {"moments_mode": "auto"}
            self.assertEqual("普通回复", moments_daily.chat(settings, "friend", messages, vision=False))
            wx.assert_not_called()
            self.assertEqual("是公园", moments_daily.chat(settings, "friend", messages, vision=False))
            self.assertNotIn("公园", chat.call_args_list[1].args[1][-1]["content"])
            self.assertIn("公园", chat.call_args_list[2].args[1][-1]["content"])
            self.assertIn("上次读取", chat.call_args_list[2].args[1][-1]["content"])

    def test_only_latest_bound_photo_is_used_and_follow_up_expires(self):
        with st.database() as db:
            st.put(db, "profile", {"moments_mode":"read", "moments_photos":True,
                                   "vision_service":"test", "vision_model":"test"})
            settings = st.profile(db)
            db.execute("INSERT INTO turns(id,peer,scope,status) VALUES ('read','friend','direct','accepted')")
        account = {"authenticated":True, "ownUsername":"assistant"}
        newest = self.post("3", -15)
        newest["text"] = "今日配图"
        newest["media"] = [{"mediaType":2, "previewDataUrl":PHOTO},
                           {"mediaType":2, "previewDataUrl":"https://example.invalid/opaque"},
                           {"mediaType":6, "previewDataUrl":PHOTO}]
        paths = []
        def native(path):
            if not path:
                return account
            paths.append(path)
            return {"source":"wechat","items":[self.post("4",-5,"other"), self.post("2",-50),newest]}
        message = "我刚发的朋友圈图片拍了啥"
        self.assertTrue(moments_daily.requested([message]))
        self.assertFalse(moments_daily.requested(["刚才那张", "你看这个\n〔引用〕\n"+message]))
        prompt = conversation_prompt.build({}, "test", [], message)
        with (patch.object(moments_daily, "wx", side_effect=native),
              patch.object(moments_daily.providers, "chat", return_value="看到了\n"+moments_daily.PHOTO_NOTE+"红色杯子") as chat):
            lookup = {}
            for _ in range(2):
                self.assertEqual("看到了", moments_daily.chat(settings, "friend", prompt, vision=False,
                                 turn="read", message_at=self.now, explicit=True, lookup=lookup))
            self.assertEqual(1, len(paths))
            self.assertTrue(paths[0].endswith("latestPhotos=true"))
            self.assertTrue(chat.call_args.kwargs["vision"])
            content = chat.call_args.args[1][-1]["content"]
            self.assertEqual([PHOTO], [part["image_url"]["url"] for part in content if part["type"]=="image_url"])
            self.assertTrue(content[-1]["text"].startswith(conversation_prompt.CLOCK_HEADER))
            with st.database() as db:
                self.assertNotIn("base64", repr(st.get(db,"moments_context")))
                db.execute("INSERT INTO turns(id,peer,scope,status) VALUES ('room','friend','group','accepted')")
            self.assertIsNone(moments_daily.recent_context("friend","room"))
            for index in range(6):
                turn = f"turn-{index}"
                with st.database() as db:
                    db.execute("INSERT INTO turns(id,peer,scope,status) VALUES (?,'friend','direct','accepted')",(turn,))
                note = moments_daily.recent_context("friend",turn)
                if index < 5:
                    self.assertIn("红色杯子",note)
                else:
                    self.assertIsNone(note)
            self.assertEqual(1,len(paths))

    def test_photo_scope_denied_falls_back_to_text(self):
        def native(path):
            if path.endswith("latestPhotos=true"):
                raise HTTPError(path, 403, "media scope required", None, None)
            return {"source":"wechat","items":[self.post("1",-3)]}
        with patch.object(moments_daily, "wx", side_effect=native) as wx:
            posts, photos = moments_daily.fetch("friend", self.now, photos=True)
        self.assertEqual(1,len(posts))
        self.assertEqual([],photos)
        self.assertEqual(2,wx.call_count)

    def test_daily_image_context_and_reaction_are_bound_and_deduplicated(self):
        post = self.post("5",-12)
        post.update(text="",media=[{"mediaType":2,"previewDataUrl":PHOTO}])
        day = "2026-01-06"
        with st.database() as db:
            st.put(db,"profile",{"moments_mode":"auto","moments_daily_photos":True,
                                  "vision_model":"vision","vision_service":"test"})
            st.put(db,"moments_daily",{"peer":"friend","day":day})
            db.execute("INSERT INTO turns(id,peer,scope,status) VALUES ('start','friend','direct','accepted')")
        sent=[]
        def native(path,*args,**kwargs):
            if not path:return {"authenticated":True,"ownUsername":"owner"}
            if "latestPhotos=true" in path:return {"source":"wechat","items":[post,post]}
            sent.append(path)
            return {"state":"verified"}
        with (patch.object(moments_daily,"wx",side_effect=native),
              patch.object(moments_daily,"TOKEN_PATH",self.token),
              patch.object(moments_daily.providers,"chat",side_effect=["绿叶",'{"like":true,"comment":""}']) as chat):
            for _ in range(2):
                moments_daily.visit("friend","auto",day,self.now-120,self.now)
            self.assertEqual(chat.call_count,2)
            self.assertEqual(len(sent),1)
            self.assertIn("绿叶",chat.call_args.args[1][-1]["content"])
            with st.database() as db:
                db.execute("INSERT INTO turns(id,peer,scope,status) VALUES ('next','friend','direct','accepted')")
            note=moments_daily.recent_context("friend","next")
            self.assertIn("绿叶",note)
            self.assertNotIn(PHOTO,note)
            self.assertIsNone(moments_daily.recent_context("other","next"))
