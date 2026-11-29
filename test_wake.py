"""Verify private self-wake scheduling and delivery with a simulated channel."""
from datetime import datetime
import json
import unittest
from unittest.mock import patch

import channel_state as st
import channel_worker
import conversation_prompt
import providers
import test_channel
import wake_action


class WakeTest(unittest.TestCase):
    def setUp(self):
        self.channel = test_channel.ChannelTest()
        self.addCleanup(self.channel.doCleanups)
        self.channel.setUp()
        self.channel.bind()
        self.now = datetime(2026, 1, 1, 12, tzinfo=conversation_prompt.BEIJING).timestamp()
        self.enterContext(patch.object(wake_action, "wx", side_effect=self.wx))
        self.active = False

    def wx(self, path="", data=None, idem=None):
        if not path:
            return {"authenticated": True}
        if path == "/calls/current":
            return {"currentCall": {"state": "connected"} if self.active else None}
        return self.channel.wx(path, data, idem)

    def start(self, draft, enabled=True):
        with st.database() as db:
            st.put(db, "profile", {"wake_timers": enabled, "persona": "测试人设"})
        self.channel.incoming("one", "我再睡一会儿", stamp=self.now)
        turn = self.channel.turns()[0]
        with patch.object(providers, "chat", return_value=draft) as chat, patch.object(wake_action.time,"time",return_value=self.now):
            channel_worker.process(turn)
        return turn, chat.call_args.args[1]

    def rows(self):
        with st.database() as db:
            return [dict(row) for row in db.execute("SELECT * FROM wake_timers ORDER BY due")]

    def tick(self, delta=0):
        self.now += delta
        wake_action.step(lambda: self.now)

    def test_private_action_is_hidden_and_confirmed_delivery_becomes_history(self):
        turn, prompt = self.start("好\n[[wake:5]]")
        self.assertIn("[[wake:5]]", prompt[0]["content"])
        self.assertEqual([m[0]["text"] for m in self.channel.deliveries], ["好"])
        self.assertTrue(wake_action.queue("peer", turn["id"], 15, self.now+10))
        self.assertEqual(self.rows()[0]["due"], self.now+300)
        with patch.object(providers, "chat", return_value='{"text":"起了没","next_wake_minutes":null}') as chat:
            self.tick(299)
            chat.assert_not_called()
            self.active = True
            self.tick(1)
            chat.assert_not_called()
            self.active = False
            self.tick()
        messages = chat.call_args.args[1]
        self.assertIn("测试人设", messages[0]["content"])
        self.assertIn("距最后一条私聊消息已过 5 分钟", messages[-1]["content"])
        self.assertIn(conversation_prompt.CLOCK_HEADER, messages[-1]["content"])
        self.assertTrue(any("再睡一会儿" in m["content"] for m in messages))
        self.tick()
        self.assertEqual(self.rows()[0]["status"], "posting")
        self.tick()
        self.tick()
        self.assertEqual([m[0]["text"] for m in self.channel.deliveries], ["好", "起了没"])
        self.assertEqual(st.recent_dialogue("peer")[-1], {"role":"assistant","content":"起了没"})
        self.assertEqual(st.recent_dialogue("other"), [])

    def test_silent_wake_can_schedule_another_and_new_message_cancels_it(self):
        self.start("[[wake:5]]")
        self.assertEqual(self.channel.turns()[0]["status"], "silent")
        self.assertEqual(self.channel.deliveries, [])
        with patch.object(providers,"chat",return_value=json.dumps({"text":"","next_wake_minutes":30,"reason":"再问起床"})):
            self.tick(300)
        first, follow = self.rows()
        self.assertEqual((first["status"], follow["due"], follow["reason"]), ("silent", self.now+1800, "再问起床"))
        self.channel.incoming("later", "我已经起来了", stamp=self.now+30)
        with patch.object(providers,"chat") as chat:
            self.tick(1800)
            chat.assert_not_called()
        self.assertEqual(self.rows()[-1]["status"], "cancelled")
        self.assertEqual(self.channel.deliveries, [])

    def test_marker_default_off_and_group_prompt_has_no_wake(self):
        _, prompt = self.start("好\n[[wake:5]]", enabled=False)
        self.assertNotIn("[[wake:5]]", prompt[0]["content"])
        self.assertNotIn("[[wake:5]]", channel_worker.chat_instructions(st.DEFAULT|{"wake_timers":True}, group=True))
        self.assertEqual(self.rows(), [])
        self.assertEqual([m[0]["text"] for m in self.channel.deliveries], ["好"])

    def test_idle_check_runs_after_two_hours_and_may_end_without_contact(self):
        self.start("好")
        self.assertEqual(self.rows()[0]["due"], self.now+7200)
        with patch.object(providers,"chat",return_value='{"text":"","next_wake_minutes":null}') as chat:
            self.tick(7199)
            chat.assert_not_called()
            self.tick(1)
            self.tick(3600)
        chat.assert_called_once()
        self.assertIn("已经安静了两小时",chat.call_args.args[1][-1]["content"])
        self.assertEqual([row["status"] for row in self.rows()],["silent"])
        self.assertEqual([m[0]["text"] for m in self.channel.deliveries],["好"])
