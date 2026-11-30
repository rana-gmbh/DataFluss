# AI help (optional)

DataFluss works fully without AI, and AI is **off** in every database until someone switches it on. When it
is on, an AI can help to design and fill tables in two ways:

- the **KI-Assistent** inside DataFluss, with your own API key from Anthropic or OpenAI, or with a local
  model (Ollama, LM Studio, llama.cpp server) on your computer or network;
- the **MCP server** of DataFluss, used from AI apps such as Claude Desktop, Claude Code or the Codex CLI.
  This is the way to use a Claude or ChatGPT **subscription**: the subscription stays in the vendor's app,
  and DataFluss never asks for your Anthropic or OpenAI sign-in.

The plan and the decisions behind it are in [AI-PLAN.md](AI-PLAN.md).

## Switching it on

**Einstellungen → KI**, by someone who may change the organisation's settings:

- **KI einschalten**: people whose role has **KI nutzen** (at first only IT, see [roles.md](roles.md)) may use
  the assistant and MCP. The AI then sees how the database is built: tables, fields, record pages, views.
- **KI darf Datensätze lesen und ändern**: only with this second switch does the content of records reach
  the AI, and only from tables the person may read. Hidden fields stay hidden; secret fields are always
  masked.

On a computer connected to a server, both switches come from the server.

What an AI may change follows the person's rights, as in the designer: changing tables needs "Tabellen
gestalten", changing records needs the edit right on the table. Every change is logged under
Einstellungen → Protokoll (action "KI").

## The assistant

1. Under **Einstellungen → KI → Ihr Anbieter** choose Anthropic, OpenAI or a local model, enter the key (not
   needed for most local models) and press **Speichern und testen**. The key belongs to you alone: it is
   stored encrypted on this server or computer, never shown, not synced, and left out of backups and
   templates.
2. Open **KI-Assistent** in the sidebar and write what you need, for example "Lege eine Datenbank für meine
   Schallplatten an, mit Künstlern und Genres".
3. The assistant reads the database and **prepares** changes. Nothing is saved yet: the prepared steps are
   listed with **Anwenden** and **Verwerfen**.
4. After **Anwenden**, every step can be undone under **Einstellungen → KI → Ihre KI-Änderungen**, as long as
   nobody changed the same things since.

## MCP: Claude Desktop, Claude Code, Codex

Under **Einstellungen → KI → MCP** make an access ("Zugang"), optionally read-only. It is shown once,
together with ready-made settings for Claude Code, Claude Desktop and Codex. A server's address is
`https://<server>/mcp/` with the header `Authorization: Bearer <Zugang>`.

A database on a computer has no address. Claude Desktop starts the app for it instead
(macOS):

```json
{"mcpServers": {"datafluss": {"command": "/Applications/DataFluss.app/Contents/MacOS/schulverwaltung",
  "args": ["--mcp", "<id or name of the database>"], "env": {"DATAFLUSS_MCP_TOKEN": "<Zugang>"}}}}
```

For a self-hosted server there is also `python manage.py mcp --token <Zugang>` (MCP over stdin/stdout).

The tools: an overview of the database, details of a table, the design as a template, guides to field types,
formulas, record pages and views, a formula check; building several linked tables from one template; creating
and changing tables and fields, rights, record pages and saved views; and, with the second switch, reading,
creating, changing and deleting records (deleted records go to the recycle bin). Every changing tool can be
tried with `dry_run`, and every change can be undone (`list_changes`, `undo_change`).

ChatGPT's own connectors and claude.ai in the browser need a public address with OAuth; that is planned
(AI-PLAN.md, phase 5).
