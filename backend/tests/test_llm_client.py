from types import SimpleNamespace as NS

import litellm

from app.llm import client
from app.llm.client import StreamResult, accumulate_tool_calls, stream_chat


def _tc(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


def test_accumulate_fragmented_tool_calls():
    acc: dict = {}
    accumulate_tool_calls(acc, [_tc(0, "call_a", "calc_umowa_o_dzielo", '{"gro')])
    accumulate_tool_calls(acc, [_tc(0, args='ss": 5000}'), _tc(1, "call_b", "vat_exemption_check", "{}")])
    assert acc == {
        0: {"id": "call_a", "name": "calc_umowa_o_dzielo", "arguments": '{"gross": 5000}'},
        1: {"id": "call_b", "name": "vat_exemption_check", "arguments": "{}"},
    }


async def test_stream_chat_collects_text_and_tool_calls(monkeypatch):
    def chunk(content=None, tool_calls=None, usage=None):
        return NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls))], usage=usage)

    async def fake_acompletion(**kwargs):
        assert kwargs["tools"] == ["T"]

        async def gen():
            yield chunk("Liczę")
            yield chunk(tool_calls=[_tc(0, None, "calc_umowa_o_dzielo", '{"gross":')])
            yield chunk(tool_calls=[_tc(0, args=" 5000}")])
            yield NS(choices=[], usage=NS(prompt_tokens=10, completion_tokens=3))

        return gen()

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    res = StreamResult()
    deltas = [
        d async for d in stream_chat([{"role": "user", "content": "x"}], name="t", result=res, tools=["T"])
    ]
    assert deltas == ["Liczę"]
    assert res.tool_calls == [{"id": "call_0", "name": "calc_umowa_o_dzielo", "arguments": '{"gross": 5000}'}]
    assert res.usage == {"input": 10, "output": 3}
    msg = res.assistant_message()
    assert msg["tool_calls"][0]["function"]["name"] == "calc_umowa_o_dzielo"
    assert client  # module import kept for monkeypatch target clarity


async def test_retry_on_rate_limit(monkeypatch):
    calls = {"n": 0}

    async def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise litellm.RateLimitError("quota", llm_provider="gemini", model="m")
        return "ok"

    async def no_sleep(_):
        pass

    monkeypatch.setattr(litellm, "acompletion", flaky)
    monkeypatch.setattr(client.asyncio, "sleep", no_sleep)
    assert await client.acompletion_with_retry(model="m", messages=[]) == "ok"
    assert calls["n"] == 3


async def test_daily_quota_fails_fast_and_first_chunk_errors_are_retried(monkeypatch):
    import pytest

    async def no_sleep(_):
        pass

    monkeypatch.setattr(client.asyncio, "sleep", no_sleep)

    async def daily(**kwargs):
        raise litellm.RateLimitError("Generate content requests per day limit exceeded", "gemini", "m")

    monkeypatch.setattr(litellm, "acompletion", daily)
    with pytest.raises(client.LLMQuotaExhausted):
        await client.acompletion_with_retry(model="m", messages=[])

    attempts = {"n": 0}

    class Stream:
        def __init__(self, fail):
            self.fail, self.sent = fail, False

        def __aiter__(self):
            return self

        async def __anext__(self):
            if self.fail:
                raise litellm.RateLimitError("per minute", "gemini", "m")
            if self.sent:
                raise StopAsyncIteration
            self.sent = True
            return NS(choices=[NS(delta=NS(content="ok", tool_calls=None))], usage=None)

    async def flaky_stream(**kwargs):
        attempts["n"] += 1
        return Stream(fail=attempts["n"] == 1)  # first stream fails when its first chunk is read

    monkeypatch.setattr(litellm, "acompletion", flaky_stream)
    res = StreamResult()
    assert [d async for d in stream_chat([], name="t", result=res)] == ["ok"]
    assert attempts["n"] == 2
