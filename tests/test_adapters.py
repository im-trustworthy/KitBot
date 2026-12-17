import asyncio
import json

import httpx
import pytest

from kitbot.adapters.console import ConsoleAdapter
from kitbot.adapters.groupme import GroupMeAdapter
from kitbot.adapters.slack import SlackAdapter, slack_escape, strip_slack_markup
from kitbot.core.message import Image, IncomingMessage, Reply, Video

SECRET = "s" * 24


class Recorder:
    def __init__(self, reply: Reply | None = None):
        self.messages: list[IncomingMessage] = []
        self.reply = reply

    async def __call__(self, msg, working=None):
        self.messages.append(msg)
        return self.reply


def groupme(handler, posts, **kwargs) -> GroupMeAdapter:
    def transport(req: httpx.Request) -> httpx.Response:
        if req.url.host == "image.groupme.com":
            posts.append(("image", req.headers.get("x-access-token"), req.content))
            return httpx.Response(200, json={"payload": {"picture_url": "https://i.groupme.com/1"}})
        posts.append(("post", None, json.loads(req.content)))
        return httpx.Response(202)

    http = httpx.AsyncClient(transport=httpx.MockTransport(transport))
    return GroupMeAdapter(
        handler,
        kwargs.pop("settings", {}),
        callback_secret=SECRET,
        default_bot_id="bot-1",
        http=http,
        **kwargs,
    )


async def call(adapter: GroupMeAdapter, path: str, payload) -> httpx.Response:
    transport = httpx.ASGITransport(app=adapter.web)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(path, json=payload)
    await asyncio.gather(*adapter._tasks)
    return response


CALLBACK = {
    "group_id": "123",
    "id": "m1",
    "name": "Sam",
    "sender_type": "user",
    "user_id": "42",
    "text": "kit hello",
    "attachments": [],
}


async def test_groupme_callback_needs_the_secret(caplog):
    recorder, posts = Recorder(Reply("hi")), []
    adapter = groupme(recorder, posts)
    assert (await call(adapter, "/groupme/wrong", CALLBACK)).status_code == 404
    assert recorder.messages == []
    assert "rejected a callback with the wrong secret" in caplog.text
    assert (await call(adapter, f"/groupme/{SECRET}", CALLBACK)).status_code == 200
    msg = recorder.messages[0]
    assert (msg.platform, msg.chat_id, msg.user_name, msg.text) == (
        "groupme",
        "123",
        "Sam",
        "kit hello",
    )
    assert posts == [("post", None, {"bot_id": "bot-1", "text": "hi"})]


async def test_groupme_ignores_bots_and_system_messages():
    recorder, posts = Recorder(Reply("hi")), []
    adapter = groupme(recorder, posts)
    for sender in ("bot", "system"):
        await call(adapter, f"/groupme/{SECRET}", dict(CALLBACK, sender_type=sender))
    assert recorder.messages == []


async def test_groupme_maps_groups_to_bots():
    recorder, posts = Recorder(Reply("hi")), []
    adapter = groupme(recorder, posts, bots={"555": "bot-555"})
    await call(adapter, f"/groupme/{SECRET}", dict(CALLBACK, group_id="555"))
    assert posts[0][2]["bot_id"] == "bot-555"


async def test_groupme_never_answers_an_unmapped_group_through_another_groups_bot():
    recorder, posts = Recorder(Reply("hi")), []
    adapter = groupme(recorder, posts, bots={"555": "bot-555"})
    await call(adapter, f"/groupme/{SECRET}", dict(CALLBACK, group_id="999"))
    assert recorder.messages == []
    assert posts == []


def test_groupme_parse_bots():
    assert GroupMeAdapter.parse_bots("1:a, 2:b,") == {"1": "a", "2": "b"}
    assert GroupMeAdapter.parse_bots("") == {}
    with pytest.raises(ValueError, match="group_id:bot_id"):
        GroupMeAdapter.parse_bots("1a")


async def test_groupme_busy_port_is_an_error_not_an_exit():
    import socket

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        adapter = groupme(Recorder(), [], settings={"host": "127.0.0.1", "port": port})
        with pytest.raises(RuntimeError, match=f"port {port}"):
            await asyncio.wait_for(adapter.run(), timeout=10)


def test_slack_escapes_outgoing_markup():
    assert slack_escape("<!channel> a & b <https://x|y>") == (
        "&lt;!channel&gt; a &amp; b &lt;https://x|y&gt;"
    )


def test_telegram_ignores_edited_messages():
    from datetime import datetime

    from telegram import Chat, Message, Update, User

    from kitbot.adapters.telegram import NEW_MESSAGES

    msg = Message(
        message_id=1,
        date=datetime.now(),
        chat=Chat(id=-100, type="group"),
        from_user=User(id=42, first_name="Sam", is_bot=False),
        text="kit hi",
    )
    assert NEW_MESSAGES.check_update(Update(update_id=1, message=msg))
    assert not NEW_MESSAGES.check_update(Update(update_id=2, edited_message=msg))


async def test_groupme_splits_long_replies():
    recorder, posts = Recorder(Reply("word " * 500)), []
    await call(groupme(recorder, posts), f"/groupme/{SECRET}", CALLBACK)
    assert len(posts) == 3
    assert all(len(p[2]["text"]) <= 1000 for p in posts)


async def test_groupme_uploads_images_with_access_token():
    recorder, posts = Recorder(Reply("", image=Image(data=b"png", mime_type="image/png"))), []
    adapter = groupme(recorder, posts, access_token="tok")
    await call(adapter, f"/groupme/{SECRET}", CALLBACK)
    assert posts[0] == ("image", "tok", b"png")
    assert posts[1][2] == {"bot_id": "bot-1", "text": "", "picture_url": "https://i.groupme.com/1"}


async def test_groupme_image_without_access_token_explains():
    recorder, posts = Recorder(Reply("", image=Image(data=b"png"))), []
    await call(groupme(recorder, posts), f"/groupme/{SECRET}", CALLBACK)
    assert "GROUPME_ACCESS_TOKEN" in posts[0][2]["text"]


async def test_groupme_healthz():
    adapter = groupme(Recorder(), [])
    transport = httpx.ASGITransport(app=adapter.web)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/healthz")).json() == {"ok": True}


class FakeSlackClient:
    def __init__(self):
        self.posts = []
        self.uploads = []

    async def users_info(self, user):
        return {"user": {"profile": {"display_name": "Sam"}}}

    async def chat_postMessage(self, **kwargs):
        self.posts.append(kwargs)

    async def files_upload_v2(self, **kwargs):
        self.uploads.append(kwargs)


def slack(recorder) -> SlackAdapter:
    adapter = SlackAdapter(recorder, {}, bot_token="xoxb-test", app_token="xapp-test")
    adapter.bot_user_id = "UBOT"
    return adapter


async def test_slack_mention_is_handled_once():
    recorder, client = Recorder(Reply("hello")), FakeSlackClient()
    adapter = slack(recorder)
    event = {
        "type": "app_mention",
        "user": "U1",
        "channel": "C1",
        "ts": "1.1",
        "team": "T1",
        "text": "<@UBOT> what's up",
    }
    await adapter._on_event(event, client)
    await adapter._on_event(dict(event, type="message", channel_type="channel"), client)
    assert len(recorder.messages) == 1
    msg = recorder.messages[0]
    assert msg.addressed and msg.text == "what's up" and msg.user_name == "Sam"
    assert msg.scope_ids == ("T1",)
    assert client.posts == [
        {
            "channel": "C1",
            "text": "hello",
            "thread_ts": None,
            "unfurl_links": False,
            "unfurl_media": False,
        }
    ]


async def test_slack_ignores_bots_edits_and_itself():
    recorder, client = Recorder(Reply("x")), FakeSlackClient()
    adapter = slack(recorder)
    base = {"type": "message", "user": "U1", "channel": "C1", "text": "kit hi"}
    await adapter._on_event(dict(base, ts="1", bot_id="B1"), client)
    await adapter._on_event(dict(base, ts="2", subtype="message_changed"), client)
    await adapter._on_event(dict(base, ts="3", user="UBOT"), client)
    assert recorder.messages == []


async def test_slack_replies_in_thread_and_uploads_images():
    recorder = Recorder(Reply("caption", image=Image(data=b"png", mime_type="image/png")))
    client = FakeSlackClient()
    event = {
        "type": "message",
        "user": "U1",
        "channel": "C1",
        "ts": "5",
        "thread_ts": "4",
        "text": "kit image a fox",
    }
    await slack(recorder)._on_event(event, client)
    upload = client.uploads[0]
    assert upload["channel"] == "C1" and upload["thread_ts"] == "4"
    assert upload["file"] == b"png" and upload["filename"] == "image.png"
    assert upload["initial_comment"] == "caption"


def test_strip_slack_markup():
    text = "see <https://a.example|a link> and <https://b.example> in <#C1|general> &amp; more"
    assert (
        strip_slack_markup(text) == "see https://a.example and https://b.example in #general & more"
    )


async def test_console_round_trip(monkeypatch, capsys, tmp_path):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("kit hi\n\nkit image fox\nexit\n"))
    replies = [Reply("hello!"), Reply("", image=Image(data=b"png", mime_type="image/png"))]

    async def handler(msg, working=None):
        await working()
        return replies.pop(0)

    adapter = ConsoleAdapter(handler, bot_name="Kit", image_dir=str(tmp_path / "imgs"))
    await asyncio.wait_for(adapter.run(), timeout=5)
    out = capsys.readouterr().out
    assert "Kit> hello!" in out
    saved = list((tmp_path / "imgs").iterdir())
    assert len(saved) == 1 and saved[0].read_bytes() == b"png"


@pytest.mark.parametrize("platform", ["telegram", "discord"])
def test_platform_adapters_import(platform):
    module = __import__(f"kitbot.adapters.{platform}", fromlist=["x"])
    assert module


async def test_groupme_collects_pictures_and_fetches_them_only_on_demand():
    recorder, posts = Recorder(Reply("ok")), []
    fetched = []

    def transport(req):
        if req.url.host == "i.groupme.com":
            fetched.append(str(req.url))
            return httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"})
        posts.append(json.loads(req.content))
        return httpx.Response(202)

    adapter = GroupMeAdapter(
        recorder,
        {},
        callback_secret=SECRET,
        default_bot_id="bot-1",
        http=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
    )
    payload = dict(
        CALLBACK,
        attachments=[
            {"type": "image", "url": "https://i.groupme.com/abc"},
            {"type": "location", "lat": "1"},
            {"type": "image", "url": "http://insecure.example/x"},
        ],
    )
    await call(adapter, f"/groupme/{SECRET}", payload)
    msg = recorder.messages[0]
    assert len(msg.pictures) == 1 and fetched == []
    image = await msg.pictures[0].fetch()
    assert image.data == b"jpg" and image.mime_type == "image/jpeg"


async def test_groupme_posts_videos_as_links():
    recorder, posts = Recorder(Reply("", video=Video(url="https://vidgen.test/v.mp4"))), []
    await call(groupme(recorder, posts), f"/groupme/{SECRET}", CALLBACK)
    assert posts[0][2]["text"] == "https://vidgen.test/v.mp4"


async def test_slack_collects_shared_pictures():
    recorder = Recorder(None)
    event = {
        "type": "message",
        "user": "U1",
        "channel": "C1",
        "ts": "5",
        "text": "kit what is this?",
        "files": [
            {"mimetype": "image/png", "url_private_download": "https://files.slack.test/a.png"},
            {"mimetype": "application/pdf", "url_private_download": "https://files.slack.test/b"},
            {"mimetype": "image/jpeg", "size": 50 * 1024 * 1024, "url_private": "https://f/c"},
        ],
    }
    await slack(recorder)._on_event(event, FakeSlackClient())
    assert len(recorder.messages[0].pictures) == 1


async def test_slack_uploads_videos():
    recorder = Recorder(Reply("", video=Video(data=b"mp4")))
    client = FakeSlackClient()
    event = {"type": "message", "user": "U1", "channel": "C1", "ts": "5", "text": "kit video x"}
    await slack(recorder)._on_event(event, client)
    assert client.uploads[0]["file"] == b"mp4"
    assert client.uploads[0]["filename"] == "video.mp4"


def test_telegram_collects_the_photo_and_the_replied_to_picture():
    from types import SimpleNamespace

    from kitbot.adapters.telegram import pictures_in

    photo = [SimpleNamespace(file_id="small", file_size=10)]
    replied = SimpleNamespace(
        photo=None,
        document=SimpleNamespace(file_id="doc", file_size=5, mime_type="image/png"),
        reply_to_message=None,
    )
    message = SimpleNamespace(photo=photo, document=None, reply_to_message=replied)
    assert len(pictures_in(message, bot=None)) == 2


async def test_telegram_downloads_the_largest_photo():
    from types import SimpleNamespace

    from kitbot.adapters.telegram import pictures_in

    async def download():
        return bytearray(b"img")

    asked = []

    class Bot:
        async def get_file(self, file_id):
            asked.append(file_id)
            return SimpleNamespace(download_as_bytearray=download)

    photo = [
        SimpleNamespace(file_id="small", file_size=10),
        SimpleNamespace(file_id="big", file_size=99),
    ]
    message = SimpleNamespace(photo=photo, document=None, reply_to_message=None)
    image = await pictures_in(message, Bot())[0].fetch()
    assert asked == ["big"] and image.data == b"img" and image.mime_type == "image/jpeg"


def test_discord_collects_image_attachments_only():
    from types import SimpleNamespace

    from kitbot.adapters.discord import pictures_in

    attachments = [
        SimpleNamespace(content_type="image/png", size=10),
        SimpleNamespace(content_type="video/mp4", size=10),
        SimpleNamespace(content_type="image/webp; charset=x", size=10),
        SimpleNamespace(content_type="image/jpeg", size=99 * 1024 * 1024),
    ]
    message = SimpleNamespace(attachments=attachments, reference=None)
    assert len(pictures_in(message)) == 2


async def test_console_saves_videos(monkeypatch, capsys, tmp_path):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("kit video a fox\nexit\n"))

    async def handler(msg, working=None):
        return Reply("", video=Video(data=b"mp4"))

    adapter = ConsoleAdapter(handler, bot_name="Kit", image_dir=str(tmp_path / "out"))
    await asyncio.wait_for(adapter.run(), timeout=5)
    saved = list((tmp_path / "out").iterdir())
    assert len(saved) == 1 and saved[0].name.endswith("video.mp4")
    assert "video saved" in capsys.readouterr().out
