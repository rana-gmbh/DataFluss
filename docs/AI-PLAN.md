# AI in DataFluss: plan

DataFluss gets optional help from AI to design and fill databases: an **MCP server** that AI apps such as
Claude Desktop, Claude Code or the Codex CLI can use, and an **assistant inside DataFluss** that talks to
Anthropic, OpenAI or a local model with the person's own key. DataFluss stays the base software: every
database works fully without AI, on a server and in the desktop app, and AI is **off** until someone
switches it on for a database.

Decided on 2026-11-29 (the user's answers):

- **Who:** only admins. A new right "KI nutzen" (`ai.use`) that only IT has by default; the role editor can
  grant it to other roles later. Changing the design through AI additionally needs `tables.design`, as in the
  designer; records follow each table's rights.
- **What leaves the database:** the structure (tables, fields, record pages, views) whenever AI is on;
  **records only when a second switch** "KI darf Datensätze lesen und ändern" is on for the database.
- **Providers first:** Anthropic and OpenAI with an API key, and local models through an
  OpenAI-compatible address (Ollama, LM Studio, llama.cpp server), so no data has to leave the computer.

## 1. What is possible with which subscription

| The person has | How it reaches DataFluss | Notes |
|---|---|---|
| Anthropic API key | The assistant in DataFluss (Messages API with tools) | Paid per use on the person's Anthropic account |
| OpenAI API key | The assistant in DataFluss (Chat Completions API with tools) | Paid per use on the person's OpenAI account |
| Local model (Ollama, LM Studio) | The assistant, provider "OpenAI-compatible", address such as `http://localhost:11434/v1` | Free, data stays on the computer; quality depends on the model, it must support tool calls |
| Claude Pro/Max subscription | **The MCP server**, used from Claude Desktop or Claude Code | Anthropic does not allow third-party apps to sign in with claude.ai accounts or use subscription limits, so DataFluss never asks for Claude credentials. Claude Desktop and Claude Code connect to DataFluss's MCP server instead and use the subscription there |
| ChatGPT Plus/Pro/Business subscription | **The MCP server**, used from the Codex CLI (signed in with ChatGPT) or ChatGPT's connectors (developer mode) | Same reasoning: the subscription stays in OpenAI's apps; ChatGPT's own connectors need a public HTTPS address with OAuth (phase 5) |

So a subscription is always used *from the AI vendor's app towards DataFluss* (MCP), and an API key or a
local model is used *from DataFluss towards the vendor* (assistant). Both paths call the same tools with the
same checks, so what AI may do is decided in one place. The legal and technical state was checked in
November 2026; vendors change their terms, so check again before each release that advertises it.

## 2. What exists and is reused

| Piece | Today | For AI |
|---|---|---|
| Design services | `tables/services.py`: create_table, create_field, edit_field, change_type, set_rights, set_order | The tools call exactly these, so every check of the designer applies |
| Templates | `tables/blueprints.py` apply/export, `tables/template_check.py` check_untrusted | "Build tables from a template": the AI writes a template, the strict check of the template site checks it, apply builds it in one transaction. Export gives the AI the whole design as one JSON |
| Formulas | `tables/formula.py` to_keys/check | A tool checks a formula before a field is made |
| Rights | `core/permissions.py`, `core/rights.py`, `core/fieldrules.py`, `services.may_read/may_edit` | New capability `ai.use` (area Verwaltung); hidden fields stay hidden from AI too |
| Audit | `core/audit.py` | Every change through AI is logged with action `ai` and its source (MCP or assistant) |
| History | `ChangeLog` per field, recycle bin for records | Undo of a whole AI step (below); deleted records go to the bin |
| Sync | `SchoolSettings` in the school payload; TrackedModels | The switches travel with the school's settings (changed on the server only); keys, tokens and AI history are local models and never sync |
| Outgoing HTTP | `tables/tmdb.py`, `tables/wikipedia.py`: standard library, own User-Agent | Same pattern for Anthropic and OpenAI; no new dependency in the server image or the desktop sidecar |

## 3. Switches, keys and rights

- `SchoolSettings.ai_enabled` (default **off**) and `SchoolSettings.ai_rows` (default **off**). New databases,
  restored backups and templates never switch them on. They are synced to connected computers with the
  school's settings and can only be changed on the server (or a computer's own database), like the
  languages.
- When `ai_enabled` is off, nothing of AI shows: no menu entry, the MCP endpoint answers 404, the assistant
  page is gone, no outgoing calls. The settings page "KI" stays reachable for admins so it can be switched on.
- `ai.use` is a switch under Verwaltung in the role editor; IT always has it.
- **Keys** (`ai.Connection`, one per person and computer): provider, model, address (local models), the key
  encrypted with the database's vault key (`vault/crypto.py`, context `ai:<user id>`). A local model without
  key is fine. Never synced, never in templates or exports, **left out of backups**, never shown again after
  saving (only "ends in …").
- **MCP tokens** (`ai.AccessToken`): made by the person on the settings page, shown once, stored as SHA-256
  only, with a name, "may change" or "read only", last use, revocable. Per database node: a token of the
  server does not open a desktop copy.

## 4. The tools (shared by MCP and the assistant)

`ai/tools.py` holds one registry. Every tool has a name, a description written for models, a JSON schema,
and a kind that decides the checks:

| Kind | Needs |
|---|---|
| `read` (structure) | AI on, `ai.use` |
| `design` | AI on, `ai.use`, `tables.design`; MCP token "may change" |
| `rows_read` | AI on, `ai.use`, `ai_rows` on, the table readable by the person; hidden fields left out |
| `rows_write` | as `rows_read`, the table editable; MCP token "may change" |

Tools of the first version:

- Structure: `describe_database`, `get_table`, `export_tables` (template JSON), `guide` (field types,
  formulas, record pages, template format), `check_formula`.
- Design: `create_tables_from_template` (preview without `apply`, the strict template check, then build),
  `create_table`, `update_table`, `add_field`, `update_field` (label, help, options, settings, compatible
  type change), `archive_field`, `order_fields`, `set_table_rights`, `set_record_page`, `save_view`.
- Records: `list_records` (search, paging), `get_record`, `create_records`, `update_records`,
  `delete_records` (recycle bin).
- History: `list_changes`, `undo_change`.

Every changing tool takes `dry_run`: it runs in a transaction that is rolled back and says what would happen.

**Undo.** Each tool call that changes something is one *change* (`ai.Change`): while it runs, a recorder
notes every tracked row of tables, masks, views and printouts that was created, changed or deleted, with the
state before. "Rückgängig" deletes what was created and puts back what was changed or deleted, in reverse
order, through the normal save (history and sync see it as an ordinary edit). It refuses when something was
changed again since, and says what.

## 5. The MCP server

- Protocol: MCP over JSON-RPC 2.0 (`initialize`, `tools/list`, `tools/call`, `ping`), versions
  2025-06-18 / 2025-03-26 / 2024-11-05, implemented in `ai/mcp.py` without new dependencies.
- **Web server:** Streamable HTTP at `/mcp/` (POST, JSON answers, no server-initiated stream), with
  `Authorization: Bearer <token>`. Claude Code: `claude mcp add --transport http datafluss https://…/mcp/
  --header "Authorization: Bearer …"`; Codex: `[mcp_servers.datafluss] url = …, bearer_token_env_var = …`.
- **Command line:** `python manage.py mcp --token …` speaks MCP over stdin/stdout (self-hosting, development).
- **Desktop app:** the sidecar gets a mode `SIDECAR_MODE=mcp` that speaks the same stdio protocol against the
  database, and the app a command-line switch `DataFluss --mcp <database>` that reads that database's keys
  from the Keychain and starts it, so Claude Desktop can use a local database with a token of that database
  (config snippet on the settings page). The database must exist on this computer; the app need not be open.

## 6. The assistant in DataFluss

- A side panel "KI-Assistent" (button in the top bar, only when AI is on and the person may use it) and a page
  `/ki/`. The person writes what they want ("Eine Datenbank für meine Schallplatten mit Künstlern"), the
  assistant reads the structure, asks back when something is unclear and **prepares** changes.
- **Prepared, not done:** in the assistant, changing tools run against the database as it would be after the
  changes prepared so far (they are replayed in a transaction that is always rolled back), so the model sees
  a consistent state, but nothing is saved. The panel lists the prepared steps with "Anwenden" and
  "Verwerfen". Applying replays them for real in one transaction and makes one change per step, which can be
  undone. No database transaction stays open while the model thinks.
- Providers (`ai/providers.py`): Anthropic Messages API and OpenAI Chat Completions (also for compatible local
  servers), both with tool calls, through the standard library. Timeouts, size limits, plain error messages
  ("Der Schlüssel wird abgelehnt"), at most 20 tool rounds per message.
- What is sent: the system prompt (what DataFluss is, the rules, the language of the person), the
  conversation, and tool results. Records only through the record tools, i.e. only with `ai_rows` on.
- Conversations (`ai.Conversation`) are local, per person, deleted with "Neues Gespräch" and after 30 days.

## 7. Phases

| Phase | Content | State |
|---|---|---|
| 1 | App `ai`: switches, `ai.use`, tool registry, change recorder and undo, MCP core, `/mcp/` with tokens, `manage.py mcp`, tests | built 2026-11-29 |
| 2 | Einstellungen → KI: switches, tokens, own connection (provider, model, key, address), list of AI changes with undo, audit labels, translations | built 2026-11-29 |
| 3 | Assistant: providers, prepared steps, panel and page, apply/discard/undo, tests with a stand-in provider server | built 2026-11-29 |
| 4 | Desktop: sidecar MCP mode, `--mcp` in the shell, config snippets for Claude Desktop, Claude Code, Codex | built 2026-11-29; tried with Claude Desktop and the test app on 2026-11-30. `--mcp` builds no Tauri app, because on macOS that registered the bridge as the running app and DataFluss would then not open while Claude Desktop was connected |
| 5 | Later: OAuth 2.1 for remote connectors (claude.ai, ChatGPT developer mode), streamed answers, AI help in the import (column mapping) and in the formula dialog, rights finer than "admins", cost hints | open |

## 8. Open points and risks

- Remote connectors in claude.ai and ChatGPT need OAuth; until phase 5 they reach DataFluss only through
  Claude Desktop/Claude Code/Codex with a token.
- Models make mistakes: everything goes through the same checks as the designer, records go to the bin, and
  every step can be undone, but a person should look at what the assistant prepared before applying it.
- The private premium module lists session-less URL names in its role tests (`STILL_OPEN`); it must learn
  `ai_mcp` when it is pinned to a platform with this plan.
- Tokens of a server are as powerful as the person; they should get an expiry date (phase 5).
