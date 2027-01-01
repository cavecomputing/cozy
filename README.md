<p align="center">
  <img src="static/favicon.svg" alt="Nanook" width="128">
</p>

<p align="center">
  AI roleplay with some Discord inspiration ✨
</p>


Nanook is an AI roleplay app meant to be easy to use. Talking to characters is easy, importing and making characters is easy, configuring things is easy. Easy, cozy, and simple. Any OpenAI-compatible API is supported as well as the Anthropic API.

Nanook was called Cozy before v2.0.0. To update from Cozy, see
[Update from Cozy](docs/6-running-nanook.md#update-from-cozy).

<p align="center">
  <img src="assets/5.png" alt="Chat view on desktop" width="49%">
  <img src="assets/6.png" alt="API settings" width="49%">
</p>

## What Nanook does

- **Character cards.** Nanook reads and writes V2 cards, the `.png` and `.json`
  format SillyTavern uses. Drop a card onto the window to import it.
- **Swipes, edits and branches.** Ask for another version of a reply, change
  any message, or [branch a chat](docs/2-using-nanook.md#branch-a-chat) to try a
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
  them with a [slash command](docs/2-using-nanook.md#slash-commands). A preset is
  for [roleplay or for a story](docs/4-prompts-and-memory.md#roleplay-and-story-presets),
  where the AI writes your persona too. Bring more
  than one persona into a chat when you play several characters at once, and
  keep [several versions](docs/1-getting-started.md#keep-several-versions-of-one-persona)
  of one persona for different stories.
- **Themes.** Eight are built in, and [one CSS file](docs/3-user-themes.md) adds
  your own. Each browser remembers its theme, chat text size and desktop
  **Send with Enter** preference.
- **Phone friendly.** The same app works on a phone and can be added to the
  Home Screen.
- **Your data stays with you.** Everything is in one folder, with
  [backup and restore](docs/6-running-nanook.md#back-up-and-restore) built in
  and an optional [password](docs/6-running-nanook.md#require-a-password).

## Quick start

To use Nanook on your own computer, all you need is Git and
[uv](https://docs.astral.sh/uv/) installed first.

```bash
git clone https://github.com/cavecomputing/nanook.git
cd nanook
uv sync
uv run app.py
```

Then open <http://localhost:5000> in your browser.

To run Nanook on a server or with Docker instead, see
[Running Nanook](docs/6-running-nanook.md).

Hooray! You are up and running! :D
But don't forget to do the first-start configuration below.

And if you would like some more details on character cards, personas, etc., check out [Getting started](docs/1-getting-started.md).

## First-start configuration

A new install opens on a setup page that connects your AI server, asks your
name, and lets you pick a first character. If you skipped it, or want to
change something later, these are the same steps in Settings:

1. Connect to Nanook.
2. Open `Settings` in the bottom left.
3. Navigate to `API`.
4. Optionally, click `…` at the right end of the `Connection` title, then `Save as preset`, and type a name to keep these settings as a preset. The title then shows that name instead of `Connection`.
5. In the first section, enter the base `Endpoint` URL for your LLM server.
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
6. Enter an `API key` if your server requires one.
7. Type the `Model` identifier or pick one from the arrow beside it, then click `Test connection` in the Settings sidebar (in the `…` menu at the top right of the page on a phone).
8. Set the `Context & generation` settings you would like to use. The sampler defaults next to them
   work for most models, so there is nothing to change there unless your model's documentation
   says otherwise.
9. Chat with the default character or create a new character by clicking **New character** in the character sidebar (the round **+** on a phone).

The server must provide an OpenAI-style streaming `/chat/completions` endpoint, or be
Anthropic's Claude API, which Nanook detects from the address.
Model listing and advanced sampler support vary by server so verify the settings beforehand.

Don't forget to also change the default persona: click **User** at the bottom of the sidebar, then the **⋯** beside it and **Edit**.
Otherwise the AI is going to assume your name is literally "User".

## Updating

Back up `data/`, then run:

```bash
git pull
uv sync
uv run app.py
```

To update a Docker or server installation instead, see
[Update Nanook](docs/6-running-nanook.md#update-nanook).

## Mobile use

Care has been put into making sure mobile use is responsive and pleasant to use. 

Nanook listens only on localhost by default, so nothing else on your
network can reach it until you say so. For the Python setup, bind to `0.0.0.0` or a specific network on your computer:

```bash
uv run app.py --host 0.0.0.0
```

Then open `http://<computer's LAN address>:5000` on a phone connected to the same LAN.
On an iPhone, **Add to Home Screen** in Safari's Share menu puts Nanook on the Home Screen
with its own icon, and it opens full screen like an app. While it starts, the screen is in
the color of the theme Nanook had when you added it. If that screen is white or the wrong
color, remove the icon and add it again. Your chats stay on the computer running Nanook.
Chrome and Edge offer **Install**
only over HTTPS or on the computer running Nanook (`localhost`); over plain HTTP on the LAN
they can only add a shortcut to the page.

Once Nanook receives your message, you can lock your phone or close the page. The server
keeps writing the reply. When you come back, Nanook reconnects to the same reply or shows
the saved answer. If the connection drops, Nanook retries automatically while the page is open.

Without a password, anything that can reach Nanook can read your chats and use
your API key. Set `NANOOK_PASSWORD` and every device has to sign in first; see
[Require a password](docs/6-running-nanook.md#require-a-password). Even then, only do
this on a network you trust, or reach Nanook through a VPN. See
[Let other devices connect](docs/6-running-nanook.md#let-other-devices-connect).

## Documentation

There are seven guides. They are in the order you are likely to need them,
and each one ends with a link to the next.

1. [Getting started](docs/1-getting-started.md): connect an AI server, add a
   character, and set up your persona.
2. [Using Nanook](docs/2-using-nanook.md): what you can do in a chat. Swipes,
   editing, branches, slash commands and keyboard shortcuts.
3. [Themes](docs/3-user-themes.md): change the colors, or make a theme of your
   own.
4. [Prompts and memory](docs/4-prompts-and-memory.md): what the AI is told
   with each message. The prompt, lorebooks, the Author's Note, the context
   meter and Auto Summaries.
5. [Sampler settings](docs/5-sampler-settings.md): what each sampler does, and
   which servers accept it.
6. [Running Nanook](docs/6-running-nanook.md): Docker, other devices, a password,
   where your data is, backups and updating.
7. [Troubleshooting](docs/7-troubleshooting.md): common problems and how to
   fix each one.

For developers: the [database reference](docs/database-schema.md) has every
table, the migrations, and how bundled characters and prompts are seeded.

## License

Nanook is available under the [Apache License 2.0](LICENSE).

Redistributions and derivative works must preserve the attribution in
[NOTICE](NOTICE), including a reference to the original Nanook repository.

## Acknowledgements

- **Sasha**: the character card included with a fresh install was created by
  **Chunchunmaru** and is used here with their permission. The original is
  [Sasha - Your new innocent warden](https://chub.ai/characters/Chunchunmaru/sasha-your-new-innocent-warden-756ba28f7556).
  She is an ordinary character card in Nanook like any other: edit or delete her and
  she stays gone.

- **Pyrxpia** ([Pyrxpia](https://github.com/Pyrxpia) on GitHub) made the
  [Sola](https://pyrxpia.github.io/sola-hub/) preset, which was the starting point for
  the NanoBear Story preset that comes with Nanook.

- **Marinara** ([SpicyMarinara](https://github.com/SpicyMarinara) on GitHub) helped me
  with the original LittleBear preset I wrote for SillyTavern a long time ago. None of
  that preset ships here (the Bear naming is all that carried over), but it's where I
  got into making roleplay content in the first place.

---

Howdy! This app is "vibe coded slop" with my occasional personal touches. If that bothers you...don't use it I guess 🤷

Nanook is mostly feature complete. I may add additional features later, but for now, I like where the project is. If you try to check out an old version to use, do not expect it will then migrate to a newer version. It'll probably just die.

As an aside, I would super appreciate if you linked to this repo if you decide to use ideas from it. Other than that, go nuts and make cool things ❤️
