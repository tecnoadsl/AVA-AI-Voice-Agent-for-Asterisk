import pytest
from unittest.mock import AsyncMock, MagicMock
from src.tools.telephony.collect_dtmf_digits import (
    CollectDtmfDigitsTool,
    DtmfCollector,
)


@pytest.fixture
def collector():
    c = MagicMock(spec=DtmfCollector)
    c.collect_digits = AsyncMock()
    return c


async def test_collect_digits_success(collector):
    collector.collect_digits.return_value = "12345"
    tool = CollectDtmfDigitsTool(dtmf_collector=collector)
    result = await tool.execute(
        {"prompt_text": "Digiti il numero", "max_digits": 9, "timeout_seconds": 15},
        context=None,
    )
    assert result["data"]["digits"] == "12345"
    assert result["data"]["ok"] is True
    collector.collect_digits.assert_awaited_once_with(
        prompt="Digiti il numero",
        max_digits=9,
        terminator="#",
        timeout_s=15,
    )


async def test_collect_digits_timeout_returns_empty(collector):
    collector.collect_digits.return_value = ""
    tool = CollectDtmfDigitsTool(dtmf_collector=collector)
    result = await tool.execute(
        {"prompt_text": "Digiti"}, context=None,
    )
    assert result["data"]["digits"] == ""
    assert result["data"]["ok"] is False


async def test_collect_digits_defaults(collector):
    collector.collect_digits.return_value = "777"
    tool = CollectDtmfDigitsTool(dtmf_collector=collector)
    await tool.execute({"prompt_text": "x"}, context=None)
    args = collector.collect_digits.await_args
    assert args.kwargs["max_digits"] == 9
    assert args.kwargs["timeout_s"] == 15
    assert args.kwargs["terminator"] == "#"


async def test_definition_exposes_correct_schema():
    tool = CollectDtmfDigitsTool(dtmf_collector=MagicMock(spec=DtmfCollector))
    d = tool.definition
    assert d.name == "collect_dtmf_digits"
    param_names = {p.name for p in d.parameters}
    assert "prompt_text" in param_names
    assert "max_digits" in param_names
    assert "timeout_seconds" in param_names
    required = [p.name for p in d.parameters if p.required]
    assert "prompt_text" in required


async def test_unimplemented_collector_raises_clearly():
    from src.tools.telephony.collect_dtmf_digits import UnimplementedDtmfCollector
    tool = CollectDtmfDigitsTool(dtmf_collector=UnimplementedDtmfCollector())
    with pytest.raises(NotImplementedError) as exc:
        await tool.execute({"prompt_text": "x"}, context=None)
    assert "DTMF" in str(exc.value)
