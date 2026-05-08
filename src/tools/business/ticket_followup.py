"""Business tool: ticket follow-up (sollecito) for AVA voice agent.

Looks up a SuiteCRM AOP_Case by case_number, fetches the latest non-internal
updates, and produces a spoken summary plus a `should_escalate` flag the
prompt can use to decide whether to transfer to a human operator.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from src.tools.base import Tool, ToolDefinition, ToolCategory, ToolParameter

logger = logging.getLogger(__name__)

CLOSED_STATUSES = {"Closed", "Rejected"}
_DIGIT_RE = re.compile(r"\d+")


def _normalize(case_number: str) -> Optional[str]:
    """Extract digits only from a case number string.

    Returns None when the result is empty or implausibly long (>9 digits).
    """
    if not case_number:
        return None
    digits = "".join(_DIGIT_RE.findall(case_number))
    if not digits or len(digits) > 9:
        return None
    return digits


def _format_message(
    case: Dict[str, Any], updates: list
) -> str:
    """Build an Italian spoken summary from case + latest updates."""
    status = (case.get("status") or "sconosciuto").lower()
    case_number = case.get("case_number") or "?"

    if not updates:
        return (
            f"Ho trovato il ticket {case_number}, attualmente in stato "
            f"{status}. Non ci sono ancora aggiornamenti pubblici. "
            "Vuoi che ti metta in contatto con un operatore?"
        )

    last = updates[0]
    last_text = last.get("description") or last.get("name") or ""
    last_text = last_text.strip()
    if len(last_text) > 320:
        last_text = last_text[:317] + "..."

    if status in {s.lower() for s in CLOSED_STATUSES}:
        return (
            f"Il ticket {case_number} risulta chiuso. "
            f"L'ultimo aggiornamento dice: {last_text}. "
            "Il problema persiste? Posso passarti a un operatore per riaprirlo."
        )

    return (
        f"Il ticket {case_number} è in stato {status}. "
        f"L'ultimo aggiornamento è del {last.get('date_entered', 'recentemente')}: "
        f"{last_text}"
    )


class RequestTicketFollowupTool(Tool):
    """AVA business tool: follow-up on an existing support ticket.

    Accepts `mcp_manager` at construction time so it can call the
    ``suitecrm_radius`` MCP server without needing a live
    ``ToolExecutionContext``.
    """

    def __init__(self, mcp_manager: Any):
        super().__init__()
        self._mcp = mcp_manager

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="request_ticket_followup",
            description=(
                "Recupera lo stato e l'ultimo aggiornamento di un ticket di assistenza "
                "esistente, dato il suo numero. Usalo SOLO quando il cliente chiama per "
                "sollecitare un ticket già aperto e fornisce il numero. Restituisce un "
                "messaggio già pronto da leggere e un flag `should_escalate` che indica "
                "se è il caso di trasferire a un operatore umano (ticket non trovato, "
                "ticket chiuso, o errori). Se il cliente NON ha il numero ticket, NON "
                "chiamare questo tool: chiedi prima il numero."
            ),
            category=ToolCategory.BUSINESS,
            parameters=[
                ToolParameter(
                    name="case_number",
                    type="string",
                    description=(
                        "Numero del ticket fornito dal cliente. Solo cifre, "
                        "anche con spazi/trattini ('1-2-3-4-5')."
                    ),
                    required=True,
                )
            ],
        )

    async def execute(
        self,
        parameters: Dict[str, Any],
        context: Any = None,
    ) -> Dict[str, Any]:
        """Look up the ticket and return a spoken summary.

        Args:
            parameters: Dict with ``case_number`` key.
            context: ``ToolExecutionContext`` (not used by this tool; accepted
                     for API compatibility with the ``Tool`` ABC).

        Returns:
            Dict with ``message`` (str to speak) and ``data`` sub-dict
            containing ``found``, ``status``, ``should_escalate``, etc.
        """
        raw = parameters.get("case_number", "")
        normalized = _normalize(raw)

        if normalized is None:
            return {
                "message": (
                    "Non sono riuscito a interpretare il numero del ticket. "
                    "Ti passo a un operatore."
                ),
                "data": {
                    "found": False,
                    "should_escalate": True,
                    "reason": "invalid_input",
                },
            }

        try:
            case = await self._mcp.call_tool(
                server_id="suitecrm_radius",
                tool_name="get_case_by_number",
                arguments={"case_number": normalized},
                timeout_ms=None,
            )
        except Exception as exc:
            logger.exception("get_case_by_number failed: %s", exc)
            return {
                "message": (
                    "C'è un problema temporaneo nel sistema ticket. "
                    "Ti passo a un operatore."
                ),
                "data": {
                    "found": False,
                    "should_escalate": True,
                    "reason": "mcp_error",
                },
            }

        if not case:
            return {
                "message": (
                    f"Non trovo nessun ticket con il numero {normalized}. "
                    "Vuoi verificare il numero o ti passo a un operatore?"
                ),
                "data": {
                    "found": False,
                    "should_escalate": True,
                    "reason": "not_found",
                },
            }

        try:
            updates = await self._mcp.call_tool(
                server_id="suitecrm_radius",
                tool_name="get_case_updates",
                arguments={"case_id": case["id"], "limit": 3},
                timeout_ms=None,
            ) or []
        except Exception as exc:
            logger.exception("get_case_updates failed: %s", exc)
            updates = []

        status = case.get("status") or ""
        is_closed = status in CLOSED_STATUSES
        message = _format_message(case, updates)

        return {
            "message": message,
            "data": {
                "found": True,
                "case_id": case["id"],
                "case_number": case.get("case_number"),
                "status": status,
                "should_escalate": is_closed or not updates,
                "last_update_id": updates[0]["id"] if updates else None,
                "last_update_date": updates[0]["date_entered"] if updates else None,
            },
        }
