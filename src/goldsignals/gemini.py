"""Reads the group messages the rules can't, with Google's Gemini (a free API key from Google AI Studio).

Only messages the rules in reader.py can't read come here, so most of the group's posts never leave this PC.
Gemini answers in a fixed JSON shape, and its reading passes the same sanity checks as the rules' (an SL on
the wrong side, a price far off): a reading that doesn't add up is kept as Unreadable for the user to look at,
never traded on. When Gemini can't answer at all (no key, no internet, its daily limit) the caller gets
AiUnavailable, keeps the message waiting and asks again later.

The user's examples (messages they picked and checked in the app) go along with every question, so Gemini
learns the group's style.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from dotenv import dotenv_values

from goldsignals.models import Direction, FollowUp, FollowUpKind, Ignored, ParseResult, Signal, Unreadable
from goldsignals.reader import check_signal, written_numbers

DEFAULT_MODEL = "gemini-3.5-flash-lite"  # fast and cheap; change with gemini_model in config.toml
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
KEY_PAGE = "https://aistudio.google.com/apikey"
TIMEOUT = 20.0  # seconds
CHAT_TIMEOUT = 45.0  # seconds, for an answer on the Ask page (a longer prompt than one message)
MAX_EXAMPLES = 20  # the newest ones; each costs a little on every question

NOT_SET_UP = "Gemini isn't set up: add your Gemini API key in Settings."

INSTRUCTIONS = """\
You read messages from a Telegram group that posts gold (XAUUSD) trading signals, and say what each one means.

kind:
- "signal": a NEW trade to open. Only when the message itself gives buy or sell, an entry price (or range) AND a stop
  loss. Never guess a number that isn't written.
- "update": about a trade already posted: a take profit hit, stop loss hit, close it, close part of it, move the stop
  loss (to a price or to breakeven/entry), or cancel it.
- "not_trade": anything else: chatter, promotion, results bragging, market analysis, plans ("wait for a sell"),
  questions, polls, a signal without an exact entry or stop loss.

For a signal: entry_low and entry_high are the entry range (the same number twice for a single price). order is
"market" when it says now, instant or gives no order type, "limit" or "stop" for pending orders. tps are the take
profit prices in order; tp_open is true when it says TP open (or gives no TP and says to follow updates).
For an update: update_kinds lists everything it says to do, in order. new_sl is the new stop loss price, to_breakeven
is true for breakeven/entry. tp_index is which TP was hit (1, 2, 3...). pips is a pip count it mentions.
Fields that don't apply: null, an empty list, false or "none". why: a few words on how you decided.
"""

_KINDS = [k.value for k in FollowUpKind]
_NUMBER = {"type": ["number", "null"]}
SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["signal", "update", "not_trade"]},
        "direction": {"type": "string", "enum": ["buy", "sell", "none"]},
        "order": {"type": "string", "enum": ["market", "limit", "stop", "none"]},
        "entry_low": _NUMBER,
        "entry_high": _NUMBER,
        "sl": _NUMBER,
        "tps": {"type": "array", "items": {"type": "number"}},
        "tp_open": {"type": "boolean"},
        "update_kinds": {"type": "array", "items": {"type": "string", "enum": _KINDS}},
        "new_sl": _NUMBER,
        "to_breakeven": {"type": "boolean"},
        "tp_index": {"type": ["integer", "null"]},
        "pips": _NUMBER,
        "why": {"type": "string"},
    },
    "required": ["kind", "direction", "order", "entry_low", "entry_high", "sl", "tps", "tp_open",
                 "update_kinds", "new_sl", "to_breakeven", "tp_index", "pips", "why"],
}


class AiUnavailable(Exception):
    """Gemini couldn't answer right now (not set up, no internet, its limit reached...). The text is for the user;
    the message waits and is asked about again later."""


# --- readings <-> Gemini's answer shape -----------------------------------------------------------

def to_answer(result: ParseResult) -> dict:
    """A reading in Gemini's answer shape: how the user's examples are shown to it (and what the app's editor
    starts from)."""
    answer = {"kind": "not_trade", "direction": "none", "order": "none", "entry_low": None, "entry_high": None,
              "sl": None, "tps": [], "tp_open": False, "update_kinds": [], "new_sl": None, "to_breakeven": False,
              "tp_index": None, "pips": None}
    if isinstance(result, Signal):
        answer.update(kind="signal", direction=result.direction.value, order="market" if result.market else "limit",
                      entry_low=result.entry_low, entry_high=result.entry_high, sl=result.sl,
                      tps=list(result.tps), tp_open=result.tp_open)
    elif isinstance(result, FollowUp):
        answer.update(kind="update", update_kinds=[k.value for k in result.kinds], new_sl=result.new_sl,
                      to_breakeven=result.to_breakeven, tp_index=result.tp_index, pips=result.pips)
    return answer


def _number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = float(str(value).replace(",", "").strip())
    except ValueError:
        return None
    return n if n == n and abs(n) != float("inf") else None


def reading_from_answer(answer: dict) -> ParseResult | str:
    """A reading from Gemini's answer (or from the app's editor, which uses the same shape). Returns the reading,
    or a short reason it can't be right ("SL is not below the entry for a buy")."""
    kind = answer.get("kind")
    if kind == "not_trade":
        return Ignored()
    if kind == "signal":
        direction = answer.get("direction")
        if direction not in ("buy", "sell"):
            return "it doesn't say buy or sell"
        low, high, sl = _number(answer.get("entry_low")), _number(answer.get("entry_high")), _number(answer.get("sl"))
        if low is None and high is None:
            return "it has no entry price"
        if sl is None:
            return "it has no SL"
        low, high = (low, low) if high is None else (high, high) if low is None else (min(low, high), max(low, high))
        tps = []
        for tp in answer.get("tps") or []:
            value = _number(tp)
            if value is None:
                return f"TP {tp!r} isn't a price"
            tps.append(value)
        signal = Signal(Direction(direction), low, high, sl, tuple(tps), bool(answer.get("tp_open")),
                        market=answer.get("order") not in ("limit", "stop"))
        return check_signal(signal) or signal
    if kind == "update":
        kinds = []
        for k in answer.get("update_kinds") or []:
            if k in _KINDS and FollowUpKind(k) not in kinds:
                kinds.append(FollowUpKind(k))
        if not kinds:
            return "it doesn't say what to do"
        move = FollowUpKind.MOVE_SL in kinds
        new_sl = _number(answer.get("new_sl")) if move else None
        to_breakeven = bool(answer.get("to_breakeven")) and move and new_sl is None
        if move and new_sl is None and not to_breakeven:
            return "it moves the SL but doesn't say where to"
        if new_sl is not None and new_sl <= 0:
            return "the new SL is zero or below"
        index = answer.get("tp_index")
        tp_index = index if isinstance(index, int) and not isinstance(index, bool) and 1 <= index <= 9 else None
        pips = _number(answer.get("pips"))
        return FollowUp(tuple(kinds), new_sl=new_sl, to_breakeven=to_breakeven, pips=pips,
                        tp_index=tp_index if FollowUpKind.TP_HIT in kinds else None)
    return "Gemini's answer couldn't be understood"


# --- the API ------------------------------------------------------------------------------------------

def _http_post(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as e:  # Gemini's errors come back as JSON with a status code
        return e.code, e.read()


def env_key(env_path: Path | None) -> Callable[[], str]:
    """The key as saved in .env right now (Settings can change it while the app runs), or from the environment.
    The file is read again only when it changes: the window asks every 1.5 seconds."""
    seen: dict = {"stamp": None, "value": ""}

    def key() -> str:
        path = Path(env_path) if env_path is not None else None
        try:
            stat = path.stat() if path is not None else None
            stamp = (stat.st_mtime_ns, stat.st_size) if stat else None
        except OSError:
            stamp = None
        if stamp != seen["stamp"] or stamp is None:
            values = dotenv_values(path) if stamp is not None else {}
            seen.update(stamp=stamp, value=(values.get("GEMINI_API_KEY") or "").strip())
        return seen["value"] or os.environ.get("GEMINI_API_KEY", "").strip()
    return key


_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class GeminiReader:
    def __init__(self, key: str | Callable[[], str], model: str = DEFAULT_MODEL,
                 post: Callable[[str, dict, bytes, float], tuple[int, bytes]] = _http_post, timeout: float = TIMEOUT):
        self._key = key if callable(key) else (lambda: key)
        self.model = model if _MODEL_RE.match(model or "") else DEFAULT_MODEL
        self._post = post
        self.timeout = timeout

    @classmethod
    def from_settings(cls, settings) -> GeminiReader:
        return cls(env_key(settings.env_path), settings.gemini_model)

    def configured(self) -> bool:
        return bool(self._key())

    async def read(self, text: str, reply_text: str | None = None, examples: Iterable[tuple[str, ParseResult]] = ()) -> ParseResult:
        return await asyncio.to_thread(self.read_now, text, reply_text, list(examples))

    def read_now(self, text: str, reply_text: str | None = None, examples: Iterable[tuple[str, ParseResult]] = ()) -> ParseResult:
        """Signal, FollowUp, Ignored, or Unreadable when Gemini's reading doesn't add up. Raises AiUnavailable."""
        key = self._key()
        if not key:
            raise AiUnavailable(NOT_SET_UP)
        answer = self._ask(key, _prompt(text, reply_text, examples))
        result = reading_from_answer(answer)
        if isinstance(result, str):
            what = {"signal": "a signal", "update": "an update"}.get(answer.get("kind"), "it")
            return Unreadable(f"Gemini read {what}, but {result}")
        made_up = not_written(text, result)
        if made_up:
            what = "a signal" if isinstance(result, Signal) else "an update"
            return Unreadable(f"Gemini read {what}, but {made_up[0]:g} isn't written in the message")
        return result

    def _ask(self, key: str, prompt: str) -> dict:
        body = {
            "systemInstruction": {"parts": [{"text": INSTRUCTIONS}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": SCHEMA}}},
        }
        status, data = self._send(key, body)
        if status == 400 and "responseFormat" in _error_message(data):
            # an API version without responseFormat: the older way of asking for JSON
            body["generationConfig"] = {"responseMimeType": "application/json", "responseJsonSchema": SCHEMA}
            status, data = self._send(key, body)
        if status != 200:
            raise AiUnavailable(_explain(status, data, self.model))
        try:
            reply = json.loads(data)
            parts = reply["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            answer = json.loads(text)
        except (ValueError, KeyError, IndexError, TypeError):
            return {"kind": "?"}  # blocked or garbled: reading_from_answer says it couldn't be understood
        return answer if isinstance(answer, dict) else {"kind": "?"}

    def chat(self, system: str, turns: list[tuple[str, str]], timeout: float = CHAT_TIMEOUT) -> str:
        """A plain-text answer to a conversation: `turns` are ("user" | "model", text), the question last. Raises
        AiUnavailable (no key, no internet, Gemini refused)."""
        key = self._key()
        if not key:
            raise AiUnavailable(NOT_SET_UP)
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": role, "parts": [{"text": text}]} for role, text in turns],
        }
        url = ENDPOINT.format(model=self.model)
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        try:
            status, data = self._post(url, headers, json.dumps(body).encode("utf-8"), timeout)
        except OSError:
            raise AiUnavailable("Couldn't reach Gemini: check your internet connection.") from None
        if status != 200:
            raise AiUnavailable(_explain(status, data, self.model))
        try:
            parts = json.loads(data)["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            return ""

    def _send(self, key: str, body: dict) -> tuple[int, bytes]:
        url = ENDPOINT.format(model=self.model)
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        try:
            return self._post(url, headers, json.dumps(body).encode("utf-8"), self.timeout)
        except OSError:  # no internet, DNS, timeout
            raise AiUnavailable("Couldn't reach Gemini: check your internet connection.") from None


def not_written(text: str, reading: ParseResult) -> list[float]:
    """The prices in Gemini's reading that the message doesn't have: its entry, SL and TPs, or an update's new SL.
    A reading with one is never traded: it goes to the user to check instead."""
    if isinstance(reading, Signal):
        prices = [reading.entry_low, reading.entry_high, reading.sl, *reading.tps]
    elif isinstance(reading, FollowUp) and reading.new_sl is not None:
        prices = [reading.new_sl]
    else:
        return []
    written = written_numbers(text)
    return [p for p in prices if p not in written]


def _prompt(text: str, reply_text: str | None, examples: Iterable[tuple[str, ParseResult]]) -> str:
    parts = []
    shown = [(t, r) for t, r in examples if t.strip()][-MAX_EXAMPLES:]
    if shown:
        parts.append("Examples from this group, checked by the user:")
        for example_text, reading in shown:
            parts.append(f"Message:\n<<<\n{example_text.strip()}\n>>>\nAnswer: {json.dumps(to_answer(reading))}")
        parts.append("Now the new message.")
    if reply_text:
        parts.append(f"It is a reply to this earlier message:\n<<<\n{reply_text.strip()}\n>>>")
    parts.append(f"Message:\n<<<\n{text.strip()}\n>>>")
    return "\n\n".join(parts)


def _error_message(data: bytes) -> str:
    try:
        error = json.loads(data).get("error") or {}
        details = " ".join(str(d.get("reason", "")) for d in error.get("details") or [] if isinstance(d, dict))
        return f"{error.get('status', '')} {error.get('message', '')} {details}".strip()
    except (ValueError, AttributeError):
        return data[:200].decode("utf-8", "replace")


def _explain(status: int, data: bytes, model: str) -> str:
    """What went wrong, in words for the user."""
    message = _error_message(data)
    if "API_KEY_INVALID" in message or "API key" in message or status in (401, 403):
        return "Gemini rejected the API key: check it in Settings."
    if status == 404:
        return f"Gemini has no model called {model}: change gemini_model in config.toml."
    if status == 429:
        return "Gemini's limit is used up for now (the free tier allows a set number of questions a day)."
    if status >= 500:
        return "Gemini is having trouble right now."
    return f"Gemini said: {message[:200]}" if message else f"Gemini answered with error {status}."
