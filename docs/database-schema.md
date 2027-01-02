# Database reference

This page is for developers who work on Nanook's code. You do not need it to
use Nanook. For where your data is and how to back it up, see
[Where your data is](6-running-nanook.md#where-your-data-is).

Nanook keeps everything except character cards in one SQLite file,
`data/nanook_chat.db`. A character card is a PNG file in `data/characters/`,
and the database holds only an index of those files.

| Fact | Value |
|---|---|
| Tables | 14 |
| Explicit indexes | 10 |
| Views | 2 |
| Triggers | 1 |
| Database version | 29 |
| Journal mode | WAL |
| `synchronous` | NORMAL on startup (`init_db`), SQLite default (FULL) on request connections |
| `foreign_keys` | ON, set on every connection |

This page is the only copy of the schema, and it is maintained by hand. A
schema change, a new migration or a new default setting is not finished until
it is written here. Every `CREATE TABLE` below was read out of a database that
Nanook had just created.

On this page:

- [How the tables are linked](#how-the-tables-are-linked)
- [Tables](#tables): [`characters`](#characters), [`chats`](#chats),
  [`messages`](#messages), [`message_swipes`](#message_swipes),
  [`personas`](#personas), [`persona_versions`](#persona_versions),
  [`chat_scene_versions`](#chat_scene_versions), [`lorebooks`](#lorebooks), [`settings`](#settings),
  [`connections`](#connections), [`app_state`](#app_state), [`system_prompts`](#system_prompts),
  [`reply_generations`](#reply_generations), [`schema_migrations`](#schema_migrations)
- [Views](#views)
- [Triggers](#triggers)
- [Indexes](#indexes)
- [Migrations](#migrations)
- [The database version, and backups](#the-database-version-and-backups)
- [What a new database holds](#what-a-new-database-holds)
- [Bundled content](#bundled-content)

## How the tables are linked

Seven foreign keys cascade deletes along these paths.

```text
characters -> chats -> messages -> message_swipes
              chats -> reply_generations
              chats -> chat_scene_versions
personas -> persona_versions -> chat_scene_versions
```

Two more foreign keys set a column to `NULL` when what it names is deleted,
and the chat survives:

- `chats.persona_id`, when its version is deleted. If another version
  survives, the delete route switches those chats to the oldest sibling first.
- `chats.active_lorebook_id`, when its lorebook is deleted.

Two foreign keys refuse the delete: `app_state.active_connection_id` and
`app_state.summary_connection_id`. A connection in use cannot be deleted.

One settings row names a row by its id: `active_system_prompt` (a
`system_prompts.id`). A setting cannot hold a foreign key, so a
[trigger](#triggers) sets it to `''` when that row is deleted.

The remaining links are historical on purpose: they must keep the id after
what it named is gone. SQLite does not know about these.

| Column | Points at | When the target is deleted |
|---|---|---|
| `reply_generations.sent_id`, `reply_generations.swipe_of` | `messages.id` | The generation keeps the historical id. |
| `reply_generations.saved_id` | `messages.id` or `message_swipes.id` | The generation keeps the historical id. |
| `messages.persona_id` | `persona_versions.id` | Keeps the historical id. Before deleting a version or a whole persona, Nanook copies its name to `messages.persona_name` so history and exports still name the speaker. |
| `chats.parent_chat_id` | `chats.id` | Never cleared. With the parent chat gone, the fork is an ordinary chat with no branch pill. |
| `chats.parent_msg_id`, `chats.fork_msg_id` | `messages.id` | Never cleared. With the message gone, the branch pill has no place to land, so switching branches opens that chat at its newest message. |
| `chats.summary_up_to_msg_id` | `messages.id` | Never cleared. It is a high-water mark: the summary covers every message up to this id, whether or not that message still exists. |
| `start_msg_id`, `end_msg_id` inside `chats.summary_json` | `messages.id` | Inside JSON, so no database rule reaches them. A fork maps them onto its copies, and an edit or delete inside a summarized range drops the entries from there on. |

Ids are never reused, so an id whose target is gone cannot point at something
else.

## Tables

The tables fall into three groups:

- **Story:** `characters`, `chats`, `messages`, `message_swipes`, `personas`,
  `persona_versions`, `chat_scene_versions`, `lorebooks`.
- **Configuration:** `settings`, `connections`, `app_state`, `system_prompts`.
- **Bookkeeping:** `reply_generations`, `schema_migrations`.

In the **Default** column, "none" means the column has no `DEFAULT` clause.

The tables follow these conventions, which the database enforces:

- A yes-or-no column is `INTEGER NOT NULL` with `CHECK (x IN (0, 1))`.
- A column with a fixed set of values, such as a status, has a `CHECK` naming them.
- A text column is `NOT NULL DEFAULT ''`, unless `NULL` means something of its
  own, such as "no picture" in `personas.avatar_path`.
- A column that names a row of another table is a foreign key with an index,
  unless it is in the historical list [above](#how-the-tables-are-linked). The
  two in `app_state` have no index, since that table holds one row.
- A name that the app treats as unique is `UNIQUE` in the database.
- Times are UTC text, to the second, from `CURRENT_TIMESTAMP`. The one
  exception is `chats.opened_at`, which keeps milliseconds because it decides
  which of two chats opened in the same second is newer.

### `characters`

An index, not the card. The card itself is base64 V2 JSON inside a `chara` tEXt
chunk in `data/characters/*.png`, read back through `card_store` at request
time.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `filename` | TEXT | none | PNG filename under `data/characters/`. NOT NULL, UNIQUE. |
| `crc` | TEXT | none | CRC32 hex of the file, so a rename on disk is recognized as the same card. |
| `missing` | INTEGER | `0` | `1` once the file is gone from disk. NOT NULL, `CHECK (missing IN (0, 1))`. |
| `pinned_at` | DATETIME | `NULL` | Pin time, `NULL` when unpinned. Pinned characters list first; the sidebar sorts both groups by name. |
| `archived` | INTEGER | `0` | `1` while archived: the character is listed in the sidebar's folded Archived section. Archiving clears `pinned_at`. NOT NULL, `CHECK (archived IN (0, 1))`. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | First registration. |

```sql
CREATE TABLE characters (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    filename   TEXT     NOT NULL UNIQUE,
    crc        TEXT     NOT NULL,
    missing    INTEGER  NOT NULL DEFAULT 0 CHECK (missing IN (0, 1)),
    pinned_at  DATETIME DEFAULT NULL,
    archived   INTEGER  NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
```

### `chats`

One chat belongs to one character, and carries the per-chat memory state:
Author's Note, lorebook selection, and everything Auto Summaries needs to
resume.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `character_id` | INTEGER | none | NOT NULL. FK → `characters.id`, ON DELETE CASCADE. |
| `name` | TEXT | none | Named for its local creation time, `YYYY-MM-DD:HH-MM-SS`, until renamed. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |
| `updated_at` | DATETIME | `CURRENT_TIMESTAMP` | Last activity; drives sidebar ordering. |
| `active_lorebook_id` | INTEGER | `NULL` | Standalone lorebook chosen for this chat. FK → `lorebooks.id`, ON DELETE SET NULL. |
| `active_lorebook_embedded` | INTEGER | `0` | `1` when the card's own embedded lorebook is the one in use. A table `CHECK` refuses a row with this at `1` and `active_lorebook_id` set: one lorebook is in use at a time. |
| `author_note` | TEXT | `''` | Injected by the prompt builder for this chat only. |
| `summary_enabled` | INTEGER | `0` | `1` while Auto Summaries is on for this chat. |
| `summary_json` | TEXT | `''` | `{"lines": [{"text": …, "start_msg_id": …, "end_msg_id": …}]}`, oldest first. One entry per summarized batch. |
| `summary_up_to_msg_id` | INTEGER | `NULL` | Highest message id already folded in. No declared FK. |
| `summary_status` | TEXT | `'idle'` | `idle`, `running`, or `error`, and a `CHECK` refuses any other. |
| `summary_status_detail` | TEXT | `''` | Progress or error text shown in the memory panel. |
| `persona_id` | INTEGER | `NULL` | Speaking version. FK → `persona_versions.id`, ON DELETE SET NULL. |
| `parent_chat_id` | INTEGER | `NULL` | For a fork, the chat it was cut from; `NULL` for any other chat. No declared FK. A fork made at the message this chat was itself cut at names that chat's parent instead, so branches that meet at one message share a parent and a `parent_msg_id`. |
| `parent_msg_id` | INTEGER | `NULL` | The message in the parent the fork was cut at. No declared FK. |
| `fork_msg_id` | INTEGER | `NULL` | This chat's own copy of that message: where its branch pill sits, and where the other branches land when switching to it. No declared FK. |
| `opened_at` | DATETIME | `NULL` | Last time this chat was on screen, on any device. On load Nanook resumes the chat whose `opened_at` or `updated_at` is newest, and switching to a character does the same among its chats; `NULL` until first opened. |

```sql
CREATE TABLE chats (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id             INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    name                     TEXT    NOT NULL,
    created_at               DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at               DATETIME DEFAULT CURRENT_TIMESTAMP,
    active_lorebook_id       INTEGER DEFAULT NULL REFERENCES lorebooks(id) ON DELETE SET NULL,
    active_lorebook_embedded INTEGER NOT NULL DEFAULT 0 CHECK (active_lorebook_embedded IN (0, 1)),
    author_note              TEXT    NOT NULL DEFAULT '',
    summary_enabled          INTEGER NOT NULL DEFAULT 0 CHECK (summary_enabled IN (0, 1)),
    summary_json             TEXT    NOT NULL DEFAULT '',
    summary_up_to_msg_id     INTEGER DEFAULT NULL,
    summary_status           TEXT    NOT NULL DEFAULT 'idle'
                             CHECK (summary_status IN ('idle', 'running', 'error')),
    summary_status_detail    TEXT    NOT NULL DEFAULT '',
    persona_id               INTEGER DEFAULT NULL REFERENCES persona_versions(id) ON DELETE SET NULL,
    parent_chat_id           INTEGER DEFAULT NULL,
    parent_msg_id            INTEGER DEFAULT NULL,
    fork_msg_id              INTEGER DEFAULT NULL,
    opened_at                DATETIME DEFAULT NULL,
    -- The card's own lorebook and a standalone one are never both in use.
    CHECK (active_lorebook_id IS NULL OR active_lorebook_embedded = 0)
)
```

### `messages`

The transcript, without its text: a message's text is in its swipes. `role` is
constrained at the database level, so a typo cannot invent a third speaker.
To read messages with their text, use the [`message_texts`](#views) view.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `chat_id` | INTEGER | none | NOT NULL. FK → `chats.id`, ON DELETE CASCADE. |
| `role` | TEXT | none | `CHECK (role IN ('user', 'character'))`. |
| `persona_id` | INTEGER | `NULL` | Historical version id of the speaker. No declared FK. |
| `persona_name` | TEXT | `NULL` | That persona's name, filled in when the persona is deleted. NULL while it exists, and its current name is shown. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |

```sql
CREATE TABLE messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role         TEXT    NOT NULL CHECK (role IN ('user', 'character')),
    persona_id   INTEGER DEFAULT NULL,
    persona_name TEXT    DEFAULT NULL,
    created_at   DATETIME DEFAULT CURRENT_TIMESTAMP
)
```

### `message_swipes`

The text of a message, in one or more takes. Every message has at least one,
and exactly one is on show, marked `selected`. A new message starts with one
swipe on show. A new swipe, from Regenerate or Add swipe, goes on show, and
paging through swipes moves the mark. Deleting the message takes its swipes
with it.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `message_id` | INTEGER | none | NOT NULL. FK → `messages.id`, ON DELETE CASCADE. |
| `content` | TEXT | none | The take's text. |
| `selected` | INTEGER | `0` | `1` on the swipe on show, `0` on the others. `CHECK (selected IN (0, 1))`, and the unique index `idx_selected_swipe` refuses a second `1` for one message. It is a mark rather than an id on the message because two swipes can hold the same text. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation; also the swipe order. |
| `edited_at` | DATETIME | `NULL` | When an edit last changed this variant's text, `NULL` if none has. Saving the same text or picking a swipe leaves it alone. Shown as the message's (edited) label, and a fork copies it. |
| `output_tokens` | INTEGER | `NULL` | How many tokens the model wrote for this variant, its thinking included, as its API reported them. `NULL` for your own messages, greetings, imports, a reply stopped before the end, a provider that reports no count, and a variant an edit has rewritten. A fork copies it. |

```sql
CREATE TABLE message_swipes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id    INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    content       TEXT    NOT NULL,
    selected      INTEGER NOT NULL DEFAULT 0 CHECK (selected IN (0, 1)),
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
    edited_at     DATETIME DEFAULT NULL,
    output_tokens INTEGER DEFAULT NULL
)
```

### `personas`

One row holds the name and picture that all versions share. Each persona
starts with one row in `persona_versions`. A persona's id is independent
of its versions' ids.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. The API calls this `family_id`. |
| `name` | TEXT | none | NOT NULL. Substituted for `{{user}}`. |
| `avatar_path` | TEXT | `NULL` | Shared filename under `data/personas/`. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |
| `updated_at` | DATETIME | `CURRENT_TIMESTAMP` | Last name or picture edit. |

```sql
CREATE TABLE personas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    avatar_path TEXT DEFAULT NULL,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
)
```

### `persona_versions`

A chat selects a version. The read-only `persona_profiles` view joins each
version to its persona for the picker, message history, exports and summaries.
The API keeps the version's `id` as the speaker id. `DELETE /api/personas/<id>`
removes one version. `DELETE /api/persona-families/<family_id>` removes the
whole persona, including its versions and picture, in one request.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `persona_id` | INTEGER | none | NOT NULL. FK → `personas.id`, ON DELETE CASCADE. |
| `version_name` | TEXT | `''` | Unique per persona under SQLite NOCASE. Adding a second version labels an unnamed first version with its tagline, falling back to `Original`. |
| `tagline` | TEXT | `''` | Optional sidebar text for a standalone persona. Existing taglines survive an upgrade. NOT NULL. |
| `description` | TEXT | `''` | Sent to the model when this version is in the chat. NOT NULL. |
| `is_default` | INTEGER | `0` | At most one version has `1`. Deleting it moves the default to the oldest remaining sibling. The default persona cannot be deleted. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |
| `updated_at` | DATETIME | `CURRENT_TIMESTAMP` | Last version edit. The view returns the later of this and the shared persona's timestamp. |

```sql
CREATE TABLE persona_versions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id   INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    version_name TEXT    NOT NULL DEFAULT '' COLLATE NOCASE,
    tagline      TEXT    NOT NULL DEFAULT '',
    description  TEXT    NOT NULL DEFAULT '',
    is_default   INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (persona_id, version_name)
)
```

### `chat_scene_versions`

Each row adds a participant alongside the speaker in `chats.persona_id`.
The chat update route keeps one version per persona across both tables.
The API returns the other participants' version ids in position order as
`scene_persona_ids`. A fork copies these memberships. Deleting one version
removes its memberships by cascade. Only chats where it was the speaker
switch to the oldest remaining version of that persona.

| Column | Type | Default | Notes |
|---|---|---|---|
| `chat_id` | INTEGER | none | FK → `chats.id`, ON DELETE CASCADE. Part of the primary key. |
| `version_id` | INTEGER | none | FK → `persona_versions.id`, ON DELETE CASCADE. Part of the primary key. |
| `position` | INTEGER | none | Order in the saved list. |

```sql
CREATE TABLE chat_scene_versions (
    chat_id    INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    version_id INTEGER NOT NULL REFERENCES persona_versions(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    PRIMARY KEY (chat_id, version_id)
)
```

### `lorebooks`

A whole book (entries, keys and scan settings) serialized into one column, in
the format character cards embed theirs in.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `name` | TEXT | none | NOT NULL. Shown in the picker. |
| `book` | TEXT | `'{}'` | The book itself as JSON: entries, keys, insertion order, scan depth. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |
| `updated_at` | DATETIME | `CURRENT_TIMESTAMP` | Last edit. |

```sql
CREATE TABLE lorebooks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    book        TEXT    NOT NULL DEFAULT '{}',
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
)
```

### `settings`

One row per setting, values always TEXT: `'1'` and `'0'` stand in for booleans.
What is on the API page is not here but in [`connections`](#connections), though
`/api/settings` reads and writes both. With `NANOOK_PASSWORD` set, `secret_key` holds the random half of the
sign-in cookie's signing key: created on the first start with a password, never
sent by any route, left out of backups, and kept by a restore.

| Column | Type | Default | Notes |
|---|---|---|---|
| `key` | TEXT | none | Primary key. |
| `value` | TEXT | none | NOT NULL. Everything is a string, including numbers and flags. |

```sql
CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

### `connections`

One row per connection, and the only copy of it: everything on the API page.
A row with a name is a preset. Two rows can have none: the connection in use,
until it is saved as a preset, and the summarizer's own, always.
[`app_state`](#app_state) says which row is in use.

`PUT /api/settings` changes the row in use, so a change is saved in one
request and reaches the preset at the same time. Picking a preset changes only
`app_state`. If the connection it replaces has no name, that row is deleted.
Deleting the preset in use clears its name and keeps the row, so chats keep
working.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `name` | TEXT | `NULL` | The preset's name, UNIQUE. `NULL` when the connection is not a preset. A clash is a 409, not a second row. |
| `api_endpoint` | TEXT | `''` | Base URL, normally ending `/v1`. For the summarizer, `''` means the endpoint in use. |
| `api_key` | TEXT | `''` | Stored plain; masked in every response. |
| `api_model` | TEXT | `''` | Model identifier sent with the request. For the summarizer, `''` means the model in use. |
| `context_max_tokens` | TEXT | `'32768'` | History budget. Not used on the summarizer's row. |
| `settings_json` | TEXT | `'{}'` | Every `sampler_*` value, the active-sampler selection, and extra request params, by their names in `/api/settings`. A key that was never set is absent, and the page shows its default. Not used on the summarizer's row. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation; also the dropdown order. |

```sql
CREATE TABLE connections (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT DEFAULT NULL UNIQUE,
    api_endpoint       TEXT NOT NULL DEFAULT '',
    api_key            TEXT NOT NULL DEFAULT '',
    api_model          TEXT NOT NULL DEFAULT '',
    context_max_tokens TEXT NOT NULL DEFAULT '32768',
    settings_json      TEXT NOT NULL DEFAULT '{}',
    created_at         DATETIME DEFAULT CURRENT_TIMESTAMP
)
```

### `app_state`

One row, which names the two connections in use. Both columns are foreign keys
without `ON DELETE`, so SQLite refuses to delete a connection that is in use.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, `CHECK (id = 1)`, so there is never a second row. |
| `active_connection_id` | INTEGER | none | NOT NULL. The `connections` row that chats use. |
| `summary_connection_id` | INTEGER | none | NOT NULL. The `connections` row with the summarizer's own endpoint, key and model. It does not change with the preset. |

```sql
CREATE TABLE app_state (
    id                    INTEGER PRIMARY KEY CHECK (id = 1),
    active_connection_id  INTEGER NOT NULL REFERENCES connections(id),
    summary_connection_id INTEGER NOT NULL REFERENCES connections(id)
)
```

### `system_prompts`

Each prompt is a pair of plain text: `content` is the System prompt, sent in
front of the chat, and `post_history_content` the Post-History prompt, sent
after it. Nanook owns the layout around them and `type` picks which one, so neither holds tags or
placeholders for the card, the persona or the memory. Bundled prompts are
restored from `nanook/bundled/prompts/` on every start, so a deleted one comes back,
and the filename is the name. A name that ends in ` v` and a number, such as
`NanoBear v4.0`, carries its version; there is no other version field.

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | INTEGER | none | Primary key, autoincrement. |
| `name` | TEXT | none | NOT NULL, unique through the index `idx_system_prompt_name`, since the seeder knows a bundled prompt by its name. The routes answer a clash with 409 before the database would refuse it. A trailing ` v<major>.<minor>`, digits only, is the version, which the picker shows as a pill and the list sorts by, numerically. |
| `content` | TEXT | `''` | The System prompt, as typed. Sent inside `<system_instructions>`, ahead of the character, persona, lore and memory Nanook places after it. |
| `post_history_content` | TEXT | `''` | The Post-History prompt, as typed. Sent after the history inside `<post_history_instructions>`; travels with its partner through import/export. |
| `created_at` | DATETIME | `CURRENT_TIMESTAMP` | Creation. |
| `updated_at` | DATETIME | `CURRENT_TIMESTAMP` | Last edit. |
| `type` | TEXT | `'roleplay'` | `roleplay` sends the persona in a `<user>` tag of its own. `story` lists it with the character inside `<characters>`. Travels through import/export; a file without one is `roleplay`. |

```sql
CREATE TABLE system_prompts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    post_history_content TEXT NOT NULL DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    type TEXT NOT NULL DEFAULT 'roleplay' CHECK (type IN ('roleplay', 'story'))
)
```

### `reply_generations`

One row per accepted generation. Its 32-character hexadecimal `id` lets a page
rejoin a reply or repeat a submission without starting another model request.
The row and the user turn (`sent_id`, if present) are saved together. For a new
reply, `saved_id` records the message id. For a new swipe, `swipe_of` names the
existing message and `saved_id` records the swipe id. It stays NULL if no text
was saved.

The reply and its final status commit together. The status starts as `running`
and ends as `completed`, `empty`, `stopped` or `failed`, and a `CHECK` refuses
any value but those and `interrupted`. Startup changes
leftover `running` rows to `interrupted`. Opening a chat sets `notified` to 1
when it reports the latest failure or interruption. The table holds no prompt,
reply text or provider error text. Deleting a chat removes its generation rows.

```sql
CREATE TABLE reply_generations (
    id       TEXT    PRIMARY KEY NOT NULL,
    chat_id  INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    sent_id  INTEGER DEFAULT NULL,
    swipe_of INTEGER DEFAULT NULL,
    saved_id INTEGER DEFAULT NULL,
    status   TEXT    NOT NULL DEFAULT 'running'
             CHECK (status IN ('running', 'completed', 'empty', 'stopped', 'failed', 'interrupted')),
    notified INTEGER NOT NULL DEFAULT 0 CHECK (notified IN (0, 1))
)
```

### `schema_migrations`

What this database has already had done to it. A recorded version whose name no
longer matches the registry is a hard error at startup, not a warning.

| Column | Type | Default | Notes |
|---|---|---|---|
| `version` | INTEGER | none | Primary key. Must be unique and increasing across the registry. |
| `name` | TEXT | none | NOT NULL, UNIQUE. Stable forever once shipped. |
| `applied_at` | DATETIME | `CURRENT_TIMESTAMP` | NOT NULL. Written after the migration succeeds. |

```sql
CREATE TABLE schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
)
```

## Views

Two read-only views join tables for the code that reads them.

| View | Gives |
|---|---|
| `message_texts` | Each message with the text of its swipe on show, as `content`. Everything that reads a chat without its swipes reads it: the chat route, the export, Auto Summaries and the summary rewind on an edit. |
| `persona_profiles` | Each persona version with its persona's name and picture. See [`persona_versions`](#persona_versions). |

```sql
CREATE VIEW message_texts AS
    SELECT m.id, m.chat_id, m.role, s.content, m.persona_id, m.persona_name, m.created_at
    FROM messages m JOIN message_swipes s ON s.message_id = m.id AND s.selected = 1
```

## Triggers

One settings row holds the id of a row in another table. A setting cannot be a
foreign key, so a trigger does what `ON DELETE SET NULL` would: deleting the
row sets the setting to `''`, and the page picks a default on its next load.

| Trigger | When | Does |
|---|---|---|
| `forget_deleted_prompt` | A row of `system_prompts` is deleted | Sets `active_system_prompt` to `''` if it named that row. |

```sql
CREATE TRIGGER forget_deleted_prompt AFTER DELETE ON system_prompts
BEGIN
    UPDATE settings SET value = '' WHERE key = 'active_system_prompt' AND value = CAST(old.id AS TEXT);
END
```

## Indexes

The ten explicit indexes are listed below. They are made after the migrations
on every start (`INDEXES` in `nanook/schema.py`), because a table a migration
rebuilds loses its indexes. SQLite also indexes unique constraints and composite primary keys.

| Index | On | Used for |
|---|---|---|
| `idx_chats_character_created` | `chats(character_id, created_at, id)` | Listing one character's chats in order. |
| `idx_chats_lorebook` | `chats(active_lorebook_id)` | Finding the chats to clear when a lorebook is deleted. |
| `idx_chats_persona` | `chats(persona_id)` | Finding the chats to move when a persona version is deleted. |
| `idx_messages_chat_id` | `messages(chat_id, id)` | Reading a transcript, and finding its tail. |
| `idx_message_swipes_message` | `message_swipes(message_id, id)` | Collecting one message's variants. |
| `idx_selected_swipe` | `message_swipes(message_id) WHERE selected = 1` | Unique. Prevents two swipes on show for one message, and finds the one on show. |
| `idx_reply_chat` | `reply_generations(chat_id)` | Finding the latest generation for a chat. |
| `idx_default_persona_version` | `persona_versions(is_default) WHERE is_default = 1` | Unique. Prevents two default versions. |
| `idx_scene_version` | `chat_scene_versions(version_id)` | Finding the scenes to leave when a persona version is deleted. |
| `idx_system_prompt_name` | `system_prompts(name)` | Unique. Prevents two prompts with one name. |

## Migrations

A new database is created with the tables of version 23, which is the baseline,
and `schema_migrations` records it as one row named `baseline`. The migrations
in the registry in `nanook/schema.py` then run on it like on any other database,
so a new database and an upgraded one end up with the same tables.
The next migration is number 30.

| Version | Name | What it does |
|---|---|---|
| 24 | `split_persona_versions` | Each existing persona keeps its id and gains one version with that same id. Live scene memberships move from JSON to `chat_scene_versions`. |
| 25 | `track_replies` | Adds `reply_generations` and its chat index. Existing messages stay unchanged. |
| 26 | `text_only_in_swipes` | Moves each message's text into its swipes alone: adds `message_swipes.selected` and marks the swipe `messages.selected_swipe_id` named, or the first where it named none of that message's own, then drops `messages.content` and `messages.selected_swipe_id`. A message with no swipe first gets one holding its text. Adds the `message_texts` view. |
| 27 | `enforce_links` | Rebuilds `characters`, `persona_versions`, `chats` and `reply_generations` with the foreign keys and `CHECK`s above, adds the `forget_deleted_prompt` trigger and the indexes `idx_chats_lorebook`, `idx_chats_persona`, `idx_scene_version` and `idx_system_prompt_name`. First it repairs rows those rules would refuse: a `NULL` in `characters.missing` or in a version's `tagline` or `description` becomes `0` or `''`, a chat's lorebook id is cleared when its lorebook is gone or the card's own book is in use, and a prompt that shares its name with an older one gets ` (<id>)` added to its name. |
| 28 | `one_copy_per_connection` | Turns `api_presets` into `connections`, ids kept, and adds `app_state`. The connection in use moves out of `settings` into the preset it was also saved in, or into a row without a name when no preset was picked. Where the two copies differ, the one in `settings` wins, because Nanook was using it. The summarizer's endpoint, key and model move into a row of their own. A preset that lacks a sampler value takes the one in use. The moved rows are deleted from `settings`. |
| 29 | `prompt_types` | Adds `system_prompts.type`. Presets named `NanoBear Story`, in any version, become `story`. Every other preset becomes `roleplay`, which is how all of them were sent before. |

Pending migrations run once, in order, inside `init_db()`'s startup transaction. An entry that has
shipped is never renumbered, renamed or reordered, and what it does never changes. Each one holds its
own copy of the tables it makes, so a later change to a table cannot reach back into it.

SQLite cannot add a column constraint or a foreign key to a table it already
has, so a migration that needs one rebuilds the table with `_rebuild()` in
`nanook/schema.py`: it renames the table away, creates it again from the
definition written in that migration, copies the rows across with their ids,
and drops the old one. That is SQLite's own procedure, and it needs foreign keys
off: with them on, dropping the old table would delete every row that points
at it. So `init_db()` turns foreign keys off for its startup transaction, and
after any migration has run it checks them with `PRAGMA foreign_key_check`
before committing. A broken link stops the start and changes nothing. Every
other connection keeps foreign keys on. Nanook refuses to start when
a version recorded in `schema_migrations` has a name that no longer matches
the registry, or when the registry holds a version that is not above the
baseline.

The baseline is the database of Nanook v1.0.0, the first release. Nanook does not
open one below version 23. The migrations that led up to the baseline were
removed, so nothing in this build can upgrade one. On such a database Nanook
stops at start, changes nothing, and names v1.2.2, the last release that has
migrations 22 and 23. A database that was upgraded through the removed
migrations still holds their rows in `schema_migrations`, where a new database
holds the one `baseline` row. That makes no difference to Nanook.

## The database version, and backups

There is no separate version number. The highest entry in the migration
registry is the schema this build understands, or the baseline while the
registry is empty. The highest row in a database's `schema_migrations` table
is the schema that database is at. Both are currently 29.

Two other numbers are not the database version: the `version` in
`pyproject.toml` is the release number, and the version on the About page
is that release number, followed by the Git commit on a build that is not
the release itself.

A backup carries the database version. `GET /api/backup` zips the data
directory with a `nanook-backup.json` file that names it.
`POST /api/backup/restore` compares that number with the registry:

| The backup's version is | What restore does |
|---|---|
| Below 23 | Refuses with 409, because nothing in this build upgrades it. |
| Lower, and 23 or above | Restores it, then `init_db()` migrates it up. |
| Equal | Restores it as it is. |
| Higher | Refuses with 409, because that backup has migrations this build does not know. |

When Nanook starts and finds an existing database that is behind the registry,
it first copies it to `nanook_chat.before-update.db` in the same folder, through
SQLite's backup API. Migrations only go up, so that copy is the database as
the previous build left it. One copy is kept: the next start that migrates
replaces it. The copy is left out of backups and out of the storage total in
Settings → General.

Before v2.0.0 Nanook was called Cozy, and the database was `cozy_chat.db`. When
`nanook_chat.db` does not exist, a start renames `cozy_chat.db`, its `-wal` and
`-shm` files and its before-update copy. This is not a migration, because
nothing inside the database changes. A backup made by Cozy holds
`cozy-backup.json` and `cozy_chat.db`, and restore accepts it.

A backup has to cover both places data is kept: this database, and the PNG
files in `data/characters/` that hold the card data. The `thumbs/` cache is
rebuilt on demand, so a backup leaves it out.

For the user's side of backup and restore, see
[Back up and restore](6-running-nanook.md#back-up-and-restore).

## What a new database holds

**Settings.** These are the rows in `settings` after the first start of a
fresh install, in the order they are written:

| Key | Value |
|---|---|
| `show_context_token_meter` | `'0'` |
| `use_character_prompts` | `'0'` |
| `summary_cap_pct` | `'10'` |
| `default_characters_seeded` | `'1'` |
| `setup_pending` | `'1'` |
| `active_system_prompt` | `'2'` |

- `default_characters_seeded` is `'1'` here because the character seeder has
  already run. It is set whether or not anything was inserted, and it is never
  reset. That is why a bundled character you delete stays deleted.
- `setup_pending` is `'1'` only on a fresh install, which makes the page open
  on the first-run setup. Finishing or skipping the setup writes `'0'`, and
  nothing sets it back. A database that had no row for it, from before the
  setup existed, gets `'0'`.
- `active_system_prompt` is the `id` of the selected row in `system_prompts`.
  On a fresh install that is the bundled **NanoBear**.
- With `NANOOK_PASSWORD` set there is one more row, `secret_key`. See
  [`settings`](#settings).

**Two connections.** Both are empty and have no name. `app_state` names the
first as the one in use and the second as the summarizer's.

**One persona.** The shared name is "User". Its one version has the tagline
"Change me!" and `is_default = 1`.

**Auto Summaries are off.** `chats.summary_enabled` is `0` for every new chat
until the user turns Auto Summary on for that chat.

## Bundled content

Two kinds of content ship with the repository and are copied into the user's
data at startup, each by its own seeder:

| Content | Source | Bookkeeping |
|---------|--------|-------------|
| Character cards | `nanook/bundled/characters/` | `default_characters_seeded` |
| Prompt presets | `nanook/bundled/prompts/` | none: restored every start |

The flag flips to `1` whether or not anything was inserted, and is never
reset, so deleting a bundled character keeps it deleted. A name already taken
is skipped rather than duplicated.

`default_characters_seeded` starts at `0` only on a fresh install; an upgraded
install starts at `1`, so an existing library is never seeded.

### Prompt presets are restored on every start

Prompts are the exception to all of the above. `seed_default_prompts()` keeps no
bookkeeping and is deliberately not once-only: on every start it inserts any
bundled preset whose name is missing from `system_prompts`.
The directory, not the database, is the source of truth for which presets exist.

- Dropping a JSON file into `nanook/bundled/prompts/` makes it appear on the next
  start, on new and existing installs alike.
- Deleting a preset in Settings removes it until the next start, then it is
  back. Removing one for good means deleting its file. Under Docker, that
  means rebuilding the image, since only `data/` is mounted.
- A name already present is skipped, never overwritten, so edits to a bundled
  preset survive a restart. Renaming one does not: the original name is
  missing again, so the bundled copy returns beside the renamed row.
- A file that fails to parse is logged and skipped; the next start retries it.

A bundled file holds only `content`, `post_history_content` and, for a story
preset, `"type": "story"`. The preset's
name is the **filename** minus `.json`, version included: `NanoBear v4.0.json`
seeds as `NanoBear v4.0`. An imported file is named the same way.

So a revision ships as a **new file named for the new version**, with the old
file deleted: an install holding `NanoBear v4.0` gains `NanoBear v4.1` beside
it, and the older row is left untouched. Editing a file without renaming it
changes nothing on an install that already has that name.

On a fresh install the bundle also picks the starting selection: seeding sets
`active_system_prompt` to the **standard NanoBear carrying the greatest
version** in its name, which is how a newer house version takes over:
shipping `NanoBear v4.1.json` is the whole change. "Standard" is
`STANDARD_NANOBEAR_RE` in `nanook/defaults.py`: `NanoBear` with nothing after it
but a version, so a variant with another word, such as `NanoBear Story`, never
claims the default whatever version it carries. With no standard name in the bundle at all the
pick falls back to the last preset seeded. An install that already has prompts
keeps its own selection, so this only ever applies once.

Versions compare as numbers, not text, so `v2.10` ranks above `v2.2`.

Seeded characters become ordinary cards on disk. The `characters` index picks
them up on the next listing request, and deleting one deletes it for good.

---

Back to the [list of all guides](../README.md#documentation).
