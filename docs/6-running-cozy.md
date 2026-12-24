# Running Nanook

This guide explains how to keep Nanook running, reach it from other devices,
protect it with a password, back up your data, and update.

You do not need it to try Nanook on your own computer. **Quick start** in the
[README](../README.md#quick-start) covers that.

Run every command in this guide from the top folder of the Nanook repository.
That is the folder that contains `app.py`.

Go to the part you need:

- [Run Nanook with Docker](#run-nanook-with-docker): Nanook keeps running in the
  background, for example on a server.
- [Run Nanook with Python](#run-nanook-with-python): Nanook runs in a terminal and
  stops when you close it.
- [Let other devices connect](#let-other-devices-connect): use Nanook from your
  phone or another computer.
- [Require a password](#require-a-password)
- [Where your data is](#where-your-data-is)
- [Back up and restore](#back-up-and-restore)
- [Update Nanook](#update-nanook)
- [Update from Cozy](#update-from-cozy)
- [Go back after an update](#go-back-after-an-update)
- [What is stored as plain text](#what-is-stored-as-plain-text)
- [Run the tests](#run-the-tests): only if you change the code.

## Run Nanook with Docker

Use Docker when Nanook should keep running in the background, for example on a
server.

You need Git, and Docker with the `docker compose` command, version 2.20 or
newer (`docker compose version` shows it).

**Start Nanook:**

```bash
docker compose up -d --build
```

Then open <http://localhost:5000> in your browser.

The first start can take several minutes, because Docker builds the app
first. `-d` means "run in the background". Nanook keeps running after you close
the terminal.

**Check that it is running:**

```bash
docker compose ps
```

**Read the logs:**

```bash
docker compose logs -f
```

New log lines appear as they happen. Press `Ctrl+C` to stop watching. Nanook
keeps running.

**Stop Nanook:**

```bash
docker compose down
```

This removes the container. It does not delete your `data/` folder. Your
chats, characters and settings stay where they are.

**Open a command line inside the container.** You rarely need this:

```bash
docker compose exec cozypub /bin/sh
```

### Use a different port

The port is set in `docker/compose.yml`. The default is:

```yaml
ports:
  - "127.0.0.1:5000:5000"
```

The line has three parts:

| Part | What it means | Change it? |
|---|---|---|
| `127.0.0.1` | Only programs on this computer can connect. | Only to [let other devices connect](#let-other-devices-connect). |
| The first `5000` | The port on your computer. | Yes. This is the port you open in the browser. |
| The last `5000` | The port inside the container. | No. |

To use port 8080:

1. Change the line to `- "127.0.0.1:8080:5000"`.
2. Run `docker compose up -d`.
3. Open `http://localhost:8080`.

### File permissions on Linux

Inside the container, Nanook runs as user 1000 and group 1000. Each time it
starts, it makes that user the owner of everything in `data/`.

On Linux, if your own account has different IDs, your account may then be
unable to change or copy the files in `data/`. To fix this, build the app
with your own IDs:

```bash
docker compose down
docker compose build --build-arg UID=$(id -u) --build-arg GID=$(id -g)
docker compose up -d
```

## Run Nanook with Python

Use this to run Nanook directly, without Docker.

You need [uv](https://docs.astral.sh/uv/). Check with `uv --version`. You do
not need to install Python yourself. The first `uv sync` downloads the version
Nanook uses.

**Install and start:**

```bash
uv sync
uv run app.py
```

`uv sync` downloads the libraries Nanook needs. `uv run app.py` starts Nanook.
Then open <http://localhost:5000> in your browser.

Nanook stops when you press `Ctrl+C` or close the terminal. To keep it running
without a terminal, [run Nanook with Docker](#run-nanook-with-docker).

### Use a different address or port

By default Nanook listens on `127.0.0.1:5000`. That means port 5000, and only
programs on this computer can connect.

To use port 8080:

```bash
uv run app.py --port 8080
```

Then open `http://localhost:8080`.

`--host` sets the address. See
[Let other devices connect](#let-other-devices-connect).

`--host` and `--port` work for the Python setup only. Under Docker,
[change the port in `docker/compose.yml`](#use-a-different-port).

## Let other devices connect

By default, only the computer that runs Nanook can open it. To use Nanook from
your phone or another computer on the same network, do these three steps.

1. **Choose a password.** Without one, anything that can reach Nanook can read
   your chats and use your API key.
2. **Start Nanook with the password, listening to the network.**

   Python, on Linux or macOS:

   ```bash
   NANOOK_PASSWORD='your password' uv run app.py --host 0.0.0.0
   ```

   Python, in Windows PowerShell:

   ```powershell
   $env:NANOOK_PASSWORD = 'your password'
   uv run app.py --host 0.0.0.0
   ```

   Docker: put the password in `docker/.env`, as described in
   [Require a password](#require-a-password). Then, in `docker/compose.yml`,
   remove `127.0.0.1:` from the ports line, so it reads `- "5000:5000"`. Then
   run `docker compose up -d`.
3. **On the other device, open** `http://<address>:5000`, where `<address>` is
   the network address of the computer that runs Nanook. For example
   `http://192.168.1.20:5000`. The sign-in page appears. Type the password.

To put Nanook on a phone's Home Screen, see
[Mobile use](../README.md#mobile-use) in the README.

Rules for doing this safely:

- **Only do this on a network you trust**, such as your home network.
- **Do not open Nanook to the internet directly.** To reach it from outside your
  home network, use a VPN. The other option is a reverse proxy that serves
  HTTPS.
- **Nanook is for one person.** It has no user accounts. Everyone who signs in
  sees the same chats and settings.
- **Without HTTPS, the password is not encrypted on the network.** See
  [Require a password](#require-a-password).

One protection is always on, with or without a password: Nanook accepts changes
only from its own page. If a different website that is open in your browser
tries to import, delete or restore something in Nanook, Nanook refuses. This does
not replace a password. A program on your network can still reach Nanook
directly.

## Require a password

Set the `NANOOK_PASSWORD` environment variable, and every device must sign in
before Nanook shows it anything. If you do not set it, Nanook has no sign-in page.

Python, on Linux or macOS:

```bash
NANOOK_PASSWORD='your password' uv run app.py --host 0.0.0.0
```

Python, in Windows PowerShell:

```powershell
$env:NANOOK_PASSWORD = 'your password'
uv run app.py --host 0.0.0.0
```

Docker:

1. Create a file named `.env` in the `docker/` folder, next to `docker/compose.yml`.
2. Put this one line in it:

   ```text
   NANOOK_PASSWORD='your password'
   ```

   Keep the single quotes. They make a `$` in the password stay a `$`.
3. Start or restart Nanook with `docker compose up -d`.

Git ignores the `.env` file, and it is not copied into the Docker image.

How the password works:

| Question | Answer |
|---|---|
| How long does a device stay signed in? | With **Keep this device signed in** checked on the sign-in page: 400 days. Without it: until the browser is closed. |
| How do I sign out? | **Settings → About → Sign out** signs out the browser you are using. |
| How do I sign out every device? | Change `NANOOK_PASSWORD` and restart Nanook. Do this if a device is lost, or if you think someone else has signed in. |
| What if I forget the password? | Set a new `NANOOK_PASSWORD` and restart Nanook. There is nothing else to reset. |
| What happens after a wrong password? | Nanook refuses every sign-in for one second. This makes guessing slow. Devices that are already signed in are not affected. Use a long password anyway. |
| What can be opened without signing in? | Only the sign-in page, Nanook's own scripts and stylesheets, and theme stylesheets, including the `.css` files in `data/themes/`. Theme files are open so that the sign-in page can use your theme. |

**Without HTTPS, the password is not encrypted.** Over plain `http://`, the
password and the sign-in cookie cross the network as readable text. Anything
that can watch your network traffic can read them. To reach Nanook from outside
your own network, use a VPN, or a reverse proxy that serves HTTPS.

Behind a reverse proxy, Nanook marks its cookie as HTTPS-only when the proxy
sends the `X-Forwarded-Proto` header. Caddy and Traefik send it by themselves.
nginx needs `proxy_set_header X-Forwarded-Proto $scheme;`.

## Where your data is

Everything Nanook saves is in one folder: `data/`, inside the repository.
Docker uses the same folder.

| In `data/` | What it holds |
|---|---|
| `nanook_chat.db` | The database: chats, settings, API keys, prompt presets, personas, lorebooks, and the list of characters. |
| `characters/` | One `.png` file for each character. The character's text is stored inside the image. |
| `personas/` | Persona pictures. |
| `themes/` | Themes you added. See [Themes](3-user-themes.md). |
| `thumbs/` | Small copies of pictures, made by Nanook to load faster. You can delete this folder at any time, also while Nanook is running. Nanook makes the copies again. |
| `nanook_chat.before-update.db` | A copy of the database from just before the last update that changed it. See [Go back after an update](#go-back-after-an-update). |

**Settings → General → Storage** shows how much space each of these uses.
**Your data** is the total of everything a backup includes. The thumbnail
cache is listed separately and is not part of that total.

### Store the data somewhere else

Python: set the `NANOOK_DATA_DIR` environment variable before you start Nanook.
Nanook creates the folder if it does not exist.

Linux or macOS:

```bash
NANOOK_DATA_DIR=/path/to/nanook-data uv run app.py
```

Windows PowerShell:

```powershell
$env:NANOOK_DATA_DIR = "C:\path\to\nanook-data"
uv run app.py
```

Docker: in `docker/compose.yml`, change the left side of the volumes line to
the folder you want. Write the full path:

```yaml
volumes:
  - /path/to/nanook-data:/data
```

Then run `docker compose up -d`.

## Back up and restore

The quickest backup is the one inside Nanook. You do not need to stop Nanook.

### Download a backup

1. Open **Settings → General**.
2. In the **Storage** card, click **Backup** (the download icon at the right
   of its title), then **Download backup…**.

Your browser downloads one file named `nanook-backup-<date>.zip`. It contains
the whole data folder except the thumbnail cache.

- The backup is correct even if a reply is being written while it downloads.
- The backup contains your API keys as plain text. Keep the file private.
- The download cannot be paused and resumed. If it is interrupted, start it
  again.

### Restore a backup

**Restoring deletes everything Nanook has now** and replaces it with the
contents of the backup: chats, characters, personas, themes, settings and API
keys. This cannot be undone.

1. Open **Settings → General**.
2. In the **Storage** card, click **Backup** (the download icon at the right
   of its title), then **Restore from backup…**.
3. Choose the `.zip` file.
4. Nanook asks you to confirm. Click **Replace everything**.

The page reloads when the restore is finished. If a password is set, devices
stay signed in.

What Nanook checks, and what it does not:

- **A backup from an older version of Nanook works.** Nanook updates its database
  during the restore, the same way it does when it starts after an update.
  The one exception is a backup made before Nanook v1.0.0. Nanook refuses
  it and changes nothing. See
  [The database is too old](7-troubleshooting.md#the-database-is-too-old).
- **A backup from a newer version of Nanook is refused.** Update Nanook first.
- **The disk needs room for both.** Nanook deletes the old data only after the
  whole backup is in place. If there is not enough free space, Nanook refuses
  before it changes anything.
- **A restore that fails puts the old data back**, and says so. If Nanook itself
  is stopped in the middle of a restore, the old data is in a folder whose
  name starts with `.restore-`, inside the data folder.
- **Only restore backups you made yourself.** Nanook checks that the file is a
  Nanook backup, that its database opens, and that the database names no file
  outside the data folder. It does not check the contents any further.

### Back up by hand

1. Stop Nanook. Docker: `docker compose down`. Python:
   press `Ctrl+C` in the terminal that runs Nanook.
2. Copy the whole `data/` folder to a safe place.

Copy the whole folder, not only `nanook_chat.db`. The database can also use two
more files next to it, `nanook_chat.db-wal` and `nanook_chat.db-shm`.

### Restore by hand

1. Stop Nanook.
2. Rename the current `data/` folder, for example to `data-old/`.
3. Put the backed-up `data/` folder in its place.
4. Start Nanook.

Keep `data-old/` until you have seen that the restored copy works.

## Update Nanook

**Settings → About** shows the version you run. A release reads like
`v1.0.0`, and links to its notes on GitHub. The `main` branch only ever holds
releases. Any other build, such as one from the `dev` branch, reads like
`v1.0.0+dev.abc1234`: the last release, then the commit it was built from.

1. Stop Nanook. Docker: `docker compose down`. Python:
   press `Ctrl+C` in the terminal that runs Nanook.
2. [Back up your data](#back-up-and-restore). An older version of Nanook cannot
   read data that a newer version has changed.
3. Run the commands for your setup.

   Docker:

   ```bash
   git pull
   docker compose up -d --build
   ```

   Python:

   ```bash
   git pull
   uv sync
   uv run app.py
   ```

When Nanook starts, it updates its database by itself. You do not run anything
else. The one exception is a database from before Nanook v1.0.0. Nanook does not
start on it. See
[The database is too old](7-troubleshooting.md#the-database-is-too-old).

A Nanook page that was left open, and the app installed on a phone, load the new
version by themselves the next time you return to them.

If the update does not work, see
[An update fails](7-troubleshooting.md#an-update-fails).

### Update from Cozy

Nanook was called Cozy before v2.0.0. To update, follow the steps under
[Update Nanook](#update-nanook), in the same folder as before. If you set any
of these, rename it before you start Nanook:

| Old name | New name |
|---|---|
| `COZY_PASSWORD` | `NANOOK_PASSWORD` |
| `COZY_LOG_LEVEL` | `NANOOK_LOG_LEVEL` |
| `COZY_DATA_DIR` | `NANOOK_DATA_DIR` |

Under Docker, the first two are in `docker/.env`. If Nanook finds an old name
where the new one is missing, it does not start, and the error names the
setting to rename. Without this check, an old `COZY_PASSWORD` would leave
Nanook open to everyone.

Everything else moves by itself:

- **Your data.** Nanook renames `cozy_chat.db` to `nanook_chat.db` when it
  starts, and changes nothing in it.
- **Your browser's settings and unsent messages.** They move the first time you
  open the page. If you use a password, sign in again.
- **Your backups.** Nanook restores a backup made by Cozy v1.0.0 or later.
- **Your themes.** A theme that imports `/themes/cozy.css` or
  `/themes/cozy-light.css` still works.

An app on a phone's Home Screen keeps the name it was added with. To change it,
send any unsent messages, remove the app from the Home Screen, and
[add it again](../README.md#mobile-use).

## Go back after an update

An update can change the database, and an older version of Nanook cannot read
the changed database. For this reason, when Nanook starts after such an update,
it first copies the database to `nanook_chat.before-update.db`, next to
`nanook_chat.db`.

To return to the version you ran before the update:

1. Stop Nanook.
2. Move `nanook_chat.db` to another folder. If `nanook_chat.db-wal` and
   `nanook_chat.db-shm` exist, move them too.
3. Rename `nanook_chat.before-update.db` to `nanook_chat.db`. For a version
   before v2.0.0, rename it to `cozy_chat.db`.
4. Check out the older version of Nanook with Git, and start it.

Limits of this copy:

- **It reaches back one update only.** The next update that changes the
  database replaces the copy.
- **Chats and settings from after the update are not in it.** They stay in
  the file you moved in step 2.
- **Character cards are not in it.** They are separate files, and stay as
  they are now.
- **It is not part of a downloaded backup**, and it does not count toward
  **Your data**.

A backup you made before the update is the better way back. This copy is for
when you did not make one.

## What is stored as plain text

Nothing in the data folder is encrypted. Anyone who can read the folder, or a
backup of it, can read:

- your API keys
- your chats
- your personas, character cards and lorebooks
- the addresses of your AI servers

So:

- Keep the data folder and every backup file private.
- Do not commit the data folder to Git. Nanook's `.gitignore` already leaves
  `data/` out.
- Inside Nanook, the full API key is not shown again after you type it. That
  protects against someone who looks at your screen. It does not protect the
  file.

## Run the tests

You need this only if you changed the code and want to check that it still
works.

```bash
uv sync --dev
uv run pytest
```

Install Node.js too. Some tests check Nanook's JavaScript, and they need the
`node` command.

Without Node.js those tests are **skipped, not failed**. A run that reports
success on a computer without Node.js has tested none of that JavaScript. Read
the last line of the output: it must not say "skipped".

---

**Next:** [Troubleshooting](7-troubleshooting.md) lists common problems and
how to fix each one.

Back to the [list of all guides](../README.md#documentation).
