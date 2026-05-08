# AVA Ticket Follow-up (Sollecito) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Permettere al cliente che chiama AVA su VM150 di sollecitare un ticket esistente: AVA chiede il numero ticket (con fallback DTMF), legge gli ultimi update da SuiteCRM, riassume vocalmente lo stato, e in caso di ticket chiuso/inesistente o problema persistente trasferisce a un operatore umano.

**Architecture:**
1. Estendere il container `mcp-suitecrm-radius` (FastMCP, già LIVE su 192.168.1.250:8765 in HTTP/SSE per OpenClaw) con due nuovi tool read-only su `AOP_Cases` + `AOP_Case_Updates`, e aggiungere un entrypoint stdio per l'uso da AVA.
2. Aggiungere a AVA-FusionPBX un MCP server entry per `suitecrm_radius` (transport stdio, lanciato dentro ai_engine), e una nuova business tool `request_ticket_followup` che orchestra: lookup → riassunto → escalation.
3. Aggiornare il context dell'agente VM150 (`variant_b_claude` in `ai-agent.yaml`) con prompt + tool list che include i nuovi tool e il flow di sollecito (intent detection → numero → STT/DTMF → output).
4. Wire n8n VM150 per registrare l'evento "sollecito" come nuovo `AOP_Case_Updates` sul case originale (descrizione: timestamp + caller + esito chiamata).

**Tech Stack:**
- Python 3.12 + FastMCP (`mcp` SDK) per il server (stdio + SSE)
- Pydantic v2 per gli schemi
- httpx per SuiteCRM REST v4.1
- pytest per TDD
- AVA `src/tools/business/` (BaseTool subclass) per orchestration
- AVA MCP stdio manager (`src/mcp/manager.py`)
- n8n Code node + workflow JSON

**Repos coinvolti:**
- `/Users/daniele/Desktop/mcp-suitecrm-radius/` (estensione tool)
- `/Users/daniele/Desktop/AVA-FusionPBX/` (config + business tool + prompt)
- VM150 (deploy config n8n + AVA env)

---

## File Structure

### mcp-suitecrm-radius
- **Modify** `src/mcp_suitecrm_radius/server.py` — aggiunge `get_case_by_number`, `get_case_updates` su `ToolHandlers`, costanti `CASE_*_FIELDS`.
- **Modify** `src/mcp_suitecrm_radius/schemas.py` — aggiunge `CaseSummary`, `CaseUpdate` Pydantic models.
- **Modify** `src/mcp_suitecrm_radius/__main__.py` — registra i 2 nuovi tool MCP, aggiunge flag `--stdio` per transport stdio (oltre all'SSE attuale).
- **Modify** `src/mcp_suitecrm_radius/filters.py` — helper `build_case_number_filter` (gestisce `case_number` numerico o stringa con prefisso).
- **Create** `tests/test_cases.py` — test unitari handler + filtri.
- **Modify** `tests/test_e2e_devcrm.py` — test E2E contro `devcrm.tecnoadsl.it` (skip se env non settato).
- **Modify** `Dockerfile` — entrypoint condizionale (default SSE, env `MCP_TRANSPORT=stdio` per stdio).
- **Modify** `docker-compose.yml` — invariato (resta SSE su 192.168.1.250); aggiungere variant stdio da spawnare via AVA.

### AVA-FusionPBX
- **Create** `src/tools/business/ticket_followup.py` — `RequestTicketFollowupTool(BaseTool)` orchestrator.
- **Modify** `config/ai-agent.yaml` — aggiungere `mcp.servers.suitecrm_radius` (stdio), e aggiornare il context dell'agente variant B.
- **Modify** `src/tools/registry.py` *(solo se serve)* — registrazione nuovo business tool nello startup.
- **Create** `tests/test_ticket_followup.py` — unit test orchestrator con MCP mock.

### VM150 (n8n)
- **Modify** workflow `ava-b-call-handler` — Code node che dopo la call AVA ispeziona `metadata.followup` e crea un `AOP_Case_Updates` sul case originale.

---

## Constants & Schemas (used across tasks)

**SuiteCRM AOP_Cases module fields (read-only)** — i campi esposti dai tool:

```python
CASE_SUMMARY_FIELDS = [
    "id",
    "name",            # titolo del case
    "case_number",     # numero progressivo (intero come stringa)
    "status",          # New, Assigned, In Progress, Closed, Pending Input, Rejected
    "priority",        # P1..P3
    "account_id",
    "account_name",
    "date_entered",
    "date_modified",
    "assigned_user_name",
]

CASE_UPDATE_FIELDS = [
    "id",
    "name",            # subject dell'update
    "description",     # corpo (testo libero)
    "internal",        # bool: visibile solo allo staff
    "case_id",
    "date_entered",
    "created_by_name",
]

CASE_CLOSED_STATUSES = {"Closed", "Rejected"}  # serve per intent escalation
```

**Numero ticket (input cliente):**

- Formato canonico in SuiteCRM: `case_number` numerico progressivo (es. `12345`).
- Cliente può dire "ticket 12345" o "1-2-3-4-5"; STT può inserire spazi o trattini.
- Helper `normalize_case_number(s: str) -> str | None`: strip non-digit, ritorna None se < 1 o > 9 cifre.

---

## Task 1: Aggiungere schemi Pydantic per Case e CaseUpdate

**Files:**
- Modify: `src/mcp_suitecrm_radius/schemas.py` (append)
- Test: `tests/test_schemas.py` (append)

- [ ] **Step 1: Scrivere il test che fallisce**

Append a `tests/test_schemas.py`:

```python
def test_case_summary_minimal():
    from mcp_suitecrm_radius.schemas import CaseSummary
    cs = CaseSummary(id="abc-123", case_number="12345")
    d = cs.model_dump()
    assert d["id"] == "abc-123"
    assert d["case_number"] == "12345"
    assert d["status"] is None


def test_case_update_minimal():
    from mcp_suitecrm_radius.schemas import CaseUpdate
    cu = CaseUpdate(
        id="upd-1",
        name="Tecnico in viaggio",
        description="Apparato sostituito.",
        case_id="abc-123",
        date_entered="2026-05-07 10:00:00",
        created_by_name="Mario Rossi",
        internal=False,
    )
    assert cu.model_dump()["internal"] is False
```

- [ ] **Step 2: Far girare i test e verificare che falliscano**

Run: `cd /Users/daniele/Desktop/mcp-suitecrm-radius && pytest tests/test_schemas.py -v`
Expected: FAIL — `ImportError: cannot import name 'CaseSummary'`

- [ ] **Step 3: Implementare i due modelli**

Append a `src/mcp_suitecrm_radius/schemas.py`:

```python
class CaseSummary(BaseModel):
    id: str
    case_number: str | None = None
    name: str | None = None
    status: str | None = None
    priority: str | None = None
    account_id: str | None = None
    account_name: str | None = None
    date_entered: str | None = None
    date_modified: str | None = None
    assigned_user_name: str | None = None


class CaseUpdate(BaseModel):
    id: str
    name: str | None = None
    description: str | None = None
    internal: bool | None = None
    case_id: str | None = None
    date_entered: str | None = None
    created_by_name: str | None = None
```

(Nota: `BaseModel` è già importato in cima al file; verificare.)

- [ ] **Step 4: Far girare i test e verificare che passino**

Run: `pytest tests/test_schemas.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/mcp_suitecrm_radius/schemas.py tests/test_schemas.py
git commit -m "feat(mcp): add CaseSummary and CaseUpdate Pydantic schemas"
```

---

## Task 2: Helper `normalize_case_number` + filtro

**Files:**
- Modify: `src/mcp_suitecrm_radius/filters.py` (append)
- Test: `tests/test_filters.py` (append)

- [ ] **Step 1: Scrivere il test che fallisce**

Append a `tests/test_filters.py`:

```python
def test_normalize_case_number_clean():
    from mcp_suitecrm_radius.filters import normalize_case_number
    assert normalize_case_number("12345") == "12345"


def test_normalize_case_number_with_spaces_and_dashes():
    from mcp_suitecrm_radius.filters import normalize_case_number
    assert normalize_case_number("1-2-3-4-5") == "12345"
    assert normalize_case_number("ticket 12345") == "12345"
    assert normalize_case_number("CASE 00012") == "00012"


def test_normalize_case_number_invalid():
    from mcp_suitecrm_radius.filters import normalize_case_number
    assert normalize_case_number("") is None
    assert normalize_case_number("abc") is None
    assert normalize_case_number("12345678901") is None  # > 9 cifre


def test_build_case_number_filter():
    from mcp_suitecrm_radius.filters import build_case_number_filter
    assert build_case_number_filter("12345") == "aop_case.case_number = '12345'"
```

- [ ] **Step 2: Run e verifica fallimento**

Run: `pytest tests/test_filters.py -v`
Expected: FAIL — `ImportError: cannot import name 'normalize_case_number'`

- [ ] **Step 3: Implementazione**

Append a `src/mcp_suitecrm_radius/filters.py`:

```python
import re

_DIGIT_RE = re.compile(r"\d+")


def normalize_case_number(s: str) -> str | None:
    if not s:
        return None
    digits = "".join(_DIGIT_RE.findall(s))
    if not digits or len(digits) > 9:
        return None
    return digits


def build_case_number_filter(case_number: str) -> str:
    safe = sql_escape(case_number)
    return f"aop_case.case_number = '{safe}'"
```

(Nota: `sql_escape` è già nel modulo.)

- [ ] **Step 4: Run e verifica passaggio**

Run: `pytest tests/test_filters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/mcp_suitecrm_radius/filters.py tests/test_filters.py
git commit -m "feat(mcp): add normalize_case_number and build_case_number_filter"
```

---

## Task 3: Handler `get_case_by_number`

**Files:**
- Modify: `src/mcp_suitecrm_radius/server.py` (aggiunge sezione Cases)
- Create: `tests/test_cases.py`

- [ ] **Step 1: Test che fallisce**

Crea `tests/test_cases.py`:

```python
from unittest.mock import MagicMock
from mcp_suitecrm_radius.server import ToolHandlers


def _handlers_with_records(records):
    crm = MagicMock()
    crm.get_entry_list.return_value = records
    return ToolHandlers(crm), crm


def test_get_case_by_number_found():
    rec = {
        "id": "abc-123",
        "case_number": "12345",
        "name": "Linea giù",
        "status": "Assigned",
        "priority": "P2",
        "account_id": "acc-1",
        "account_name": "Mario Rossi",
        "date_entered": "2026-05-01 09:00:00",
        "date_modified": "2026-05-07 10:00:00",
        "assigned_user_name": "Tecnico A",
    }
    handlers, crm = _handlers_with_records([rec])
    result = handlers.get_case_by_number("12345")
    assert result is not None
    assert result["id"] == "abc-123"
    assert result["case_number"] == "12345"
    assert result["status"] == "Assigned"
    crm.get_entry_list.assert_called_once()
    args, kwargs = crm.get_entry_list.call_args
    assert kwargs["module"] == "AOP_Cases"
    assert "case_number = '12345'" in kwargs["query"]


def test_get_case_by_number_not_found():
    handlers, _ = _handlers_with_records([])
    assert handlers.get_case_by_number("99999") is None


def test_get_case_by_number_normalizes_input():
    handlers, crm = _handlers_with_records([])
    handlers.get_case_by_number("1-2-3-4-5")
    args, kwargs = crm.get_entry_list.call_args
    assert "case_number = '12345'" in kwargs["query"]


def test_get_case_by_number_invalid_input():
    handlers, crm = _handlers_with_records([])
    assert handlers.get_case_by_number("abc") is None
    crm.get_entry_list.assert_not_called()
```

- [ ] **Step 2: Run e verifica fallimento**

Run: `pytest tests/test_cases.py -v`
Expected: FAIL — `AttributeError: 'ToolHandlers' object has no attribute 'get_case_by_number'`

- [ ] **Step 3: Implementazione**

In `src/mcp_suitecrm_radius/server.py`:

a) In cima al file aggiornare l'import schemi:

```python
from .schemas import (
    PppoeSummary, PppoeDetail, AccountSummary, AccountDetail,
    CaseSummary, CaseUpdate,
)
```

b) Aggiornare l'import filtri:

```python
from .filters import (
    sql_escape, build_text_search, build_pppoe_filters,
    normalize_case_number, build_case_number_filter,
)
```

c) Aggiungere costanti dopo `ACCOUNT_TEXT_SEARCH_FIELDS`:

```python
CASE_SUMMARY_FIELDS = [
    "id",
    "name",
    "case_number",
    "status",
    "priority",
    "account_id",
    "account_name",
    "date_entered",
    "date_modified",
    "assigned_user_name",
]

CASE_UPDATE_FIELDS = [
    "id",
    "name",
    "description",
    "internal",
    "case_id",
    "date_entered",
    "created_by_name",
]

CASE_CLOSED_STATUSES = {"Closed", "Rejected"}
```

d) Aggiungere helper di mapping prima di `class ToolHandlers`:

```python
def _case_summary(rec: dict[str, Any]) -> dict[str, Any]:
    return CaseSummary(
        id=rec["id"],
        case_number=rec.get("case_number") or None,
        name=rec.get("name") or None,
        status=rec.get("status") or None,
        priority=rec.get("priority") or None,
        account_id=rec.get("account_id") or None,
        account_name=rec.get("account_name") or None,
        date_entered=rec.get("date_entered") or None,
        date_modified=rec.get("date_modified") or None,
        assigned_user_name=rec.get("assigned_user_name") or None,
    ).model_dump()


def _case_update(rec: dict[str, Any]) -> dict[str, Any]:
    internal_raw = rec.get("internal")
    return CaseUpdate(
        id=rec["id"],
        name=rec.get("name") or None,
        description=rec.get("description") or None,
        internal=_to_bool(internal_raw),
        case_id=rec.get("case_id") or None,
        date_entered=rec.get("date_entered") or None,
        created_by_name=rec.get("created_by_name") or None,
    ).model_dump()
```

e) Dentro `class ToolHandlers`, dopo la sezione `# --- Account read --- `, aggiungere una nuova sezione:

```python
    # --- Cases (read) -----------------------------------------------------

    def get_case_by_number(self, case_number: str) -> dict[str, Any] | None:
        normalized = normalize_case_number(case_number)
        if normalized is None:
            return None
        records = self._crm.get_entry_list(
            module="AOP_Cases",
            query=build_case_number_filter(normalized),
            fields=CASE_SUMMARY_FIELDS,
            limit=1,
        )
        if not records:
            return None
        return _case_summary(records[0])
```

- [ ] **Step 4: Run e verifica passaggio**

Run: `pytest tests/test_cases.py -v`
Expected: PASS (4 test)

- [ ] **Step 5: Commit**

```bash
git add src/mcp_suitecrm_radius/server.py tests/test_cases.py
git commit -m "feat(mcp): add get_case_by_number handler"
```

---

## Task 4: Handler `get_case_updates`

**Files:**
- Modify: `src/mcp_suitecrm_radius/server.py` (estende ToolHandlers)
- Modify: `tests/test_cases.py` (append)

- [ ] **Step 1: Test che fallisce**

Append a `tests/test_cases.py`:

```python
def test_get_case_updates_returns_recent_first():
    updates = [
        {
            "id": "u2",
            "name": "Aggiornamento 2",
            "description": "Risolto.",
            "case_id": "abc-123",
            "date_entered": "2026-05-07 14:00:00",
            "created_by_name": "Tecnico A",
            "internal": "0",
        },
        {
            "id": "u1",
            "name": "Aggiornamento 1",
            "description": "Tecnico in viaggio.",
            "case_id": "abc-123",
            "date_entered": "2026-05-07 10:00:00",
            "created_by_name": "Mario Rossi",
            "internal": "0",
        },
    ]
    handlers, crm = _handlers_with_records(updates)
    result = handlers.get_case_updates("abc-123", limit=5)
    assert len(result) == 2
    assert result[0]["id"] == "u2"
    assert result[0]["internal"] is False
    args, kwargs = crm.get_entry_list.call_args
    assert kwargs["module"] == "AOP_Case_Updates"
    assert "case_id = 'abc-123'" in kwargs["query"]
    assert "date_entered DESC" in kwargs["order_by"]
    assert kwargs["limit"] == 5


def test_get_case_updates_filters_internal_by_default():
    handlers, crm = _handlers_with_records([])
    handlers.get_case_updates("abc-123")
    args, kwargs = crm.get_entry_list.call_args
    assert "internal = '0'" in kwargs["query"]


def test_get_case_updates_includes_internal_if_requested():
    handlers, crm = _handlers_with_records([])
    handlers.get_case_updates("abc-123", include_internal=True)
    args, kwargs = crm.get_entry_list.call_args
    assert "internal" not in kwargs["query"]


def test_get_case_updates_limit_clamped():
    handlers, crm = _handlers_with_records([])
    handlers.get_case_updates("abc-123", limit=999)
    args, kwargs = crm.get_entry_list.call_args
    assert kwargs["limit"] == 50  # max
```

- [ ] **Step 2: Run e verifica fallimento**

Run: `pytest tests/test_cases.py -v -k test_get_case_updates`
Expected: FAIL — `AttributeError: ... 'get_case_updates'`

- [ ] **Step 3: Implementazione**

Aggiungere in `class ToolHandlers`, dopo `get_case_by_number`:

```python
    def get_case_updates(
        self,
        case_id: str,
        limit: int = 5,
        include_internal: bool = False,
    ) -> list[dict[str, Any]]:
        if not case_id:
            return []
        clauses = [f"aop_case_updates.case_id = '{sql_escape(case_id)}'"]
        if not include_internal:
            clauses.append("aop_case_updates.internal = '0'")
        query = " AND ".join(clauses)
        records = self._crm.get_entry_list(
            module="AOP_Case_Updates",
            query=query,
            fields=CASE_UPDATE_FIELDS,
            order_by="aop_case_updates.date_entered DESC",
            limit=min(max(limit, 1), 50),
        )
        return [_case_update(r) for r in records]
```

- [ ] **Step 4: Run e verifica passaggio**

Run: `pytest tests/test_cases.py -v`
Expected: PASS (8 test totali)

- [ ] **Step 5: Commit**

```bash
git add src/mcp_suitecrm_radius/server.py tests/test_cases.py
git commit -m "feat(mcp): add get_case_updates handler with internal filter"
```

---

## Task 5: Esporre i 2 nuovi tool via FastMCP

**Files:**
- Modify: `src/mcp_suitecrm_radius/__main__.py`
- Test: `tests/test_server_read.py` (append)

- [ ] **Step 1: Test integrazione che fallisce**

Append a `tests/test_server_read.py`. Prima verifica come vengono testati gli altri tool (lo stile del file). Aggiungi un test che istanzia `_build_mcp` e verifica che i nuovi tool siano registrati. In stile coerente con i test esistenti del file:

```python
def test_mcp_exposes_case_tools():
    from unittest.mock import MagicMock
    from mcp_suitecrm_radius.__main__ import _build_mcp
    from mcp_suitecrm_radius.server import ToolHandlers

    crm = MagicMock()
    handlers = ToolHandlers(crm)
    mcp = _build_mcp(handlers)
    # FastMCP esposes tool registry via _tools or list_tools depending on version
    names = {t.name for t in mcp._tool_manager._tools.values()}
    assert "get_case_by_number" in names
    assert "get_case_updates" in names
```

- [ ] **Step 2: Run e verifica fallimento**

Run: `pytest tests/test_server_read.py -v -k test_mcp_exposes_case_tools`
Expected: FAIL — `assert 'get_case_by_number' in names`

- [ ] **Step 3: Registrare i tool in `_build_mcp`**

In `src/mcp_suitecrm_radius/__main__.py`, dopo `update_account` e prima di `return mcp`, aggiungere:

```python
    @mcp.tool()
    def get_case_by_number(case_number: str) -> dict[str, Any] | None:
        """Recupera un ticket di assistenza (Case) tramite il suo numero progressivo.
        Accetta sia formato pulito ("12345") sia con separatori vocali ("1-2-3-4-5",
        "ticket 12345"). Ritorna il riepilogo del ticket: id, numero, oggetto, stato
        (New / Assigned / In Progress / Pending Input / Closed / Rejected), priorità,
        account collegato, date di apertura/ultima modifica, tecnico assegnato.

        USO: chiamare quando il cliente fornisce un numero ticket per ottenere il
        contesto base prima di leggere gli aggiornamenti con `get_case_updates`.
        Ritorna None se il ticket non esiste o l'input non è un numero valido.

        IMPORTANTE: NON riusare risultati di chiamate precedenti — ogni richiesta del
        cliente per un ticket richiede una nuova invocazione del tool.
        """
        return handlers.get_case_by_number(case_number=case_number)

    @mcp.tool()
    def get_case_updates(
        case_id: str,
        limit: int = 5,
        include_internal: bool = False,
    ) -> list[dict[str, Any]]:
        """Elenca gli ultimi aggiornamenti (AOP_Case_Updates) di un ticket, ordinati
        dal più recente. Accetta l'`id` (UUID) del ticket — ottenerlo prima da
        `get_case_by_number`. Ritorna lista di update con: oggetto, descrizione,
        autore, data, flag interno.

        Per default ESCLUDE gli update interni allo staff (`internal=true`):
        impostare `include_internal=True` solo se serve diagnostica completa.
        Limit max 50 (default 5).

        IMPORTANTE: chiamare SEMPRE per il `case_id` corrente. Niente cache tra turni.
        """
        return handlers.get_case_updates(
            case_id=case_id,
            limit=limit,
            include_internal=include_internal,
        )
```

- [ ] **Step 4: Run e verifica passaggio**

Run: `pytest tests/test_server_read.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/mcp_suitecrm_radius/__main__.py tests/test_server_read.py
git commit -m "feat(mcp): expose get_case_by_number and get_case_updates as MCP tools"
```

---

## Task 6: Aggiungere supporto stdio transport

**Files:**
- Modify: `src/mcp_suitecrm_radius/__main__.py`
- Modify: `Dockerfile`
- Modify: `README.md` (sezione "Stdio mode")

- [ ] **Step 1: Implementare flag stdio in `main()`**

Sostituire la `def main()` esistente in `src/mcp_suitecrm_radius/__main__.py`:

```python
def main() -> None:
    import os, sys
    settings = Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,  # critical: stdio transport reserves stdout for protocol
    )
    crm = CrmClient(
        url=settings.full_url,
        user=settings.crm_user,
        password=settings.crm_pass.get_secret_value(),
        application=settings.crm_application,
    )
    handlers = ToolHandlers(crm)
    mcp = _build_mcp(handlers)

    transport = os.environ.get("MCP_TRANSPORT", "sse").lower()
    if transport == "stdio":
        mcp.run(transport="stdio")
        return

    app = mcp.sse_app()
    wrapped = BearerAuthMiddleware(app, settings.mcp_auth_token.get_secret_value())
    import uvicorn
    uvicorn.run(
        wrapped,
        host=settings.mcp_bind_host,
        port=settings.mcp_bind_port,
    )
```

- [ ] **Step 2: Verifica startup stdio**

Run (richiede env vars per CRM, vedi `.env.example`):

```bash
cd /Users/daniele/Desktop/mcp-suitecrm-radius
MCP_TRANSPORT=stdio MCP_AUTH_TOKEN=xxx CRM_USER=xxx CRM_PASS=xxx \
  CRM_HOST=devcrm.tecnoadsl.it \
  python -m mcp_suitecrm_radius < /dev/null
```

Expected: il processo non binda nessuna porta, scrive log su stderr "logged in to SuiteCRM, session acquired" e attende su stdin (lo abbiamo chiuso, esce subito senza stack trace).

- [ ] **Step 3: Documentare in README.md**

Aggiungere sezione (dopo la sezione "Configuration"):

```markdown
## Transport modes

The server supports two transports controlled by the env var `MCP_TRANSPORT`:

- `MCP_TRANSPORT=sse` (default): HTTP/SSE on `MCP_BIND_HOST:MCP_BIND_PORT`,
  protected by Bearer token. Used by OpenClaw and other HTTP clients.
- `MCP_TRANSPORT=stdio`: STDIO transport, used by AVA (Asterisk AI Voice Agent)
  which spawns the server as a subprocess. No port is bound; logging goes to stderr.
```

- [ ] **Step 4: Commit**

```bash
git add src/mcp_suitecrm_radius/__main__.py README.md
git commit -m "feat(mcp): support MCP_TRANSPORT=stdio for subprocess use"
```

---

## Task 7: E2E smoke test contro devcrm.tecnoadsl.it

**Files:**
- Modify: `tests/test_e2e_devcrm.py`

- [ ] **Step 1: Aggiungere test E2E (skippato senza env)**

Append a `tests/test_e2e_devcrm.py`:

```python
@pytest.mark.skipif(
    not os.environ.get("E2E_DEVCRM"),
    reason="E2E disabled (set E2E_DEVCRM=1 to enable)",
)
def test_e2e_get_case_by_number_known_ticket():
    """Smoke test: a known case number on devcrm should return a valid summary.
    Set E2E_KNOWN_CASE_NUMBER to a real case_number on devcrm before running."""
    case_num = os.environ.get("E2E_KNOWN_CASE_NUMBER")
    if not case_num:
        pytest.skip("E2E_KNOWN_CASE_NUMBER not set")
    handlers = _build_handlers_from_env()
    case = handlers.get_case_by_number(case_num)
    assert case is not None
    assert case["case_number"] == case_num
    assert case["status"] is not None
    updates = handlers.get_case_updates(case["id"], limit=3)
    assert isinstance(updates, list)
```

(`_build_handlers_from_env()` deve già esistere nel file — usa lo stesso pattern degli altri test E2E.)

- [ ] **Step 2: Eseguire E2E con un ticket reale**

Su `devcrm.tecnoadsl.it`, identificare un case_number esistente (es. dal modulo Cases/AOP_Cases, prendere un caso recente):

```bash
cd /Users/daniele/Desktop/mcp-suitecrm-radius
E2E_DEVCRM=1 E2E_KNOWN_CASE_NUMBER=<numero> \
  CRM_HOST=devcrm.tecnoadsl.it CRM_USER=<utente> CRM_PASS=<pass> \
  pytest tests/test_e2e_devcrm.py::test_e2e_get_case_by_number_known_ticket -v
```

Expected: PASS, output mostra status e almeno un update (se ce ne sono).

Se fallisce: ispezionare la query effettiva nel log e verificare il nome del modulo (su alcuni schemi è `Cases` invece di `AOP_Cases`). Se servisse `Cases`, aggiornare la costante in `server.py`.

- [ ] **Step 3: Commit**

```bash
git add tests/test_e2e_devcrm.py
git commit -m "test(mcp): e2e smoke test for case lookup against devcrm"
```

---

## Task 8: Build & deploy nuovo container MCP su 192.168.1.250

**Files:**
- Modify: `docker-compose.yml` (verifica solo, no edit) — il container SSE già LIVE per OpenClaw deve continuare a girare uguale.

- [ ] **Step 1: Build immagine localmente**

Run:

```bash
cd /Users/daniele/Desktop/mcp-suitecrm-radius
docker build -t mcp-suitecrm-radius:0.2.0 .
```

Expected: build OK.

- [ ] **Step 2: Push immagine al registry locale (se usato)**

Se il deploy su 192.168.1.250 usa un registry locale (vedi `docker-compose.yml`): `docker tag` + `docker push`. Se invece il deploy usa rsync + `docker compose build` lato server: skippare questo step.

- [ ] **Step 3: Deploy su 192.168.1.250**

```bash
ssh root@192.168.1.250 "cd /opt/mcp-suitecrm-radius && git pull && docker compose build && docker compose up -d"
```

Expected: container `mcp-suitecrm-radius` riavviato in modalità SSE (default), :8765 ancora raggiungibile.

- [ ] **Step 4: Smoke test SSE post-deploy**

Su Mac:

```bash
curl -sS -H "Authorization: Bearer $TOKEN" https://192.168.1.250:8765/sse | head
```

Expected: connessione SSE OK (stream di evento iniziale `endpoint`).

Verificare anche da OpenClaw che gli 8 tool esistenti funzionino come prima — non devono regredire.

- [ ] **Step 5: Commit infra (se ci sono modifiche locali)**

```bash
git add -A && git commit -m "chore: bump mcp-suitecrm-radius to 0.2.0 with case tools"
```

---

## Task 9: Business tool `RequestTicketFollowupTool` in AVA

**Files:**
- Create: `src/tools/business/ticket_followup.py`
- Create: `tests/test_ticket_followup.py`

- [ ] **Step 1: Studiare un business tool esistente come riferimento**

Read: `/Users/daniele/Desktop/AVA-FusionPBX/src/tools/business/request_transcript.py` per capire il pattern (BaseTool subclass, `__init__`, `parameters_schema`, `execute`, output `{message, data}`).

Read: `/Users/daniele/Desktop/AVA-FusionPBX/src/tools/base.py` per la firma esatta di `BaseTool`.

- [ ] **Step 2: Test che fallisce**

Crea `tests/test_ticket_followup.py`:

```python
import pytest
from unittest.mock import AsyncMock, MagicMock
from src.tools.business.ticket_followup import RequestTicketFollowupTool


@pytest.fixture
def mcp_manager():
    m = MagicMock()
    m.call_tool = AsyncMock()
    return m


@pytest.mark.asyncio
async def test_followup_open_ticket_with_updates(mcp_manager):
    mcp_manager.call_tool.side_effect = [
        # get_case_by_number
        {"id": "case-1", "case_number": "12345", "name": "Linea giù",
         "status": "Assigned", "priority": "P2", "account_name": "Mario Rossi",
         "date_entered": "2026-05-01", "date_modified": "2026-05-07",
         "assigned_user_name": "Tecnico A"},
        # get_case_updates
        [{"id": "u1", "name": "Sopralluogo programmato",
          "description": "Tecnico passerà domani mattina.",
          "date_entered": "2026-05-07 14:00:00", "internal": False,
          "created_by_name": "Tecnico A"}],
    ]
    tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
    result = await tool.execute({"case_number": "12345"})

    assert result["data"]["found"] is True
    assert result["data"]["status"] == "Assigned"
    assert result["data"]["should_escalate"] is False
    assert "12345" in result["message"]
    assert "Tecnico passerà domani" in result["message"]


@pytest.mark.asyncio
async def test_followup_ticket_not_found(mcp_manager):
    mcp_manager.call_tool.side_effect = [None]
    tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
    result = await tool.execute({"case_number": "99999"})

    assert result["data"]["found"] is False
    assert result["data"]["should_escalate"] is True
    assert "non" in result["message"].lower()


@pytest.mark.asyncio
async def test_followup_closed_ticket_flags_escalation(mcp_manager):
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
    result = await tool.execute({"case_number": "12300"})

    assert result["data"]["status"] == "Closed"
    assert result["data"]["should_escalate"] is True
    assert "chiuso" in result["message"].lower()


@pytest.mark.asyncio
async def test_followup_invalid_case_number(mcp_manager):
    tool = RequestTicketFollowupTool(mcp_manager=mcp_manager)
    result = await tool.execute({"case_number": "abc"})

    assert result["data"]["found"] is False
    assert result["data"]["should_escalate"] is True
    mcp_manager.call_tool.assert_not_called()
```

- [ ] **Step 3: Run e verifica fallimento**

Run: `cd /Users/daniele/Desktop/AVA-FusionPBX && pytest tests/test_ticket_followup.py -v`
Expected: FAIL — `ModuleNotFoundError: src.tools.business.ticket_followup`

- [ ] **Step 4: Implementazione**

Crea `src/tools/business/ticket_followup.py`:

```python
"""Business tool: ticket follow-up (sollecito) for AVA voice agent.

Looks up a SuiteCRM AOP_Case by case_number, fetches the latest non-internal
updates, and produces a spoken summary plus an `should_escalate` flag the
prompt can use to decide whether to transfer to a human operator.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from src.tools.base import BaseTool

logger = logging.getLogger(__name__)

CLOSED_STATUSES = {"Closed", "Rejected"}
_DIGIT_RE = re.compile(r"\d+")


def _normalize(case_number: str) -> str | None:
    if not case_number:
        return None
    digits = "".join(_DIGIT_RE.findall(case_number))
    if not digits or len(digits) > 9:
        return None
    return digits


def _format_message(
    case: dict[str, Any], updates: list[dict[str, Any]]
) -> str:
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


class RequestTicketFollowupTool(BaseTool):
    name = "request_ticket_followup"
    description = (
        "Recupera lo stato e l'ultimo aggiornamento di un ticket di assistenza "
        "esistente, dato il suo numero. Usalo SOLO quando il cliente chiama per "
        "sollecitare un ticket già aperto e fornisce il numero. Restituisce un "
        "messaggio già pronto da leggere e un flag `should_escalate` che indica "
        "se è il caso di trasferire a un operatore umano (ticket non trovato, "
        "ticket chiuso, o errori). Se il cliente NON ha il numero ticket, NON "
        "chiamare questo tool: chiedi prima il numero."
    )

    def __init__(self, mcp_manager):
        super().__init__()
        self._mcp = mcp_manager

    @property
    def parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "case_number": {
                    "type": "string",
                    "description": (
                        "Numero del ticket fornito dal cliente. Solo cifre, "
                        "anche con spazi/trattini ('1-2-3-4-5')."
                    ),
                }
            },
            "required": ["case_number"],
        }

    async def execute(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = args.get("case_number", "")
        normalized = _normalize(raw)
        if normalized is None:
            return {
                "message": (
                    "Non sono riuscito a interpretare il numero del ticket. "
                    "Ti passo a un operatore."
                ),
                "data": {"found": False, "should_escalate": True,
                         "reason": "invalid_input"},
            }

        try:
            case = await self._mcp.call_tool(
                "suitecrm_radius", "get_case_by_number",
                {"case_number": normalized},
            )
        except Exception as e:
            logger.exception("get_case_by_number failed: %s", e)
            return {
                "message": (
                    "C'è un problema temporaneo nel sistema ticket. "
                    "Ti passo a un operatore."
                ),
                "data": {"found": False, "should_escalate": True,
                         "reason": "mcp_error"},
            }

        if not case:
            return {
                "message": (
                    f"Non trovo nessun ticket con il numero {normalized}. "
                    "Vuoi verificare il numero o ti passo a un operatore?"
                ),
                "data": {"found": False, "should_escalate": True,
                         "reason": "not_found"},
            }

        try:
            updates = await self._mcp.call_tool(
                "suitecrm_radius", "get_case_updates",
                {"case_id": case["id"], "limit": 3},
            ) or []
        except Exception as e:
            logger.exception("get_case_updates failed: %s", e)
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
```

**Nota:** Le esatte signature di `BaseTool` (parametri `__init__`, sync vs async, presenza di `name`/`description` come class attr o property) vanno verificate al Step 1. Se la classe richiede ad es. `async def execute(self, **kwargs)` invece di `args: dict`, adattare di conseguenza.

- [ ] **Step 5: Run test e verifica passaggio**

Run: `pytest tests/test_ticket_followup.py -v`
Expected: PASS (4 test)

- [ ] **Step 6: Commit**

```bash
git add src/tools/business/ticket_followup.py tests/test_ticket_followup.py
git commit -m "feat(tools): add request_ticket_followup business tool"
```

---

## Task 10: Wire MCP server `suitecrm_radius` (stdio) in ai-agent.yaml

**Files:**
- Modify: `config/ai-agent.yaml`

- [ ] **Step 1: Aggiungere il server alla sezione `mcp.servers`**

Trovare nel file la sezione `mcp:` (vicino linea ~1200 in base alla struttura attuale, dopo `aviation_atis`). Aggiungere il nuovo server prima della chiusura della mappa `servers`:

```yaml
    suitecrm_radius:
      transport: stdio
      command:
        - python3
        - '-m'
        - mcp_suitecrm_radius
      env:
        MCP_TRANSPORT: stdio
        CRM_HOST: ${SUITECRM_HOST}
        CRM_USER: ${SUITECRM_USER}
        CRM_PASS: ${SUITECRM_PASS}
        CRM_APPLICATION: AVA
        LOG_LEVEL: INFO
      defaults:
        timeout_ms: 12000
        slow_response_threshold_ms: 2500
        slow_response_message: Sto controllando il tuo ticket, un attimo...
      tools:
        - name: get_case_by_number
          expose_as: mcp_suitecrm_get_case
          description: Recupera ticket di assistenza per numero progressivo
        - name: get_case_updates
          expose_as: mcp_suitecrm_case_updates
          description: Lista degli ultimi aggiornamenti pubblici di un ticket
```

E impostare:

```yaml
mcp:
  enabled: true
```

(se era `false`).

- [ ] **Step 2: Verificare lo schema con dry-run**

Run sul container ai_engine VM150:

```bash
ssh root@<vm150-ip> "docker exec ai_engine python -c 'from src.config.loader import load_config; c=load_config(); print(c[\"mcp\"][\"servers\"][\"suitecrm_radius\"])'"
```

Expected: stampa il dict YAML caricato con `transport: stdio` ecc.

- [ ] **Step 3: Verificare che mcp-suitecrm-radius sia installato nel container ai_engine**

Il package deve essere `pip install`-ato dentro l'immagine ai_engine. Aggiungere a `requirements.txt`:

```
mcp-suitecrm-radius @ git+https://github.com/tecnoadsl/mcp-suitecrm-radius.git@v0.2.0
```

(O se git remote non esiste ancora: copiare la dir `/opt/mcp-suitecrm-radius` nel container via volume mount in `docker-compose.yml`. **Decidere quale**: se il repo è solo locale Mac, usare bind mount; se push su GitHub privato, usare git+ssh.)

- [ ] **Step 4: Commit**

```bash
git add config/ai-agent.yaml requirements.txt
git commit -m "feat(config): register suitecrm_radius MCP server (stdio) for ticket lookup"
```

---

## Task 11: Aggiornare il context dell'agente VM150 (variant B / Claude)

**Files:**
- Modify: `config/ai-agent.yaml` (sezione contexts del variant B)

- [ ] **Step 1: Identificare il context corrente di VM150**

Ispezionare `config/ai-agent.yaml` e trovare il context usato dall'ext 531 di VM150 (memoria: variant B Claude Sonnet 4.5 + Deepgram + Aura-2). Probabilmente il context si chiama `tecnoadsl_b` o simile. Se non esiste, controllare `config/contexts/` e i platform mapping.

Run: `grep -n "tecnoadsl\|variant_b\|claude.*sonnet" config/ai-agent.yaml`

- [ ] **Step 2: Aggiornare il prompt del context**

Nel context VM150, integrare nel `prompt:` queste istruzioni (in italiano, in coda al prompt esistente). NON sostituire il prompt esistente — appenderlo:

```yaml
prompt: >
  ... (prompt esistente) ...

  ===== SOLLECITO TICKET =====

  Se il cliente sta chiamando per SOLLECITARE un ticket di assistenza già
  aperto (frasi tipo "vorrei sapere a che punto è il ticket", "ho aperto
  una segnalazione e non ho avuto risposta", "sto chiamando per il
  guasto di ieri"), segui questo flusso:

  1. CHIEDI il numero del ticket: "Mi può confermare il numero del ticket
     che vuole verificare? Sono solo cifre."

  2. ASCOLTA il numero. Se la trascrizione è incerta, RIPETI in eco:
     "Ho capito ticket [cifra a cifra], confermi?"

  3. Se il cliente non riesce a fornire il numero a voce dopo 2 tentativi,
     DICI: "Mi può digitare il numero sulla tastiera del telefono? Premi
     i tasti corrispondenti seguiti dal cancelletto." (Il sistema
     raccoglierà i DTMF e te li passerà come case_number.)

  4. APPENA hai un numero, chiama IMMEDIATAMENTE il tool
     `request_ticket_followup` con `case_number` = il numero raccolto.
     Non dire "un attimo" o "verifico" — chiama direttamente.

  5. LEGGI al cliente il `message` ritornato dal tool, SENZA aggiungere
     dettagli inventati.

  6. Se la risposta del tool ha `should_escalate=true`:
     - Conferma con il cliente: "Vuole che la passi a un operatore?"
     - Se sì, chiama il tool `transfer` verso la coda operatori.
     - Se no, ringrazia e chiudi cordialmente.

  7. Se `should_escalate=false`, chiedi: "Le serve qualcos'altro su
     questo ticket?" Se no, chiudi.

  REGOLE FERREE:
  - NON inventare aggiornamenti che il tool non ha ritornato.
  - NON promettere tempi di risoluzione.
  - Se il cliente apre un NUOVO problema diverso dal sollecito, esci da
     questo flusso e gestiscilo come segnalazione nuova (apertura ticket
     standard via il workflow esistente).
```

- [ ] **Step 3: Aggiungere i tool alla `tools:` list del context**

Sempre nello stesso context, nella lista `tools:`:

```yaml
tools:
  - hangup_call
  - transfer
  - request_ticket_followup       # nuovo
  - mcp_suitecrm_get_case          # esposto via MCP, opzionale (LLM può decidere se chiamare diretto invece dell'orchestrator — preferiamo l'orchestrator)
  - mcp_suitecrm_case_updates
  ... (altri tool esistenti) ...
```

**Decisione:** preferire `request_ticket_followup` come unico entrypoint (più prevedibile, fa la formattazione vocale) e tenere i tool MCP grezzi disponibili come fallback per query diagnostiche fatte dal LLM. In alternativa, escluderli del tutto dal context per minimizzare confusione.

- [ ] **Step 4: Validare YAML**

Run: `python -c "import yaml; yaml.safe_load(open('config/ai-agent.yaml'))"`
Expected: nessun errore.

- [ ] **Step 5: Commit**

```bash
git add config/ai-agent.yaml
git commit -m "feat(config): add ticket follow-up flow to VM150 variant B context"
```

---

## Task 12: DTMF fallback — verifica raccolta cifre nel pipeline

**Files:**
- Modify: `src/pipelines/<pipeline-vm150>.py` (probabilmente `groq.py` o config-driven)
- Modify: `tests/test_dtmf_collection.py` (se esiste; altrimenti documentare)

- [ ] **Step 1: Verificare se la pipeline supporta DTMF in-call**

Run: `grep -rn "dtmf\|DTMF\|digit" /Users/daniele/Desktop/AVA-FusionPBX/src/pipelines/ src/core/ 2>/dev/null | head -30`

Atteso: trovare gestione DTMF nell'orchestrator. Se ESISTE già una primitiva tipo `collect_digits(prompt, end_char='#')`, integrarla esponendola all'LLM come tool builtin `collect_dtmf_digits`.

- [ ] **Step 2: Esporre tool `collect_dtmf_digits`**

Se manca, creare `src/tools/telephony/collect_dtmf.py` (path coerente con `src/tools/telephony/`):

```python
from src.tools.base import BaseTool

class CollectDtmfDigitsTool(BaseTool):
    name = "collect_dtmf_digits"
    description = (
        "Riproduce un prompt vocale e raccoglie cifre DTMF dalla tastiera del "
        "chiamante fino al tasto cancelletto (#) o timeout. Restituisce la "
        "stringa di cifre raccolte. Usalo come fallback se la trascrizione "
        "vocale di numeri non è affidabile."
    )

    def __init__(self, telephony_session):
        super().__init__()
        self._tel = telephony_session

    @property
    def parameters_schema(self):
        return {
            "type": "object",
            "properties": {
                "prompt_text": {"type": "string"},
                "max_digits": {"type": "integer", "default": 9},
                "timeout_seconds": {"type": "integer", "default": 15},
            },
            "required": ["prompt_text"],
        }

    async def execute(self, args):
        digits = await self._tel.collect_digits(
            prompt=args["prompt_text"],
            max_digits=args.get("max_digits", 9),
            terminator="#",
            timeout_s=args.get("timeout_seconds", 15),
        )
        return {
            "message": "",
            "data": {"digits": digits or "", "ok": bool(digits)},
        }
```

(Adattare `self._tel.collect_digits` al metodo concreto della telephony layer di AVA — verificare leggendo `src/core/` o `src/providers/`.)

- [ ] **Step 3: Aggiornare il prompt al Task 11**

Nel prompt VM150 (Task 11 step 2), sostituire lo step "premi i tasti..." con:

```
4. Se vocale fallisce 2 volte, chiama `collect_dtmf_digits` con:
   prompt_text="Per favore digiti il numero del ticket sulla tastiera, seguito da cancelletto.",
   max_digits=9.
   Poi chiama `request_ticket_followup` con `case_number` = `digits` ricevuti.
```

- [ ] **Step 4: Commit**

```bash
git add src/tools/telephony/collect_dtmf.py config/ai-agent.yaml
git commit -m "feat(tools): collect_dtmf_digits tool as STT fallback for ticket numbers"
```

---

## Task 13: n8n VM150 — registrare evento "sollecito" come AOP_Case_Updates

**Files:**
- Modify: workflow n8n `ava-b-call-handler` su VM150 (export JSON → modify → import)

- [ ] **Step 1: Esportare il workflow corrente**

Su VM150:

```bash
ssh tecnoadsl@<vm150-ip>
docker exec n8n n8n export:workflow --id=<id-ava-b-call-handler> --output=/tmp/ava-b.json
scp <vm150>:/tmp/ava-b.json ~/Desktop/ava-b-current.json
```

- [ ] **Step 2: Aggiungere un branch "Case Update on Followup"**

Editare il JSON o usare l'UI n8n. Logica:

1. Dopo il nodo che riceve il payload AVA post-call (con `metadata.followup.case_id` se presente).
2. **IF** `metadata.followup.case_id` esiste:
   - **HTTP Request** a SuiteCRM REST API (`set_entry` su `AOP_Case_Updates`):
     - `module_name`: `AOP_Case_Updates`
     - `name_value_list`:
       - `name`: `[Sollecito cliente AVA] {{caller_id}} {{call_start_iso}}`
       - `description`: `Cliente ha chiamato per sollecitare. Esito chiamata: {{outcome}}. Trasferito: {{transferred ? 'sì' : 'no'}}.`
       - `case_id`: `{{metadata.followup.case_id}}`
       - `internal`: `1` (visibile solo allo staff)

3. Salvare il workflow con suffisso `-with-followup`.

- [ ] **Step 3: Re-import e attivare**

```bash
scp ~/Desktop/ava-b-with-followup.json <vm150>:/tmp/
ssh root@<vm150> "docker exec -i n8n n8n import:workflow --input=/tmp/ava-b-with-followup.json"
```

Attivare il workflow nuovo, disattivare il vecchio (rollback rapido se serve).

- [ ] **Step 4: Documentare in memoria**

Aggiornare `~/.claude/.../memory/ava-ab-test-cnmaestro.md` con: "Variant B include flow sollecito ticket: cliente fornisce case_number → AVA legge stato + ultimo update → escalation se chiuso/non trovato → n8n registra AOP_Case_Updates `[Sollecito cliente AVA]` (internal=1) sul case originale."

---

## Task 14: Test E2E end-to-end con chiamata reale su VM150

**Files:** nessuno modificato — solo esecuzione

- [ ] **Step 1: Preparare un ticket di test su devcrm/CRM**

Creare manualmente un ticket di test su SuiteCRM con:
- `case_number`: noto (es. `99001`)
- `name`: "Test sollecito AVA"
- `status`: `Assigned`
- almeno 2 update pubblici (`internal=0`) con descrizione realistica

- [ ] **Step 2: Chiamare ext 531 (VM150) da un telefono test**

Flow di test:
1. Saluto AVA
2. Tester dice: "Sto chiamando per sollecitare un ticket"
3. AVA chiede il numero
4. Tester dice: "novanta-novemila-uno" (variazioni vocali)
5. AVA conferma in eco e chiama il tool
6. AVA legge stato + ultimo update
7. AVA chiede se serve altro

- [ ] **Step 3: Verificare i log**

Su VM150:

```bash
docker logs ai_engine --tail 200 | grep -i "request_ticket_followup\|get_case"
docker logs n8n --tail 200 | grep -i "followup"
```

Expected:
- `ai_engine` mostra invocazione tool con il `case_number` normalizzato.
- `n8n` mostra creazione del nuovo `AOP_Case_Updates` con `[Sollecito cliente AVA]`.

- [ ] **Step 4: Verificare su SuiteCRM**

Aprire il ticket 99001 su SuiteCRM web UI e verificare che ci sia un nuovo update `[Sollecito cliente AVA] ...` con `internal=true`.

- [ ] **Step 5: Test ticket non esistente**

Richiamare ext 531, fornire `case_number` `99999` (non esistente). AVA deve dire qualcosa tipo "non trovo nessun ticket con il numero 99999, vuoi verificare o ti passo a un operatore?"

- [ ] **Step 6: Test ticket chiuso**

Aggiornare ticket 99001 a stato `Closed`, richiamare. AVA deve segnalare la chiusura e proporre escalation.

- [ ] **Step 7: Test fallback DTMF**

Provare a fornire un numero confondendo intenzionalmente la STT (es. parlare in dialetto, voce coperta). AVA dopo 2 tentativi falliti deve invitare alla tastiera DTMF.

- [ ] **Step 8: Documentare il risultato**

Aggiornare la memoria progetto con esito: cosa funziona, cosa va tunato (timeouts, prompt, voce).

---

## Out of scope (esplicito)

- VM149 (variant A / ElevenLabs): porting in fase 2, dopo metriche A/B.
- Apertura automatica di nuovi ticket linkati al sollecito (creiamo solo `AOP_Case_Updates`, non un nuovo case).
- Lookup ticket per nome cliente / telefono chiamante (richiede match anagrafica robusto, fuori scope).
- Web/app self-service: solo voce.
- Multi-lingua: solo italiano.

---

## Risk register

| Rischio | Mitigazione |
|---|---|
| Modulo SuiteCRM è `Cases` non `AOP_Cases` | Verificato in Task 7 con E2E reale. Se serve `Cases`, costante centralizzata. |
| `AOP_Case_Updates.internal` non è il flag corretto | Da verificare lo schema reale: alcuni schemi usano `internal_c` o booleano vs '0'/'1'. Verificare in Task 7. |
| FastMCP versione non supporta `mcp.run(transport="stdio")` | Patch in Task 6 verificata smoke test. In alternativa usare `stdio_server()` lower-level. |
| AVA `BaseTool` API diversa da quanto presunto | Task 9 step 1 impone lettura del codice prima di scrivere. |
| Spawn subprocess MCP dal container ai_engine fallisce per credenziali CRM mancanti | Var passate via env in `mcp.servers.suitecrm_radius.env`, validate in `Settings`. |
| LLM Claude ignora il flow e inventa update | Prompt Task 11 enfatizza "NON inventare". Add eval con call simulate dopo deploy. |
| Latenza percepita > 3s | `slow_response_message` configurato a 2.5s, copre il gap. |

---

## Verification before completion

Prima di considerare la feature "done":
- [ ] Tutti i test unitari MCP passano (Task 1-5).
- [ ] Test E2E SuiteCRM passa (Task 7).
- [ ] Container MCP deployato e SSE OpenClaw non regredito (Task 8).
- [ ] Test unitari business tool AVA passano (Task 9).
- [ ] AVA ai_engine si avvia su VM150 con MCP `suitecrm_radius` connesso (Task 10).
- [ ] Test E2E con telefono reale: 4 scenari OK (open / not found / closed / DTMF fallback) (Task 14).
- [ ] Memoria progetto aggiornata (Task 13 step 4).
