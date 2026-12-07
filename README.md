> [!CAUTION]
> **Do not use the `main` branch right now.** It is out of date. New work goes to
> the `dev` branch, which has changed a lot since `main` was last updated.
> Please wait for the v2 release before you install or update Cozy.

<p align="center">
  <img src="static/favicon.svg" alt="Cozy" width="128">
</p>

<p align="center">
  A cozy app for AI roleplay with a little Discord inspiration ✨
</p>


Cozy is a chat app for AI roleplay. You talk to characters, ones you make or
ones you download from the usual character-sharing sites, and Cozy handles the
rest: remembering who they are, keeping long chats from running out of room, and
making the whole thing look nice while you do it.

**Cozy is not the AI.** It's the app you chat *in*. It doesn't include an AI model,
download one, or do any of the thinking itself. You point it at an AI service
you already have: a paid one online (OpenRouter and similar), or one running on
your own computer (llama.cpp, Ollama, KoboldCpp, LM Studio). Almost all of them
work, because almost all of them speak the same "OpenAI-style" language Cozy
expects. Anthropic's Claude API works too: Cozy recognizes its address and
switches to Claude's own format by itself.

<p align="center">
  <img src="assets/5.png" alt="Chat view on desktop" width="49%">
  <img src="assets/6.png" alt="API settings" width="49%">
</p>

> [!IMPORTANT]
> Cozy is feature complete, not stable. The set of features is settled for now,
> but the code still changes: fixes, polish, and tweaks to how things work. Back
> up your data before updating. Downgrading to an older version is not supported.

## What Cozy does

- **Character cards.** Cozy reads and writes V2 cards, the `.png` and `.json`
  format SillyTavern uses. Drop a card onto the window to import it.
- **Swipes, edits and branches.** Ask for another version of a reply, change
  any message, or [branch a chat](docs/2-using-cozy.md#branch-a-chat) to try a
  different direction.
- **Replies that finish without you.** Once a message is sent, the reply is
  written and saved even if you lock your phone or close the page.
- **Memory for long chats.** An [Author's Note](docs/4-prompts-and-memory.md#authors-note),
  [lorebooks](docs/4-prompts-and-memory.md#lorebooks), and
  [Auto Summaries](docs/4-prompts-and-memory.md#auto-summaries) of the messages
  that no longer fit.
- **A context meter.** A bar above the chat box shows what fills the model's
  context: prompt, character, lorebook, summary and messages.
- **Personas and prompt presets.** Keep several of each, and switch between
  them with a [slash command](docs/2-using-cozy.md#slash-commands).
- **Themes.** Six are built in, and [one CSS file](docs/3-user-themes.md) adds
  your own.
- **Phone friendly.** The same app works on a phone and can be added to the
  Home Screen.
- **Your data stays with you.** Everything is in one folder, with
  [backup and restore](docs/6-running-cozy.md#back-up-and-restore) built in
  and an optional [password](docs/6-running-cozy.md#require-a-password).

## Quick start

To use Cozy on your own computer, all you need is Git and
[uv](https://docs.astral.sh/uv/) installed first.

```bash
git clone https://github.com/cavecomputing/cozy.git
cd cozy
uv sync
uv run app.py
```

Then open <http://localhost:5000> in your browser.

To run Cozy on a server or with Docker instead, see
[Running Cozy](docs/6-running-cozy.md).

Hooray! You are up and running! :D
But don't forget to do the first-start configuration below.

And if you would like some more details on character cards, personas, etc., check out [Getting started](docs/1-getting-started.md).

## First-start configuration

1. Connect to Cozy.
2. Open `Settings` in the bottom left.
3. Navigate to `API`.
4. Optionally, click `Save as preset` and type a name to keep these settings as a preset.
5. Under `Connection` enter the base `Endpoint` URL for your LLM server.
   Some common ones:

   | Service | Endpoint |
   |---|---|
   | OpenRouter | `https://openrouter.ai/api/v1` |
   | Anthropic (Claude) | `https://api.anthropic.com/v1` |
   | LM Studio | `http://localhost:1234/v1` |
   | Ollama | `http://localhost:11434/v1` |
   | llama.cpp | `http://localhost:8080/v1` |
   | KoboldCpp | `http://localhost:5001/v1` |

   These are defaults. If you changed a port when setting up a local service, adjust the URL to match. If you don't know the endpoint for
   your service, check its documentation for its OpenAI-compatible base URL.
6. Under `Connection` enter an `API key` if your server requires one.
7. Under `Connection` select or search for the `Model` identifier, then click `Test connection` at the top of the page.
8. Set the `Context & generation` settings you would like to use. The sampler defaults next to them
   work for most models, so there is nothing to change there unless your model's documentation
   says otherwise.
9. Chat with the default character or create a new character by clicking **New character** in the character sidebar.

The server must provide an OpenAI-style streaming `/chat/completions` endpoint, or be
Anthropic's Claude API, which Cozy detects from the address.
Model listing and advanced sampler support vary by server so verify the settings beforehand.

Don't forget to also change the default persona: click **User** at the bottom of the sidebar, then the pencil beside it.
Otherwise the AI is going to assume your name is literally "User".

## Updating

Back up `data/`, then run:

```bash
git pull
uv sync
uv run app.py
```

To update a Docker or server installation instead, see
[Update Cozy](docs/6-running-cozy.md#update-cozy).

## Mobile use

Care has been put into making sure mobile use is responsive and pleasant to use. 

Cozy listens only on localhost by default, so nothing else on your
network can reach it until you say so. For the Python setup, bind to `0.0.0.0` or a specific network on your computer:

```bash
uv run app.py --host 0.0.0.0
```

Then open `http://<computer's LAN address>:5000` on a phone connected to the same LAN.
On an iPhone, **Add to Home Screen** in Safari's Share menu puts Cozy on the Home Screen
with its own icon, and it opens full screen like an app. Chrome and Edge offer **Install**
only over HTTPS or on the computer running Cozy (`localhost`); over plain HTTP on the LAN
they can only add a shortcut to the page. Over HTTPS, Cozy also keeps the phone's screen
from locking while a reply is being written. A reply does not need the screen, though: once
a message is sent, Cozy finishes its reply and saves it whether or not the page stays open,
so you can lock the phone or close the page and find the reply in the chat when you come back.

Without a password, anything that can reach Cozy can read your chats and use
your API key. Set `COZY_PASSWORD` and every device has to sign in first; see
[Require a password](docs/6-running-cozy.md#require-a-password). Even then, only do
this on a network you trust, or reach Cozy through a VPN. See
[Let other devices connect](docs/6-running-cozy.md#let-other-devices-connect).

## Documentation

There are seven guides. They are in the order you are likely to need them,
and each one ends with a link to the next.

1. [Getting started](docs/1-getting-started.md): connect an AI server, add a
   character, and set up your persona.
2. [Using Cozy](docs/2-using-cozy.md): what you can do in a chat. Swipes,
   editing, branches, slash commands and keyboard shortcuts.
3. [Themes](docs/3-user-themes.md): change the colors, or make a theme of your
   own.
4. [Prompts and memory](docs/4-prompts-and-memory.md): what the AI is told
   with each message. The prompt, lorebooks, the Author's Note, the context
   meter and Auto Summaries.
5. [Sampler settings](docs/5-sampler-settings.md): what each sampler does, and
   which servers accept it.
6. [Running Cozy](docs/6-running-cozy.md): Docker, other devices, a password,
   where your data is, backups and updating.
7. [Troubleshooting](docs/7-troubleshooting.md): common problems and how to
   fix each one.

For developers: the [database reference](docs/database-schema.md) has every
table, the migrations, and how bundled characters and prompts are seeded.

## License

Cozy is available under the [Apache License 2.0](LICENSE).

Redistributions and derivative works must preserve the attribution in
[NOTICE](NOTICE), including a reference to the original Cozy repository.

## Acknowledgements

- **Sasha**: the character card included with a fresh install was created by
  **Chunchunmaru** and is used here with their permission. The original is
  [Sasha - Your new innocent warden](https://chub.ai/characters/Chunchunmaru/sasha-your-new-innocent-warden-756ba28f7556).
  She is an ordinary character card in Cozy like any other: edit or delete her and
  she stays gone.

- **Marinara** ([SpicyMarinara](https://github.com/SpicyMarinara) on GitHub) helped me
  with the original LittleBear preset I wrote for SillyTavern a long time ago. None of
  that preset ships here (the Bear naming is all that carried over), but it's where I
  got into making roleplay content in the first place.

---

Howdy! This whole app is "vibe coded slop". If that bothers you...🤷   
Cozy is feature complete, which isn't the same as stable. What it can do is pretty much set in stone (for now), so I'm not planning to add more, but the code will keep changing: bug fixes, polish, and changes to how existing things work. I'm still trying to avoid breaking changes and ship proper migrations to keep things stableish. If you try to check out an old version to use, do not expect it will then migrate to a newer version. It'll probably just die. This really only started as a project to see how far I could actually take a coding harness but then it completely replaced SillyTavern for my use. Maybe other people will like it?

As an aside, I personally put a lot of weight in *ideas*. As such, I would super appreciate if you linked to this repo if you decide to fork this or use ideas from it. Other than that, go nuts and make cool things ❤️
