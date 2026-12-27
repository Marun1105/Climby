# -*- coding: utf-8 -*-
# test_answer_stream.py — an answer shown while it is written (answer_stream.py).
#
# The Anthropic client here is the real one, reading a real event stream; only
# the network under it is replaced. So what is tested is what the SDK hands
# over, not what a stub was written to look like.
#
# Run:  python -m pytest test_answer_stream.py -q
import json
import os
import tempfile
import time

_tmp_db = os.path.join(tempfile.mkdtemp(), "stream.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db}"
os.environ["JWT_SECRET"] = "test-secret"
os.environ["TRUSTED_PROXY_HOPS"] = "0"

import anyio  # noqa: E402
import httpx2 as httpx  # noqa: E402  (what the Anthropic SDK is built on)
import pytest  # noqa: E402
from anthropic import Anthropic  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import rate_limit  # noqa: E402
import relay  # noqa: E402
import server  # noqa: E402
import usage  # noqa: E402
from answer_stream import Gate, strip_marked_blocks  # noqa: E402
from conftest import student_headers  # noqa: E402
from db import SessionLocal  # noqa: E402
from models import ScanHistory, User  # noqa: E402

client = TestClient(server.app)
LONG = "Start with what the two fractions have in common. " * 5     # past Gate.FIRST


@pytest.fixture(autouse=True)
def _no_real_model_calls():
    """Replaces conftest's guard, which blocks the SDK's stream(): nothing here
    can reach the network, because the transport below is the network."""


# ------------------------------------------------------------ a stand-in for the API

class Script(httpx.SyncByteStream):
    """The events of one answer, one chunk each, and whether it was hung up on."""

    def __init__(self, events):
        self.events = events
        self.sent = 0
        self.closed_early = False
        self.whole = False

    def __iter__(self):
        for event in self.events:
            if isinstance(event, Exception):
                raise event
            self.sent += 1
            yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
        self.whole = True

    def close(self):
        self.closed_early = not self.whole


def start(input_tokens=1000):
    return {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": [],
        "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": 1}}}


def text(i, *pieces, cite=None):
    out = [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}}]
    out += [{"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": p}} for p in pieces]
    if cite:
        out.append({"type": "content_block_delta", "index": i, "delta": {"type": "citations_delta", "citation": {
            "type": "web_search_result_location", "url": cite[1], "title": cite[0],
            "encrypted_index": "x", "cited_text": "…"}}})
    return out + [{"type": "content_block_stop", "index": i}]


def tool(i, name):
    result = ({"type": "advisor_result", "text": "Use similar triangles."} if name == "advisor" else [])
    return [
        {"type": "content_block_start", "index": i, "content_block": {
            "type": "server_tool_use", "id": f"srv_{i}", "name": name, "input": {}}},
        {"type": "content_block_stop", "index": i},
        {"type": "content_block_start", "index": i + 1, "content_block": {
            "type": f"{name}_tool_result", "tool_use_id": f"srv_{i}", "content": result}},
        {"type": "content_block_stop", "index": i + 1},
    ]


def end(stop="end_turn", **used):
    return [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
             "usage": {"input_tokens": 1000, "output_tokens": 200, **used}},
            {"type": "message_stop"}]


@pytest.fixture
def model(monkeypatch):
    """model(events…) scripts the next answer and returns the Script."""
    def script(*parts):
        events = [e for part in parts for e in (part if isinstance(part, list) else [part])]
        play = Script(events)

        def handle(request):
            play.request = json.loads(request.content)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=play)
        monkeypatch.setattr(server, "client", Anthropic(
            api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handle))))
        return play
    return script


def _body(**over):
    return {"images": [], "question": "How do I add 1/2 and 1/4?", "lang": "en", "surface": "chat",
            "stream": True, **over}


def _ask(email="live@example.com", **over):
    """The events a student's app receives, in order."""
    rate_limit._hits.clear()
    res = client.post("/ask", json=_body(**over), headers=student_headers(email))
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("text/event-stream")
    return _read(res.text)


def _read(raw):
    return [json.loads(line[6:]) for line in raw.split("\n\n") if line.startswith("data: ")]


def _shown(events):
    """What stood on the student's screen just before the final version."""
    seen = ""
    for e in events:
        seen = "" if e["type"] == "reset" else seen + e.get("text", "") if e["type"] == "text" else seen
    return seen


def _spent():
    with SessionLocal() as db:
        return usage.today(db)["tokens"]


def _history(email):
    with SessionLocal() as db:
        uid = db.query(User.id).filter(User.email == email).scalar()
        return [r.answer for r in db.query(ScanHistory).filter(ScanHistory.user_id == uid)]


# ------------------------------------------------------------ the gate

QUIZ = '```climby-quiz\n{"cards": [{"q": "1/2?", "a": "0.5"}]}\n```'


@pytest.mark.parametrize("answer", [
    LONG,
    LONG + "\n\n" + QUIZ,
    LONG + "\n\n" + QUIZ + "\n\nNow try one.",
    LONG + "\n\n```climby-timer\n{\"minutes\": 25}",                      # cut off mid-block
    LONG + "\n\n``` Climby-task  \r\n[]\n```\n\nDone.",
    "```climby-help\n```\n\n" + LONG,
    LONG + "\n\n```python\nprint(1)\n```\n\nand `code`, too.",
    LONG + "\n\n```c\nint main() {}\n```",
])
def test_no_part_of_a_block_is_ever_shown(answer):
    """However the text is cut into pieces, the student sees the same words the
    finished answer has, in order, and never the start of a block."""
    final, _ = strip_marked_blocks(answer)
    for size in (1, 2, 3, 7, 50, len(answer)):
        gate, seen = Gate(), ""
        for i in range(0, len(answer), size):
            seen += gate.feed(answer[i:i + size])
            assert final.startswith(seen), (size, seen[-60:])
        assert "climby-" not in seen.lower()
        assert len(final) - len(seen) < 8, "only the last few characters may wait for the final version"


def test_a_short_beginning_waits():
    gate = Gate()
    assert gate.feed("Let me check the best method for this.") == ""
    assert gate.restart() is False, "nothing was shown, so there is nothing to take back"
    assert gate.feed(LONG) == LONG.rstrip()


# ------------------------------------------------------------ one answer, start to finish

def test_the_words_come_as_they_are_written(model):
    play = model(start(), text(0, LONG, "Then add ", "the tops.\n\n```climby-", 'timer\n{"minutes": 25}\n```'), end())
    events = _ask()
    assert [e["type"] for e in events] == ["status", "text", "text", "text", "done"]
    assert _shown(events) == events[-1]["answer"] == LONG + "Then add the tops."
    assert events[-1]["timer"] == {"minutes": 25, "label": ""}
    assert play.request["stream"] is True


def test_what_it_says_before_consulting_is_not_for_the_student(model):
    model(start(), text(0, "Let me consult on the best method."), tool(1, "advisor"), text(3, LONG), end())
    events = _ask()
    assert [e.get("stage", e["type"]) for e in events] == ["think", "check", "think", "text", "done"]
    assert "consult" not in json.dumps(events)
    assert events[-1]["answer"] == LONG.strip()


def test_a_long_beginning_that_was_not_the_answer_is_taken_back(model):
    model(start(), text(0, LONG), tool(1, "web_search"), text(3, "The answer. " + LONG), end())
    events = _ask()
    kinds = [e.get("stage", e["type"]) for e in events]
    assert kinds == ["think", "text", "reset", "search", "think", "text", "done"]
    assert _shown(events) == events[-1]["answer"]


def test_the_last_event_is_the_answer_old_copies_get(model, monkeypatch):
    """One screen must not know less than the other."""
    model(start(), text(0, LONG), end())
    done = _ask(email="same@example.com")[-1]

    class Block:
        type, text, citations = "text", LONG, None

    class Whole:
        content, stop_reason, usage, model = [Block()], "end_turn", None, None
    monkeypatch.setattr(server.client.beta.messages, "create", lambda **kw: Whole())
    res = client.post("/ask", json=_body(stream=False), headers=student_headers("same@example.com"))
    assert res.headers["content-type"] == "application/json"
    assert {k: v for k, v in done.items() if k != "type"} == res.json()


def test_an_old_copy_never_gets_a_stream(monkeypatch):
    assert server.Ask(question="q").stream is False


def test_help_is_called_for_at_once(model):
    """The card must not wait until the whole reply is written."""
    model(start(), text(0, "```climby-help\n```\n", LONG, LONG), end())
    events = _ask(email="trouble@example.com")
    assert [e["type"] for e in events][:2] == ["status", "help"]
    assert events[-1]["help"] is True
    assert _history("trouble@example.com") == []


def test_help_called_for_before_a_consultation_is_not_forgotten(model):
    """The finished answer is what comes after the last tool. The mark before
    it used to be dropped: the card came, went, and the exchange was kept."""
    model(start(), text(0, "```climby-help\n```\n"), tool(1, "advisor"), text(3, LONG), end())
    events = _ask(email="before@example.com")
    assert [e["type"] for e in events].count("help") == 1
    assert events[-1]["help"] is True and events[-1]["answer"] == LONG.strip()
    assert _history("before@example.com") == []


# ------------------------------------------------------------ sources

def test_the_pages_an_answer_cites_are_named(model):
    model(start(), tool(0, "web_search"),
          text(2, LONG, cite=("Дроби — Уикипедия", "https://bg.wikipedia.org/wiki/Дроб_(математика)")),
          text(3, "More.", cite=("Дроби — Уикипедия", "https://bg.wikipedia.org/wiki/Дроб_(математика)")),
          text(4, " And more.", cite=("", "http://example.org/a")),
          text(5, " Bad.", cite=("x", "javascript:alert(1)")), end())
    done = _ask(email="sources@example.com")[-1]
    assert done["sources"] == [
        {"title": "Дроби — Уикипедия", "url": "https://bg.wikipedia.org/wiki/Дроб_(математика)"},
        {"title": "example.org", "url": "http://example.org/a"}]
    assert "Sources" not in done["answer"], "the app draws them itself"
    kept = _history("sources@example.com")[0]
    assert kept.endswith("Sources: [Дроби — Уикипедия](https://bg.wikipedia.org/wiki/Дроб_%28математика%29), "
                         "[example.org](http://example.org/a)")


def test_a_title_cannot_break_out_of_its_link():
    line = relay.with_sources("A.", [{"title": "a](javascript:x) <img> `b`", "url": "https://e.org/ (1)"}], "bg")
    assert line == "A.\n\nИзточници: [a (javascript:x)  img   b](https://e.org/%20%281%29)"


# ------------------------------------------------------------ when it does not work

def test_a_break_halfway_says_so_and_is_still_paid_for(model):
    model(start(), text(0, LONG), httpx.ReadError("gone"))
    before = _spent()
    events = _ask(email="broken@example.com")
    assert _shown(events) == LONG.strip(), "what was already read stays on the screen"
    assert events[-1] == {"type": "error", "detail": server.TUTOR_ERROR_MESSAGE["en"]}
    assert _spent() > before
    assert _history("broken@example.com") == []


def test_a_refusal_halfway_names_the_helpline(model):
    model(start(), text(0, LONG), end(stop="refusal"))
    events = _ask(email="refused@example.com", lang="bg")
    assert _shown(events) == "", "what it wrote before declining is taken back"
    assert events[-1] == {"type": "error", "detail": server.REFUSED_MESSAGE["bg"]}


def test_a_limit_is_an_ordinary_refusal_not_a_stream(model, monkeypatch):
    model(start(), text(0, LONG), end())
    monkeypatch.setenv("AI_OFF", "1")
    res = client.post("/ask", json=_body(), headers=student_headers("off@example.com"))
    assert res.status_code == 429 and res.json()["detail"] == usage.OFF_MESSAGE["en"]


# ------------------------------------------------------------ stopping

def _leave_after(kind, email, **over):
    """Asks, and closes the connection as soon as an event of `kind`, or a
    status with that stage, has arrived."""
    rate_limit._hits.clear()
    payload = json.dumps(_body(**over)).encode()
    headers = {**student_headers(email), "content-type": "application/json", "content-length": str(len(payload))}
    got = []

    async def run():
        gone = anyio.Event()
        asked = False

        async def receive():
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                got.extend(_read(message.get("body", b"").decode()))
                if any(kind in (e["type"], e.get("stage")) for e in got):
                    gone.set()
                    await anyio.sleep(0.05)

        await server.app({
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
            "method": "POST", "path": "/ask", "raw_path": b"/ask", "query_string": b"", "scheme": "http",
            "root_path": "", "client": ("127.0.0.1", 1), "server": ("test", 80),
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }, receive, send)
    anyio.run(run)
    return got


def _slowly(events):
    for e in events:
        time.sleep(0.01)
        yield e


def test_stop_hangs_up_on_the_model_and_keeps_what_was_read(model):
    many = [LONG] + [f"Step {i}. " for i in range(400)]
    play = model(start(), text(0, *many), end())
    play.events = _slowly(play.events)
    before = _spent()
    got = _leave_after("text", "stop@example.com")
    assert play.closed_early and play.sent < 200, f"the model went on writing: {play.sent} events"
    assert not any(e["type"] == "done" for e in got)
    assert _spent() - before >= 1000 * usage.weight("sonnet"), "a stopped answer is still paid for"
    kept = _history("stop@example.com")
    assert len(kept) == 1 and kept[0].startswith(LONG.strip()[:60])


def test_a_private_conversation_is_not_kept_when_stopped_either(model):
    play = model(start(), text(0, LONG, *[f"Step {i}. " for i in range(400)]), end())
    play.events = _slowly(play.events)
    _leave_after("text", "private@example.com", private=True)
    assert play.closed_early
    assert _history("private@example.com") == []


def test_stopping_before_the_first_word_keeps_nothing(model):
    play = model(start(), tool(0, "advisor"), text(2, *[f"Step {i}. " for i in range(400)]), end())
    play.events = _slowly(play.events)
    before = _spent()
    _leave_after("check", "early@example.com")
    assert play.closed_early and play.sent < 100
    assert _history("early@example.com") == []
    advice = relay.ADVISOR_MAX_TOKENS * usage.weight(relay.ADVISOR_MODEL)
    assert _spent() - before > advice, "the consultation had started, so it is billed"


def test_leaving_at_once_asks_the_model_nothing(model):
    play = model(start(), text(0, LONG), end())
    before = _spent()
    _leave_after("think", "never@example.com")
    assert play.sent == 0 and _spent() == before


def test_a_stopped_consultation_is_counted():
    """Stop, ask, stop, ask: without this the dearest part of an answer would
    be free on paper and the day's limit would never see it."""
    class M:
        model = "claude-sonnet-5-5"

        class usage:
            input_tokens, output_tokens = 1000, 1

        class _tool:
            type, name = "server_tool_use", "advisor"
        content = [_tool()]
    plain = usage._estimate(type("P", (M,), {"content": []}))
    assert usage._estimate(M) - plain == (1000 + relay.ADVISOR_MAX_TOKENS) * usage.weight(relay.ADVISOR_MODEL)
