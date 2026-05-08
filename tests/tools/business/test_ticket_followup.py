"""
Unit tests for RequestTicketFollowupTool.

Tests ticket follow-up (sollecito) functionality:
- Happy path: open ticket with updates
- Ticket not found
- Closed ticket escalation
- Invalid case number input
"""

import pytest
from unittest.mock import AsyncMock, MagicMock

from src.tools.business.ticket_followup import RequestTicketFollowupTool
from src.tools.base import ToolCategory


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mcp_manager():
    m = MagicMock()
    m.call_tool = AsyncMock()
    return m


@pytest.fixture
def null_context():
    """This tool does not use ARI / session; a None context is sufficient."""
    return None


# ---------------------------------------------------------------------------
# Definition tests
# ---------------------------------------------------------------------------

class TestRequestTicketFollowupDefinition:
    def test_name(self, mcp_manager):
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        assert tool.definition.name == "request_ticket_followup"

    def test_category(self, mcp_manager):
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        assert tool.definition.category == ToolCategory.BUSINESS

    def test_has_case_number_parameter(self, mcp_manager):
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        param_names = [p.name for p in tool.definition.parameters]
        assert "case_number" in param_names

    def test_case_number_is_required(self, mcp_manager):
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        param = next(p for p in tool.definition.parameters if p.name == "case_number")
        assert param.required is True


# ---------------------------------------------------------------------------
# Execute tests
# ---------------------------------------------------------------------------

class TestRequestTicketFollowupExecute:
    async def test_followup_open_ticket_with_updates(self, mcp_manager, null_context):
        mcp_manager.call_tool.side_effect = [
            # First call: get_case_by_number
            {"id": "case-1", "case_number": "12345", "name": "Linea giù",
             "status": "Assigned", "priority": "P2", "account_name": "Mario Rossi",
             "date_entered": "2026-05-01", "date_modified": "2026-05-07",
             "assigned_user_name": "Tecnico A"},
            # Second call: get_case_updates
            [{"id": "u1", "name": "Sopralluogo programmato",
              "description": "Tecnico passerà domani mattina.",
              "date_entered": "2026-05-07 14:00:00", "internal": False,
              "created_by_name": "Tecnico A"}],
        ]
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "12345"}, null_context)

        assert result["data"]["found"] is True
        assert result["data"]["status"] == "Assigned"
        assert result["data"]["should_escalate"] is False
        assert "12345" in result["message"]
        assert "Tecnico passerà domani" in result["message"]

    async def test_followup_ticket_not_found(self, mcp_manager, null_context):
        mcp_manager.call_tool.side_effect = [None]
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "99999"}, null_context)

        assert result["data"]["found"] is False
        assert result["data"]["should_escalate"] is True
        assert "non" in result["message"].lower()

    async def test_followup_closed_ticket_flags_escalation(self, mcp_manager, null_context):
        mcp_manager.call_tool.side_effect = [
            {"id": "case-2", "case_number": "12300", "name": "Linea ok",
             "status": "Closed", "priority": "P3", "account_name": "X",
             "date_entered": "2026-04-01", "date_modified": "2026-04-15",
             "assigned_user_name": "Tecnico B"},
            [{"id": "u1", "name": "Risolto",
              "description": "Apparato sostituito, linea up.",
              "date_entered": "2026-04-15 11:00:00", "internal": False,
              "created_by_name": "Tecnico B"}],
        ]
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "12300"}, null_context)

        assert result["data"]["status"] == "Closed"
        assert result["data"]["should_escalate"] is True
        assert "chiuso" in result["message"].lower()

    async def test_followup_invalid_case_number(self, mcp_manager, null_context):
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "abc"}, null_context)

        assert result["data"]["found"] is False
        assert result["data"]["should_escalate"] is True
        mcp_manager.call_tool.assert_not_called()

    async def test_followup_case_number_with_dashes(self, mcp_manager, null_context):
        """Digits extracted from '1-2-3-4-5' → '12345'."""
        mcp_manager.call_tool.side_effect = [
            {"id": "case-1", "case_number": "12345", "name": "Test",
             "status": "Assigned", "priority": "P2", "account_name": "A",
             "date_entered": "2026-05-01", "date_modified": "2026-05-07",
             "assigned_user_name": "Tecnico A"},
            [],  # no updates
        ]
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "1-2-3-4-5"}, null_context)

        # Should have called MCP with normalized digits
        first_call_args = mcp_manager.call_tool.call_args_list[0]
        assert first_call_args.kwargs["arguments"]["case_number"] == "12345"
        assert result["data"]["found"] is True

    async def test_mcp_error_on_get_case_returns_escalate(self, mcp_manager, null_context):
        """MCP error on get_case_by_number → escalate, no exception propagated."""
        mcp_manager.call_tool.side_effect = RuntimeError("MCP connection failed")
        tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
        result = await tool.execute({"case_number": "12345"}, null_context)

        assert result["data"]["found"] is False
        assert result["data"]["should_escalate"] is True
        assert result["data"]["reason"] == "mcp_error"
