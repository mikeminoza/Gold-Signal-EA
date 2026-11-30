from conftest import T0
from goldsignals.bot import BotNotifier, handle_command, handle_review_callback, make_handlers
from goldsignals.db import (
    add_review,
    get_setting,
    labelled_messages,
    pending_review_count,
    save_message,
    save_parse,
    stats,
)
from goldsignals.models import Direction, RawMessage, Signal, Unreadable

BUY = Signal(Direction.BUY, 2645.0, 2650.0, 2640.0, (), True, True)


class FakeEvent:
    def __init__(self, sender_id, raw_text="", data=b""):
        self.sender_id = sender_id
        self.raw_text = raw_text
        self.data = data
        self.responses = []
        self.edits = []
        self.answered = False

    async def respond(self, text, buttons=None, parse_mode=None):
        self.responses.append((text, buttons))

    async def edit(self, text, buttons=None, parse_mode=None):
        self.edits.append(text)

    async def answer(self, *args, **kwargs):
        self.answered = True


class FakeBotClient:
    def __init__(self):
        self.sent = []

    async def send_message(self, entity, text, buttons=None, parse_mode=None):
        self.sent.append((entity, text, buttons))


def queue_review(conn, mid=5, text="buy gold above 2650 maybe"):
    save_message(conn, RawMessage(mid, T0, text))
    save_parse(conn, mid, 0, Unreadable("no rule matched"))
    add_review(conn, mid)


def test_risk_command_validates_and_saves(conn, settings):
    assert "0.5%" in handle_command("/risk 0.5", conn, settings).text
    assert get_setting(conn, "risk_pct") == "0.5"
    rejected = handle_command("/risk 9", conn, settings)
    assert "between 0.1 and 5" in rejected.text and get_setting(conn, "risk_pct") == "0.5"  # unchanged


def test_balance_command(conn, settings):
    assert "1,000.00" in handle_command("/balance 1000", conn, settings).text
    assert get_setting(conn, "balance") == "1000.0"
    assert "positive" in handle_command("/balance -5", conn, settings).text
    assert get_setting(conn, "balance") == "1000.0"


def test_command_with_bot_username_suffix(conn, settings):
    assert "0.7%" in handle_command("/risk@MyGoldBot 0.7", conn, settings).text


def test_status_shows_counts(conn, settings):
    save_message(conn, RawMessage(1, T0, "signal"))
    save_parse(conn, 1, 0, BUY)
    queue_review(conn)
    text = handle_command("/status", conn, settings).text
    assert "Messages saved: 2" in text and "1 to review" in text and "Signals: 1" in text


def test_stats_counts_latest_parse_only(conn):
    save_message(conn, RawMessage(1, T0, "x"))
    save_parse(conn, 1, 0, Unreadable("first"))
    save_parse(conn, 1, 1, BUY)
    s = stats(conn)
    assert (s["messages"], s["signals"], s["followups"], s["deleted"]) == (1, 1, 0, 0)
    assert s["last_message_at"].startswith("2026-11-30T08:00")


def test_review_command_offers_buttons(conn, settings):
    queue_review(conn)
    reply = handle_command("/review", conn, settings)
    assert "buy gold above 2650 maybe" in reply.text
    assert [b[1] for b in reply.buttons] == ["rv:signal:5", "rv:followup:5", "rv:ignore:5"]


def test_review_command_when_empty(conn, settings):
    assert "Nothing to review" in handle_command("/review", conn, settings).text


def test_unknown_command_shows_help(conn, settings):
    assert "/status" in handle_command("/whatever", conn, settings).text


def test_review_callback_labels(conn):
    queue_review(conn)
    reply = handle_review_callback("rv:ignore:5", conn)
    assert labelled_messages(conn) == [("buy gold above 2650 maybe", "ignore")]
    assert "Not a trade" in reply.text and "0 left" in reply.text


def test_review_callback_bad_data(conn):
    assert "expired" in handle_review_callback("rv:nonsense", conn).text


async def test_owner_command_gets_reply(conn, settings):
    on_command, _ = make_handlers(111, conn, settings)
    ev = FakeEvent(sender_id=111, raw_text="/risk 2")
    await on_command(ev)
    assert "2.0%" in ev.responses[0][0] and get_setting(conn, "risk_pct") == "2.0"


async def test_stranger_command_ignored(conn, settings):
    on_command, _ = make_handlers(111, conn, settings)
    ev = FakeEvent(sender_id=999, raw_text="/risk 3")
    await on_command(ev)
    assert ev.responses == [] and get_setting(conn, "risk_pct") is None


async def test_stranger_callback_ignored(conn, settings):
    queue_review(conn)
    _, on_callback = make_handlers(111, conn, settings)
    ev = FakeEvent(sender_id=999, data=b"rv:ignore:5")
    await on_callback(ev)
    assert pending_review_count(conn) == 1 and ev.edits == []


async def test_owner_callback_labels_and_edits(conn, settings):
    queue_review(conn)
    _, on_callback = make_handlers(111, conn, settings)
    ev = FakeEvent(sender_id=111, data=b"rv:signal:5")
    await on_callback(ev)
    assert pending_review_count(conn) == 0 and "Signal" in ev.edits[0] and ev.answered


async def test_notifier_sends_to_owner_with_buttons():
    bot = FakeBotClient()
    await BotNotifier(bot, 111).send("hi", [("Signal", "rv:signal:5")])
    assert bot.sent[0][0] == 111 and bot.sent[0][1] == "hi"
    button = bot.sent[0][2][0][0]  # Telethon 1.46: KeyboardInlineButton(text, type=InlineButtonTypeCallback(data))
    assert button.text == "Signal" and button.type.data == b"rv:signal:5"


async def test_notifier_without_buttons():
    bot = FakeBotClient()
    await BotNotifier(bot, 111).send("hi")
    assert bot.sent[0][2] is None


def test_review_callback_reply_fits_telegram_limit(conn):
    queue_review(conn, mid=7, text="buy " + "x" * 5000)
    assert len(handle_review_callback("rv:ignore:7", conn).text) < 4000


def test_balance_rejects_infinity_and_nan(conn, settings):  # M1
    for bad in ("inf", "nan", "-inf"):
        assert "positive" in handle_command(f"/balance {bad}", conn, settings).text
    assert get_setting(conn, "balance") is None


async def test_bot_messages_are_sent_as_plain_text():  # M6
    class Client:
        def __init__(self):
            self.kwargs = None

        async def send_message(self, entity, text, buttons=None, parse_mode="md"):
            self.kwargs = {"parse_mode": parse_mode}

    c = Client()
    await BotNotifier(c, 1).send("** entry slowly [x](http://y)")
    assert c.kwargs == {"parse_mode": None}
