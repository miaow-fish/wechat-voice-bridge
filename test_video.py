"""Video messages and Channels cards use real extracted images with a fake transport."""
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import channel_state as st
import channel_worker as worker
import providers
import test_channel
import video_input
from wechat_case import UnavailableMedia


class VideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"video.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=red:s=160x90:r=10:d=2",
                            "-f","lavfi","-i","sine=f=800:r=16000:d=2",
                            "-c:v","mpeg4","-c:a","aac","-shortest",str(path)],check=True,timeout=12)
            cls.video=path.read_bytes()
            cls.cover=video_input.ffmpeg(path,"-frames:v","1","-c:v","mjpeg","-f","image2pipe")

    def setUp(self):
        self.channel=test_channel.ChannelTest()
        self.addCleanup(self.channel.doCleanups)
        self.channel.setUp()
        self.channel.bind()

    def test_native_clip_reaches_chat_with_actual_frames_and_transcript(self):
        self.channel.incoming("clip","",kind=43)
        turn=self.channel.turns()[0]
        with patch.object(video_input,"media",return_value=self.video) as download, \
             patch.object(providers,"recognize_pcm",return_value="桌上有个红盒子") as transcribe, \
             patch.object(providers,"chat",return_value="看到了") as chat:
            worker.process(turn)
        download.assert_called_once_with("clip",("normal","original"),max_bytes=video_input.MAX_BYTES,kind="video")
        self.assertGreater(len(transcribe.call_args.args[1]),32000)
        self.assertTrue(chat.call_args.kwargs["vision"])
        parts=chat.call_args.args[1][-1]["content"]
        self.assertEqual(sum(part["type"]=="image_url" for part in parts),2)
        self.assertTrue(any("桌上有个红盒子" in part.get("text","") for part in parts))
        self.assertIn("桌上有个红盒子",st.recent_dialogue("peer")[0]["content"])

    def test_video_account_card_falls_back_to_its_cover_with_clear_status(self):
        self.channel.messages["clip"]={"id":"clip","body":"","threadId":"peer","senderId":"peer",
                                      "direction":"incoming","type":49,"appMessageType":51,
                                      "link":{"sourceName":"测试作者","description":"测试说明"}}
        with st.database() as db:
            worker.ingest(db,{"kind":"message.committed","createdAt":datetime.fromtimestamp(time.time(),timezone.utc).isoformat(),
                              "data":{"origin":"live","direction":"incoming","threadId":"peer","messageId":"clip"}})
            row=db.execute("SELECT * FROM incoming WHERE id='clip'").fetchone()
        self.assertEqual(row["kind"],43)
        self.assertIn("测试作者",row["body"])
        with patch.object(video_input,"media",side_effect=[UnavailableMedia("expired"),self.cover]):
            parts,lines,sources=worker.input_parts([row],st.DEFAULT)
        self.assertIn("随附画面是封面",parts[0]["text"])
        self.assertIn("本轮没有收到视频对白转写",parts[0]["text"])
        self.assertEqual(parts[1]["type"],"image_url")
        self.assertEqual(lines,["〔微信视频号〕"])
        self.assertEqual(sources,["微信视频"])

class MomentVideoTest(unittest.TestCase):
    def test_clip_and_cover(self):
        import base64, moments_daily
        VideoTest.setUpClass()
        def parts(mime, data):
            url = "data:"+mime+";base64,"+base64.b64encode(data).decode()
            return moments_daily.photo_parts([{"mediaType":6,"previewDataUrl":url}], {"asr":"enabled"})
        with patch.object(video_input.providers,"recognize_pcm",return_value="测试对白") as speech:
            result = parts("video/mp4",VideoTest.video)
            self.assertEqual(sum(p["type"]=="image_url" for p in result),2)
            self.assertIn("测试对白",result[0]["text"])
            speech.assert_called_once()
        self.assertIn("仅视频封面",parts("image/jpeg",VideoTest.cover)[0]["text"])
        self.assertEqual([],parts("video/mp4",b"invalid"))
