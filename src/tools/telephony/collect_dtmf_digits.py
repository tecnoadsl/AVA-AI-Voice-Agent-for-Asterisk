"""Tool: collect_dtmf_digits

Plays a TTS prompt and collects DTMF digits from the caller's keypad.
Used as a fallback when STT is unreliable for numeric input
(e.g., asking the customer to enter a ticket number on the phone keypad).

ENGINE INTEGRATION REQUIRED:
The actual DTMF event collection must be implemented in the engine layer
(ARI-based). This tool delegates to a `DtmfCollector` interface that the
engine wires at startup. A `UnimplementedDtmfCollector` is provided as a
default that raises NotImplementedError with a clear message — so deploys
that haven't wired the engine integration get an explicit error rather
than silent failure.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

from src.tools.base import (
    Tool,
    ToolCategory,
    ToolDefinition,
    ToolParameter,
)

logger = logging.getLogger(__name__)


class DtmfCollector(Protocol):
    """Engine-side hook that listens for ARI ChannelDtmfReceived events.

    Implementations should: play the prompt audio, then await DTMF digits
    on the active channel until the terminator is pressed, max_digits is
    reached, or the timeout elapses. Return the collected digits as a
    string (without the terminator); empty string on timeout.
    """

    async def collect_digits(
        self,
        *,
        prompt: str,
        max_digits: int,
        terminator: str,
        timeout_s: int,
    ) -> str: ...


class UnimplementedDtmfCollector:
    """Default collector that fails loudly until the engine wires a real one."""

    async def collect_digits(self, **_: Any) -> str:
        raise NotImplementedError(
            "DTMF collection is not wired to the engine. "
            "Inject a real DtmfCollector implementation when constructing "
            "CollectDtmfDigitsTool (see src/tools/telephony/collect_dtmf_digits.py)."
        )


class CollectDtmfDigitsTool(Tool):
    """Reproduce un prompt vocale e raccogli cifre DTMF dalla tastiera del
    chiamante fino al cancelletto (#) o timeout."""

    def __init__(self, dtmf_collector: DtmfCollector):
        super().__init__()
        self._collector = dtmf_collector

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="collect_dtmf_digits",
            description=(
                "Riproduce un prompt vocale e raccoglie cifre DTMF dalla "
                "tastiera del chiamante fino al tasto cancelletto (#) o "
                "timeout. Restituisce la stringa di cifre raccolte. Usalo "
                "come fallback quando la trascrizione vocale di numeri non "
                "è affidabile (es. numeri di ticket dettati a voce)."
            ),
            category=ToolCategory.TELEPHONY,
            parameters=[
                ToolParameter(
                    name="prompt_text",
                    type="string",
                    description=(
                        "Testo del prompt da riprodurre prima di iniziare "
                        "la raccolta. Es: 'Per favore digiti il numero "
                        "del ticket seguito da cancelletto.'"
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="max_digits",
                    type="integer",
                    description="Numero massimo di cifre da raccogliere (default 9).",
                    required=False,
                ),
                ToolParameter(
                    name="timeout_seconds",
                    type="integer",
                    description="Timeout in secondi (default 15).",
                    required=False,
                ),
            ],
        )

    async def execute(
        self,
        parameters: dict[str, Any],
        context: Any = None,
    ) -> dict[str, Any]:
        prompt_text = parameters.get("prompt_text", "")
        max_digits = int(parameters.get("max_digits") or 9)
        timeout_s = int(parameters.get("timeout_seconds") or 15)

        digits = await self._collector.collect_digits(
            prompt=prompt_text,
            max_digits=max_digits,
            terminator="#",
            timeout_s=timeout_s,
        )

        digits = digits or ""
        return {
            "message": "",
            "data": {"digits": digits, "ok": bool(digits)},
        }
