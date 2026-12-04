from datetime import UTC, datetime

import pytest

from goldsignals.db import connect

T0 = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


class FakeNotifier:
    def __init__(self):
        self.sent: list[tuple[str, list[tuple[str, str]] | None]] = []

    async def send(self, text, buttons=None, key=None):
        self.sent.append((text, buttons))


@pytest.fixture
def settings(tmp_path):
    from goldsignals.config import Settings

    return Settings(api_id=1, api_hash="x", bot_token="x", group=None, data_dir=tmp_path, balance=1000.0)


@pytest.fixture
def notifier():
    return FakeNotifier()


@pytest.fixture
def sent(notifier):
    return notifier.sent


@pytest.fixture
def pipe(conn, settings, notifier):
    from goldsignals.pipeline import Pipeline

    return Pipeline(conn, settings, notifier, now=lambda: T0)


@pytest.fixture(autouse=True)
def no_real_mt5(monkeypatch):
    """Tests must never reach the user's MetaTrader 5: importing the package would let it launch the terminal."""
    import sys

    monkeypatch.setitem(sys.modules, "MetaTrader5", None)  # makes `import MetaTrader5` fail


@pytest.fixture(autouse=True)
def no_real_gemini(monkeypatch):
    """Tests must never send anything to Google: no key from this PC's environment, and no network call."""
    import goldsignals.gemini as gemini

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach Gemini: pass `post=` to GeminiReader")

    monkeypatch.setattr(gemini, "_http_post", refuse)
    monkeypatch.setattr(gemini.GeminiReader.__init__, "__defaults__",
                        (gemini.DEFAULT_MODEL, refuse, gemini.TIMEOUT))


@pytest.fixture(autouse=True)
def no_real_prices(monkeypatch):
    """Tests never download gold prices: Results and the Bridge get a stand-in, or this refuses."""
    import goldsignals.prices as prices

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to download gold prices: pass `download=` (or `price_download=`)")

    monkeypatch.setattr(prices, "_download", refuse)


@pytest.fixture(autouse=True)
def quiet_sound(monkeypatch):
    """No test beeps: the new-signal sound is recorded instead of played."""
    from goldsignals.desktop import sound

    played = []
    monkeypatch.setattr(sound, "play", played.append)
    return played
