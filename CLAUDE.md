# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) and any other agent harness when working with code in this repository.

## Git workflow

The repository is **public and has users**, and `main` is what they run, so **`main` always
matches the most recent release**. All work happens on `dev`. The user reviews changes on `dev`
after they land rather than before, so the verification below is what keeps `dev` ready to release.

**Work on `dev`.** A fresh checkout starts on `main`, so begin with
`git fetch origin dev && git checkout -B dev origin/dev`. `dev` is the one working branch for the
app: no feature branches or PRs. The only other branch is the website's `gh-pages` (below).

**Commit and push finished work to `dev` without waiting to be asked.** When a task is done and
verified, commit it to `dev` and push (`git push origin HEAD:dev`). Then report what changed, how it
was verified, and the commit hashes, so the user can review or revert it. Only include files
belonging to the task — leave unrelated pre-existing changes and stray untracked files alone. Don't
commit work that is half done or has failing tests.

**A change of design direction is shown before it is built.** Where a request leaves the look or
the behaviour open (a restyle, a new layout, a choice between ways a thing could work), mock the
options, show them as pictures and let the user pick, then build the pick. A bug fix, or a design
the user has already described, goes straight to `dev` as above.

**Nothing that changes code reaches `main` except a release, and a release is the user's call.**
The release number is `version` in [pyproject.toml](pyproject.toml), and the user picks it.
Versions follow Semantic Versioning (`MAJOR.MINOR.PATCH`), starting at `1.0.0`. A release is:

1. One commit on `dev` that sets the new `version`, with `uv lock` run so `uv.lock` carries the
   same number. Push `dev`.
2. A merge commit that brings `dev` into `main`:
   `git fetch origin && git checkout -B main origin/main && git merge --no-ff origin/dev -m "Release v<version>" && git push origin main`.
   A merge rather than a fast-forward, because `main` can hold docs commits that `dev` lacks under
   their own hashes (below), and Git refuses to fast-forward over those.
3. No tag or release made by hand. The push changes the version on `main`, which makes
   [release.yml](.github/workflows/release.yml) tag the merge commit `v<version>` and publish its
   GitHub release. The workflow fails on a version that isn't Semantic Versioning or was released
   already, and publishes one with a prerelease part, such as `2.0.0-rc.1`, marked as a prerelease.
   Nothing else bumps the version.
4. The release notes, which are written by hand. The workflow asks GitHub to generate them from
   merged pull requests, and this repository has none to build them from. Once the release exists,
   put the notes on it (`gh release edit v<version> --notes-file <file>`): what changed for a user
   since the last release, then how to update and what the update does to their data, such as a
   database migration or a new bundled preset. The
   [v1.0.0 release](https://github.com/cavecomputing/nanook/releases/tag/v1.0.0) is the pattern.
   Report the release's link with the rest.

**Docs are the one exception.** A commit that changes only text for readers, such as
[README.md](README.md), [docs/](docs/) or this file, may also go to `main` between releases, as long
as it is true of the release `main` holds: documentation of something only `dev` has waits for the
release. Commit it on `dev` first as usual, then copy it onto `main` with
`git checkout -B main origin/main && git cherry-pick <hash> && git push origin main`, and report both
hashes. Such a commit has to touch nothing but those files, so split a change that also touches code.
A code fix that can't wait for a release still lands on `dev` first; ask the user before it reaches
`main`, because it means a release.

**The website is a branch of its own.** <https://cavecomputing.github.io/nanook/> is served by GitHub
Pages from the root of `gh-pages`, an orphan branch: it shares no history with `dev` and is never
merged with it. Change it from a worktree of its own
(`git fetch origin gh-pages:gh-pages && git worktree add ../nanook-site gh-pages`), add files by name,
commit, and `git push origin gh-pages`. A push is live at once, so the website follows the docs
rule: it says and shows only what the release on `main` has.

**One commit, one concern.** A commit has to be reviewable on its own and safe to revert on its own,
so split unrelated work rather than bundling it: a bug fix and a docs correction that happened to
land in the same session are two commits. Size is not the test — a change that genuinely touches
twenty files is still one commit if it is one concern. Say in the message what broke and why the fix
works, not just what you typed.

[AGENTS.md](AGENTS.md) is a short pointer telling other agents to read this file, not a copy of it.
This file is the single source of truth: **edit it directly and leave AGENTS.md alone** unless the
arrangement itself changes.

## The old name

Nanook was called Cozy before v2.0.0. "Cozy" stays in the places below and nowhere else.

- **The Docker service `cozypub`.** Under a new name Docker leaves the old container running, and it
  holds the port.
- **What an install or a browser may still hold from before v2.0.0:** `adopt_cozy_database()` and
  `COZY_BACKUP_MANIFEST` for the database and backups, the check on `COZY_` variables in
  [nanook/shared.py](nanook/shared.py), `RENAMED_THEMES` and `X-Cozy-Build` in [app.py](app.py), and
  the first lines of the head script in [templates/index.html](templates/index.html).

## Least code that does the job

Aim for the smallest diff that completes the task in full. This is a vanilla-JS, no-build,
single-process app, and it stays approachable only while changes stay small.

- Prefer editing existing code over adding new code, and a few lines at the right call site over a
  new helper, module or class. Add a file only when something forces it — the node-importable rule
  is the usual reason (see Testing gotchas).
- Reuse what is already here: `get_db()`, `card_store`, the existing CSS variables, an existing
  `settings` row. A second implementation of something the repo already does is the most expensive
  kind of code.
- **No new dependency without asking first.**
- Leave out what nothing needs yet: config knobs, feature flags, an abstraction with one caller,
  `try`/`except` around code that doesn't raise, re-validation of data the route already validated.
- **Change the style itself, never pile an override on top.** When a look changes, edit the rule
  that owns it in [static/css/style.css](static/css/style.css) (or, for the phone, in
  [static/css/mobile.css](static/css/mobile.css)), or give two elements one shared
  class. Don't add a later rule, a longer selector or an `!important` to beat the old one, or set
  styles from JS. A design mocked with injected override CSS gets rewritten into the real rules
  before it ships.
- Deleting code is a legitimate way to finish a task. Say so when the fix turns out to be a removal.

This governs the amount of code, not the amount of work. Deliver everything that was asked, run the
verification the change calls for, and keep the duplication this file deliberately requires — the two
acknowledgement locations.

## Naming

A name is the cheapest documentation in the file. Make it a concise nameplate for what the thing is
or does — long enough to be unambiguous where it is *used*, short enough to read at a glance.

- Prefer the specific noun to the category: `watermark`, `agedOut`, `chunk_ids` over `value`,
  `data`, `items`.
- Name a function for what it returns or does, not how it works — `focusComposer()`,
  `summariesActive()`, `enforce_cap()`.
- Don't encode the type or the scope in the name (`summaryObjDict`, `tmpList`), and don't abbreviate
  past recognition (`sm_cap_tk`).
- Follow the module you are editing — `snake_case` in Python, `camelCase` in JS — over any
  preference of your own.

Renaming existing code is its own task. Don't fold a rename into an unrelated change, where it
buries the real diff under noise.

## Writing for readers

The README, [docs/](docs/) and the help pages in the app are read by strangers, so they are written
literally and answer first.

- Open each page and each section with its answer or the one thing to do. Then the detail, then the
  edge cases.
- Say things literally: no idiom and no implied step. Name the exact button, file and value, say
  what happens next and how to tell that it worked.
- No em-dashes. Use two sentences, a comma, a colon or brackets.
- Few pages. A new subject goes into the guide it belongs to (see Things that must change together).

## Run / test

```bash
# Dev server (Flask, 127.0.0.1:5000; --host / --port to override). --debug adds
# auto-reload and the debugger; it is opt-in because users run this same command.
uv run app.py --debug

# Custom data directory (default: ./data)
NANOOK_DATA_DIR=/path/to/data uv run app.py

# Tests (use `uv run` — the bare `python`/`pytest` on PATH may not resolve the project env)
uv run pytest                                 # full suite
uv run pytest tests/test_characters.py        # one file
uv run pytest tests/test_characters.py::test_name -x   # one test, stop on fail

# Docker (run from repository root; localhost port 5000)
docker compose up --build
```

Production (Docker) runs gunicorn with the `gthread` worker class — required because `/api/llm/chat` streams SSE and the default sync worker buffers responses.

### How much verification a change needs

Match the effort to the change; a public repo makes a broken release everyone's problem, but it does
not make every edit worth a full boot-and-click cycle.

Run the tests that cover what was touched, and the full suite before every
commit. `uv run pytest` takes about a minute, so when in doubt run all of it. If a change is in a module with
node-backed tests, confirm they actually ran rather than skipped (see Testing gotchas).

**Booting the dev server is not required after every change.** Start it when the change can only be
confirmed in a browser — layout, theming, flyout and mobile behaviour, streaming, anything where the
tests can't tell you whether it looks or feels right — or when asked. For backend logic, pure
frontend helpers with test coverage, docs and comments, skip it and say so; a server that proves
nothing is just noise. Never claim a change was verified in the app when it wasn't.

**A phone change is verified by using it.** For anything in mobile.css, and for a drawer, sheet or
field that the on-screen keyboard can cover: open it at a phone-sized viewport, drive it by touch,
shrink the viewport the way the keyboard does where a field is involved, and look at it before and
after. The owner uses Nanook in Safari, on a Mac and as an app installed on an iPhone, so check in
WebKit as well as Chromium where one is available. Neither is an iPhone: say that iPhone behaviour
is untested instead of implying it was checked.

## Architecture

Single-process Flask app, vanilla-JS SPA, no build step. Read the module you are touching — what
follows is the map, plus the rules the code cannot tell you on its own.

| Module | Owns |
|---|---|
| [app.py](app.py) | Entry point, and the only Python file at the repo root — `Flask(__name__)` resolves `templates/` and `static/` beside it, and `gunicorn app:app` names it. Registers eight blueprints from [nanook/routes/](nanook/routes/) (all `/api/*`), runs `init_db()` and the seeders, then installs the sign-in guard when `NANOOK_PASSWORD` is set. |
| [nanook/auth.py](nanook/auth.py) | The optional password: sign-in page, the guard in front of every route, sign-out. |
| [nanook/shared.py](nanook/shared.py) | Paths, `get_db()`, and the small request helpers. `BASE_DIR` is the *repo root*, one level above the package — bundled content and `static/themes` hang off it. |
| [nanook/schema.py](nanook/schema.py) | `init_db()`, `BASELINE_VERSION` and the `MIGRATIONS` tuple. |
| [nanook/defaults.py](nanook/defaults.py) | The two seeders, and `plain_prompt()`, which turns an imported template from the old editor into plain text. |
| [nanook/card_store.py](nanook/card_store.py) | Character-card reads/writes — the layer routes actually call. [nanook/png_utils.py](nanook/png_utils.py) is the raw tEXt-chunk reader beneath it. |
| [nanook/thumbs.py](nanook/thumbs.py) | `/thumbs/...` WebP avatars, keyed by image content. Pure cache, safe to delete wholesale. |
| [nanook/summarizer.py](nanook/summarizer.py) | Auto Summaries logic. **Keep it free of Flask, DB and network** so any route module can import it. |
| [templates/index.html](templates/index.html) | The entire SPA. JS modules in [static/js/](static/js/), entry [main.js](static/js/main.js). |
| [static/css/](static/css/) | [style.css](static/css/style.css) is every width; [mobile.css](static/css/mobile.css) is the phone layer on top of it, loaded only by the media query on its `<link>` (the same query as `MOBILE_SHELL_QUERY` in [utils.js](static/js/utils.js)). A phone-only change goes in mobile.css and leaves desktop rules alone. |

### Data lives in two places

Character cards are **PNG files on disk** (`data/characters/*.png`) carrying a `chara` tEXt chunk of
base64 V2 JSON — the format SillyTavern reads. The SQLite `characters` table is only an index, so
card data is read back out of the PNG through [nanook/card_store.py](nanook/card_store.py) at request
time.

Everything else is in `data/nanook_chat.db`; [docs/database-schema.md](docs/database-schema.md) is the schema reference.

### Bundled content, and who owns it afterwards

Two seeders run from [app.py](app.py): characters from
[nanook/bundled/characters/](nanook/bundled/characters/) and prompts from
[nanook/bundled/prompts/](nanook/bundled/prompts/). Characters are handed over once and never looked at again;
prompts are not.

- Characters use the `default_characters_seeded` flag. It flips to `'1'` whether or not anything
  was inserted, and is **never reset**. A name already taken is skipped rather than duplicated.
  **Never re-seed on a schedule.**
- Characters seed on fresh installs only — an upgrade must not drop a card into a library the user
  curates.
- Prompts are the exception to every line above: no flag, and **restored on every start**. Anything
  in [nanook/bundled/prompts/](nanook/bundled/prompts/) missing from `system_prompts` is reinserted, so the
  directory is the source of truth and a deleted preset comes back — removing one means deleting
  its file. A preset's name is the **filename**, version included: `NanoBear v4.0.json` holds only
  `content` and `post_history_content` (and a story preset `"type": "story"`) and seeds as `NanoBear v4.0`. Import and Export follow the
  same rule (`preset_name()`), so nothing reads a name from inside a file. There is no version or
  description field. A trailing ` v<major>.<minor>` (digits only) is the version, read off
  the name by `VERSIONED_NAME_RE` in [nanook/defaults.py](nanook/defaults.py), mirrored by
  `splitVersion()` in [preset-match.js](static/js/preset-match.js): the picker shows it as a pill,
  the list sorts by it, `/prompt` picks the newest edition by it, and `version_key()` compares it
  numerically so `v2.10` outranks `v2.2`. A name is unique on its own, so shipping a revision means **a new
  file named for the new version** (delete the old one): an install holding `NanoBear v4.0` gains
  `NanoBear v4.1` beside it. An existing name is skipped, never overwritten, so user edits survive
  — and editing a file without renaming it reaches nobody who already has it. A fresh install
  activates the **standard NanoBear carrying the greatest version** (`STANDARD_NANOBEAR_RE` in
  [nanook/defaults.py](nanook/defaults.py), mirrored in [system-prompts.js](static/js/system-prompts.js)).
  A variant with another word after `NanoBear`, such as `NanoBear Story`, never wins, and with no
  standard name the default falls back to the last preset seeded. See the prompt section of [docs/database-schema.md](docs/database-schema.md).

A seeded character is ordinary user data afterwards — deleting it keeps it deleted.
A seeded prompt is a copy of a file that outranks it.

### Changing the database

`init_db()` must stay idempotent. A new database is made with the tables of v1.0.0
(`BASELINE_TABLES` in [nanook/schema.py](nanook/schema.py)) and then runs every migration, so new and
upgraded databases get their tables from the same code.

- **Every change is a migration**, a new column or table as much as a rewritten row. Append it to
  the `MIGRATIONS` tuple with the next version and a new name. Never edit `BASELINE_TABLES`.
- A shipped entry must **never be renumbered, renamed or reordered**, because `_run_migrations()`
  raises on versions that aren't unique and increasing or on a recorded name that no longer
  matches. What it does must not change either: databases that already ran it won't run it again.
- **A migration writes out the tables it makes, in full, in its own code.** Never share a table
  definition between migrations or keep the current one in a constant. `_rebuild()` copies only the
  columns the old and new table both have, so an old migration that picked up a later rename would
  drop that column's data without an error.
- **Adding a constraint or foreign key** to a table that exists means calling `_rebuild()` with the
  table's new definition. `init_db()` runs migrations with foreign keys off, because dropping the
  old table with them on deletes every row pointing at it, and checks them before it commits.
  Indexes go in `INDEXES`, made after the migrations, because a rebuilt table loses its own.
- Migrations touching stock prompts check for user edits first and skip customized rows.

Migrations start at v1.0.0, by the owner's decision: nothing older is supported.
`BASELINE_VERSION` (23, the database of v1.0.0) is what a new database is created at and the oldest one
`init_db()` opens: on an older one it raises, before touching it, and names `LAST_UPGRADING_RELEASE`,
the last release that can still upgrade it.
`MIGRATIONS` holds 24 through 29, and the next migration is 30. Migration 24 separates
`personas` from `persona_versions` and moves the former JSON scene list to
`chat_scene_versions`. The API's `family_id` is the shared persona id. A speaker id,
including `chats.persona_id` and `messages.persona_id`, is a version id.

### The database version, and backups

The highest version in `MIGRATIONS` **is** the database version, or `BASELINE_VERSION` while the
tuple is empty; `database_version()` in [nanook/schema.py](nanook/schema.py) is the one place that says
so. There is no second scheme, and the release number in `pyproject.toml` and the About build
string are not it. A database's own version is the highest row in its `schema_migrations`
ledger.

`/api/backup` zips the data directory with a `nanook-backup.json` naming that
number; `/api/backup/restore` refuses an archive numbered **higher** than this
build's registry or **below the baseline**, and migrates a lower one up by running `init_db()`
after the swap. So appending a migration is also what makes older backups restorable —
nothing else needs bumping, and nothing may renumber what shipped.

A start that finds an existing database behind the registry copies it first to
`nanook_chat.before-update.db` beside it (`_copy_before_migrating()` in
[nanook/schema.py](nanook/schema.py)), since nothing migrates back down. One copy, replaced by the
next migrating start. It still holds the sign-in secret, so `/api/backup` leaves it out, as the
storage total does; anything new that walks the data directory has to skip
`before_update_path()` too.

`/api/backup` builds a **different archive on every request**, so its response
must never look resumable — it streams with `Accept-Ranges: none` and no ETag.
Chrome splits a download of more than a couple of megabytes across parallel
range requests, and ranges served from separate archives stitch into a zip that
fails its own CRCs. That is also why it streams from a temp copy the response
owns and deletes: `send_file` plus a delete-on-close left a full copy of the
data directory in the system temp directory after every backup.

Restore is destructive: it replaces everything in `$DATA_DIR` with the
archive's contents. Four rules keep that from being a data-loss bug, and each
has a test: the archive's database is opened and read **while still staged**,
so a broken backup is refused before anything is touched; an archive that would
not fit unpacked in the free space is refused before it is staged
(`_room_to_restore()`); the old contents are only renamed into a `.restore-*`
folder inside the data directory and deleted **after** the whole backup has
landed, so a move that fails partway is undone and the route says the data was
put back (`_replace_data_dir()`); and the route holds `_RESTORE_LOCK` so two
restores can't interleave. A restore is also the one way a file name Nanook did not make reaches the
database, and the routes join `characters.filename` and `personas.avatar_path` onto their folders
and read, write or delete what that names, so an archive whose database holds more than a bare name
in either is refused while staged (`_name_outside_its_folder()`). The
per-request `max_content_length` has to be a **number** — Flask falls back to
the app-wide 20 MB cap when it is `None`, which would 413 any real backup.

### The prompt layout

Nanook owns the layout of what is sent; a prompt is only the words in two boxes, and a `type`. `ROLEPLAY_LAYOUT`,
`STORY_LAYOUT` and `POST_HISTORY_LAYOUT` in [context-analysis.js](static/js/context-analysis.js) are
that layout: which tag wraps which part, each tag's `note`, and the order. The type picks between
the first two, which differ only in the people: a roleplay keeps the persona apart in `<user>`,
because the user plays it, and a story lists it with the character in `<characters>`, because the
model writes everyone. A story also sends the user's messages without the speaker's name in front,
since they are directions. The tags and notes are not the user's to edit, by the owner's decision. A part with nothing in it is left out, and
so is a tag left with nothing inside. Each saved prompt is **paired**, `content` (the System box)
and `post_history_content` (the Post-History box, sent after the chat history); both live on the
`system_prompts` row as plain text and travel together through the import/export endpoints in
[nanook/routes/settings.py](nanook/routes/settings.py). In a box `{{char}}`, `{{user}}`, `{{time}}`,
`{{date}}` and `{{random:a,b}}` are filled in and any other `{{…}}` is dropped, so a card field can't
be sent twice by naming it there.

A card's own `system_prompt` and `post_history_instructions` are not sent unless the
`use_character_prompts` setting is on (off by default). Then each replaces its own box for that
character, never adds to it, and `{{original}}` is not supported. `cardPrompt()` in
[context-budget.js](static/js/context-budget.js) is the one place that decides, for the request, the
meter and the Prompt page alike; the page shows the card's text read-only and never writes it into
the user's box, which is saved from whatever that box holds.

The meter counts a tag with the part it wraps, the first part for an opening tag and the last for
a closing one, so the layout costs the parts it serves and nothing is left over to explain.

Prompts used to be templates the user wrote. The import route runs `plain_prompt()` in
[nanook/defaults.py](nanook/defaults.py) over a file exported back then, so it comes in as plain text.

### Connections

Everything on the API page is one row of `connections`, and that row is its only copy. A row with a
name is a preset. `app_state`, a table of one row, names the connection chats use and the
summarizer's. `get_settings()` and `PUT /api/settings` in
[nanook/routes/settings.py](nanook/routes/settings.py) read and write the row in use under the names the
page has always used, so the page saves a change in one request and never writes to a preset
separately. A new sampler goes in `CONNECTION_EXTRAS`, any other new setting in `SETTINGS_KEYS`. The
page sends the `active_connection_id` it shows with a save, and gets a 409 when another device has
switched since, so an edit can't land on a preset it doesn't show. A chat request names it for the same reason:
its model and samplers come from the page, its address and key from the row in use.

### Optional password

`NANOOK_PASSWORD` turns on [nanook/auth.py](nanook/auth.py), ported from the owner's imgy and binny apps.
[app.py](app.py) installs it only when the password is set, so without one the guard doesn't exist
and nothing changes.

- Every route is protected by default. `OPEN_ENDPOINTS` (the sign-in page, `/static`) plus `.css`
  files under `/themes` are the whole list of exceptions; never open anything else that serves from
  the data directory. [tests/test_auth.py](tests/test_auth.py) sweeps the whole url_map, so a new
  route that slips through fails it.
- The guard stays registered after `refuse_cross_site_writes`, so a page on another site can't post
  a sign-in. The one-second lockout is global on purpose, as in imgy and binny: a client that
  reaches `/login` directly can hold off new sign-ins while it guesses, but a lockout per address
  would let many addresses guess side by side.
- The cookie's signing key mixes the `secret_key` setting with the password. That row never leaves:
  `read_settings()` drops it, `_database_snapshot()` keeps it out of backups, and a restore puts
  this install's back (`restore_backup()`).
- The password is read when app.py is imported, so the tests load app.py again with it set
  (`load_app()`) rather than using the password-less app the rest of the suite shares.

### LLM proxy and streaming

[nanook/routes/llm.py](nanook/routes/llm.py) proxies OpenAI-compatible endpoints and Anthropic's Claude Messages API, and `/api/llm/chat`
streams active replies over SSE. **Never introduce middleware that buffers responses**. That is also why
`app.py` uses Flask's dev server directly instead of `livereload.Server`, which buffered SSE.

**The server owns a reply.** `POST /api/llm/chat?chat_id=…&generation_id=…` saves the
`user_message` and its generation id together, then starts `_write_reply()`. A duplicate id
resumes the same generation. `_finish()` saves the new message or swipe and the outcome in
one transaction. A Stop or error keeps partial output unless it was reasoning alone. Only
the final event naming the generation and its status confirms the outcome. A provider's
`[DONE]` comes before the commit. The page never posts the reply.

A chat GET discovers a live reply or reports its latest failure once. A GET naming the
generation returns a snapshot and live stream, or the recorded outcome as JSON. On return
to the foreground [api.js](static/js/api.js) replaces the listener in the same bubble.
A missing end event or a silent listener also triggers another GET. Never retry generation
with a new POST on wake. Leaving the chat aborts the listener. Only Stop sends DELETE,
naming the generation. A pending draft keeps its id until acknowledged so a cold launch
can check acceptance without comparing message text.

Migration 25 adds `reply_generations`. The live model connections still belong to one
process (`_replies`, one per chat), so replies and summaries need the **single gunicorn
worker** Docker runs. Startup marks unfinished generations interrupted.

### Context analysis

`analyzeContext()` in [context-analysis.js](static/js/context-analysis.js) decides what the model
sees, and the meter, the context separator, the summary check and the request all call it. It hands
back the analysis it already has when a call's inputs equal the last call's, so those four share
one. That is only safe because `contextInputs()` in
[context-budget.js](static/js/context-budget.js) is the **single place the analysis reads the app
from**: context-analysis.js never imports `state.js` itself, and a test fails if it starts to. Anything
new the analysis needs goes into `contextInputs()`, where the comparison sees it — read around it
and a changed chat is answered with a stale context, with nothing on screen to show it. The result
is frozen because its callers share it, and it is dropped when the browser next takes a turn,
since `{{time}}`, `{{date}}` and `{{random}}` are not inputs.

### Messages and swipes

A message is its swipes, and each fact about them is kept once. On the server
a message's text lives only in `message_swipes`, where `selected` marks the
swipe on show and a unique index allows one per message. `insert_message()`,
`insert_swipe()` and the message update route in
[nanook/routes/messages.py](nanook/routes/messages.py) move the mark, and anything
that reads a chat without its swipes reads the `message_texts` view. A swipe is
named to the routes by its index, never by its text, since two swipes can read
the same. In the page the entry in `state.messages` is the
only copy. A bubble carries `data-msg-id` and nothing else about its message:
`drawnMessages` in [messages.js](static/js/messages.js) links it to the entry
it was drawn from, and every handler reads and changes that entry. Don't put a
message's text or swipes on the element, where a redraw from `state.messages`
and the bubble it replaces can disagree. That is how a new swipe was once lost
and the next edit landed on a different one.

### The phone's keyboard

[keyboard.js](static/js/keyboard.js) is the one place that deals with it, for every text field. An
iPhone moves the whole page to keep a field in view and only then says how tall its keyboard is, so
a tap lays the page out for the keyboard at once, by the height it had last time, and copies of what
moved slide into place over the real thing. Never fix this for one field. A field is covered when the
list it scrolls in, or the card it stands on at the screen's foot, is in `BOXES`, and when the CSS
places that by `--keyboard-height` or `--settings-viewport-height`
([mobile.css](static/css/mobile.css)). The viewport meta tag names no `interactive-widget`: Safari
27.3 acts on it, and would fit the page a second time.

### Dialogue quote marks

[rp-dialogue.js](static/js/rp-dialogue.js) owns which quote marks count as speech for the
`rpDialogue` extension — German `„…“`, guillemets, Japanese corner brackets — and the renderer puts
back the marks the reply actually used rather than anglicising them. A reply is stored and shown
as the model wrote it; nothing rewrites its text.

### Themes

User themes in `$DATA_DIR/themes/` **take precedence** over the built-ins in
[static/themes/](static/themes/) with the same filename — see `serve_theme()` in [app.py](app.py).
`/api/themes` returns the merged set.

The theme sheet blocks the first paint, so the page asks for it as `/themes/<name>.css?v=<version>`,
the version being a hash of the file when the page was rendered, and only a request naming the
current version is served as immutable. That is what lets an edited user theme show on the next
reload: its version, and so its address, has changed. `themeHref()` in the head of
[templates/index.html](templates/index.html) is the one place that address is built — the inline
script and `applyTheme()` both use it, because two spellings of it would fetch the sheet twice.

### Things that must change together

- **Acknowledgements** appear in the `## Acknowledgements`
  section of [README.md](README.md) *and* on the About page (`data-section="about"` in
  [templates/index.html](templates/index.html)); the wording is meant to match, so changing an
  attribution means changing both. [NOTICE](NOTICE) is not a third copy: it is Nanook's own
  attribution under the Apache license and names none of them. The website repeats the Sasha
  credit under its pictures, so a change to that one reaches `gh-pages` too.
- **Pictures of the app** are taken by hand, so they go stale silently: `assets/5.png` (the chat)
  and `assets/6.png` (API settings) in the README, and the four `desk-*` and `phone-*` pictures in
  `assets/` on `gh-pages`. A change to what one of them shows means taking it again: the README's
  on `dev` with the change, the website's once the release that carries the change is out. The
  website also repeats the README's Quick start commands.
- **[docs/](docs/)** is a hand-maintained user manual, so it goes stale silently. Its seven
  guides are numbered in the order a user needs them and each ends by linking the next, so a new
  subject goes into the guide it belongs to rather than onto a page of its own.
  [docs/database-schema.md](docs/database-schema.md) is the schema reference and the only copy of it (tables with
  their real `CREATE TABLE`, the foreign-key map, the migration ledger, the seeded settings) — a
  schema change, a new migration or a new default setting is not finished until it is reflected
  there. The same page covers seeder behaviour, so a change in what gets seeded or restored means
  checking it too. A user-visible
  feature also means checking the README feature list and the matching `docs/` page.

The build label on the About page, in the startup banner and in the asset URLs comes from
[nanook/build_info.py](nanook/build_info.py) (checkouts read `.git`, Docker embeds the commit and branch
in `.nanook-commit`). A clean checkout of `main` is a release, since `main` holds nothing else, and
is labelled with the release number in `pyproject.toml` alone: `v1.0.0`, linked to its GitHub
release. Any other commit, dev above all, is that number plus the commit, `v1.0.0+dev.abc1234`
(`.dirty` on the end with uncommitted changes), linked to the commit. A copy with no Git at all,
such as a release's source archive, can only be the release it names.

Every response carries that label as `X-Nanook-Build`, and the page carries the one it was rendered
with (`data-build`). A page that comes back to the front and finds the two differ reloads itself,
once and only with nothing open or under way (`reloadAfterUpdate()` in
[main.js](static/js/main.js)), which is what lets a change to what the page sends ship without
stranding pages left open, an installed phone app above all.

## Testing gotchas

[tests/conftest.py](tests/conftest.py) sets `NANOOK_DATA_DIR` to a temp dir at *import* time, then a per-test fixture monkeypatches `shared.DATA_DIR`/`DATABASE`/`CHARACTERS_DIR`/`PERSONAS_DIR`/`THEMES_DIR`/`THUMBS_DIR`. [app.py](app.py) and route modules resolve data paths through `nanook.shared`, so new path constants used at runtime should follow the same pattern or be included in the fixture when tests need to isolate them.

That fixture patches attributes **on the `nanook.shared` module object**, which is why every other module has to reach a path as `shared.DATABASE` / `shared.CHARACTERS_DIR` and never `from nanook.shared import DATABASE`. A `from` import binds the value once at import time, the patch never reaches it, and the tests quietly start writing into the real `data/` directory instead of failing. [nanook/schema.py](nanook/schema.py) and [nanook/defaults.py](nanook/defaults.py) both depend on this.

When creating a character in tests, use `make_minimal_png()` from [nanook/png_utils.py](nanook/png_utils.py) — anything smaller is rejected by Pillow.

Twenty-two test files exercise frontend modules by shelling out to `node`: `test_request_builder.py`, `test_rp_dialogue.py`, and the twenty `test_*_frontend.py` files. Every one of them **skips** (not fails) when `node` isn't on PATH, so a green run on a machine without Node is covering none of that JS — check for skips before trusting a pass.

That testability is why [rp-dialogue.js](static/js/rp-dialogue.js) exists as a separate module at all. Frontend logic that needs coverage has to be importable under bare `node`, where there is no DOM and no page global such as `marked` (a classic script from [static/vendor/](static/vendor/), not a module): a module must not reach for either while it is being imported. [state.js](static/js/state.js) is safe to import, since `el` stays empty until `initElements()` runs, and a test that calls a function needing `document` or `marked` sets a stand-in on `globalThis` first. Put new pure logic in its own module and keep the DOM wiring in the caller.
