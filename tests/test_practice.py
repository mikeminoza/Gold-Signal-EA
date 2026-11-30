from types import SimpleNamespace

from conftest import T0
from goldsignals.db import get_setting, latest_parse, pending_review_count
from goldsignals.models import Signal
from goldsignals.practice import OWNER_KEY, make_practice_handlers

SIG = "Gold buy now @ 4180-4185\nSL: 4175\nTP: Open"


class FakeBotClient:
    def __init__(self):
        self.sent = []

    async def send_message(self, entity, text, buttons=None, parse_mode=None):
        self.sent.append((entity, text, buttons))


class FakeEvent:
    def __init__(self, sender_id, text, mid=1, reply_to=None, data=b"", edit_date=None):
        self.sender_id = sender_id
        self.raw_text = text
        self.is_private = True
        self.data = data
        self.message = SimpleNamespace(
            id=mid,
            date=T0,
            message=text,
            reply_to=SimpleNamespace(reply_to_msg_id=reply_to) if reply_to else None,
            edit_date=edit_date,
            photo=None,
            action=None,
        )
        self.responses = []
        self.edits = []
        self.answered = False

    async def respond(self, text, buttons=None, parse_mode=None):
        self.responses.append((text, buttons))

    async def edit(self, text, buttons=None, parse_mode=None):
        self.edits.append(text)

    async def answer(self, *args, **kwargs):
        self.answered = True


def handlers(conn, settings, bot):
    return make_practice_handlers(bot, conn, settings, now=lambda: T0)


async def start(on_message, sender=111):
    ev = FakeEvent(sender, "/start", mid=1)
    await on_message(ev)
    return ev


async def test_first_start_claims_owner(conn, settings):
    on_message, _, _ = handlers(conn, settings, FakeBotClient())
    ev = await start(on_message)
    assert get_setting(conn, OWNER_KEY) == "111"
    assert "practice" in ev.responses[0][0].lower()


async def test_message_before_start_ignored(conn, settings):
    bot = FakeBotClient()
    on_message, _, _ = handlers(conn, settings, bot)
    ev = FakeEvent(111, SIG, mid=2)
    await on_message(ev)
    assert ev.responses == [] and bot.sent == [] and get_setting(conn, OWNER_KEY) is None


async def test_stranger_after_claim_ignored(conn, settings):
    bot = FakeBotClient()
    on_message, _, _ = handlers(conn, settings, bot)
    await start(on_message)
    ev = FakeEvent(999, SIG, mid=2)
    await on_message(ev)
    assert ev.responses == [] and bot.sent == [] and latest_parse(conn, 2) is None
    stranger_start = FakeEvent(999, "/start", mid=3)
    await on_message(stranger_start)
    assert stranger_start.responses == [] and get_setting(conn, OWNER_KEY) == "111"


async def test_practice_signal_gets_real_alert(conn, settings):
    bot = FakeBotClient()
    on_message, _, _ = handlers(conn, settings, bot)
    await start(on_message)
    await on_message(FakeEvent(111, SIG, mid=2))
    assert bot.sent[0][0] == 111 and "GOLD BUY" in bot.sent[0][1] and "0.01 lots" in bot.sent[0][1]
    assert isinstance(latest_parse(conn, 2), Signal)


async def test_reply_links_followup_to_that_signal(conn, settings):
    bot = FakeBotClient()
    on_message, _, _ = handlers(conn, settings, bot)
    await start(on_message)
    await on_message(FakeEvent(111, SIG, mid=2))
    await on_message(FakeEvent(111, "Move SL to BE", mid=3, reply_to=2))
    assert "4180.00" in bot.sent[1][1] and "breakeven" in bot.sent[1][1]


async def test_chatter_gets_quiet_note(conn, settings):
    bot = FakeBotClient()
    on_message, _, _ = handlers(conn, settings, bot)
    await start(on_message)
    ev = FakeEvent(111, "Good morning traders", mid=2)
    await on_message(ev)
    assert bot.sent == [] and "stay quiet" in ev.responses[0][0]


async def test_commands_work_in_practice(conn, settings):
    on_message, _, _ = handlers(conn, settings, FakeBotClient())
    await start(on_message)
    await on_message(FakeEvent(111, SIG, mid=2))
    ev = FakeEvent(111, "/status", mid=3)
    await on_message(ev)
    assert "Signals: 1" in ev.responses[0][0]


async def test_unreadable_then_button_labels_it(conn, settings):
    bot = FakeBotClient()
    on_message, _, on_callback = handlers(conn, settings, bot)
    await start(on_message)
    await on_message(FakeEvent(111, "buy again if price comes back to 4160", mid=2))
    assert pending_review_count(conn) == 1 and bot.sent[0][2] is not None
    stranger = FakeEvent(999, "", data=b"rv:ignore:2")
    await on_callback(stranger)
    assert pending_review_count(conn) == 1 and stranger.edits == []
    ev = FakeEvent(111, "", data=b"rv:ignore:2")
    await on_callback(ev)
    assert pending_review_count(conn) == 0 and "Not a trade" in ev.edits[0]


async def test_edit_changing_sl_sends_edit_alert(conn, settings):
    bot = FakeBotClient()
    on_message, on_edit, _ = handlers(conn, settings, bot)
    await start(on_message)
    await on_message(FakeEvent(111, SIG, mid=2))
    await on_edit(FakeEvent(111, SIG.replace("4175", "4172"), mid=2, edit_date=T0))
    assert "4175.00" in bot.sent[1][1] and "4172.00" in bot.sent[1][1]
