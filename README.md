<div align="center">

# 🎵 Musco

### Your server's soundtrack. Crystal-clear music, zero cost.

**A high-quality Discord music bot powered by Lavalink** — slash commands *and* prefix commands, interactive player buttons, live equalizer, playlists, lyrics & 24/7 mode.

<br>

<a href="https://musco-1vj.pages.dev/">
  <img src="https://img.shields.io/badge/➕%20Add%20Musco%20to%20your%20server-100%25%20Free-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Add Musco to your server" height="48">
</a>

<br><br>

![Python](https://img.shields.io/badge/python-3.11%2B-blue?style=flat-square&logo=python&logoColor=white)
![discord.py](https://img.shields.io/badge/discord.py-2.4%2B-5865F2?style=flat-square&logo=discord&logoColor=white)
![Lavalink](https://img.shields.io/badge/audio-Lavalink-orange?style=flat-square)
![Free](https://img.shields.io/badge/price-free%20forever-brightgreen?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-green?style=flat-square)

[**🚀 Add the bot**](https://musco-1vj.pages.dev/) · [**✨ Features**](#-features) · [**⌨️ Commands**](#️-commands) · [**🛠️ Self-host**](#️-self-hosting-guide) · [**🩺 Troubleshooting**](#-troubleshooting)

</div>

---

## 🚀 Add Musco to your server

> ### Want music in your Discord server? It takes 10 seconds.
>
> 1. 👉 Visit **[musco-1vj.pages.dev](https://musco-1vj.pages.dev/)**
> 2. Click **Add to Discord** and pick your server
> 3. Join a voice channel and type `/play your favourite song` 🎶
>
> **No setup. No hosting. No subscriptions. No premium tiers — Musco is completely free to use.** 💜

Prefer to run it yourself? Jump to the [self-hosting guide](#️-self-hosting-guide).

---

## 📖 Table of contents

- [Features](#-features)
- [Requirements](#-requirements)
- [Self-hosting guide](#️-self-hosting-guide)
- [Configuration](#️-configuration)
- [Commands](#️-commands)
- [Docker](#-docker)
- [Bengali text-to-speech](#️-optional-bengali-text-to-speech)
- [Project structure](#-project-structure)
- [Troubleshooting](#-troubleshooting)
- [Contributing](#-contributing)
- [License](#-license)

---

## ✨ Features

| | |
| --- | --- |
| 🎧 **Lavalink audio engine** | Stable, high-quality playback via [wavelink](https://github.com/PythonistaGuild/Wavelink) |
| 🌐 **Multiple sources** | YouTube, SoundCloud, direct links and Spotify links (resolved through metadata) |
| ⚡ **Dual command styles** | Every command works as a slash command (`/play`) or with a prefix (`+play`, `!play`) |
| 🎛️ **Interactive player** | Pause/resume, skip, stop, repeat, shuffle, autoplay, like, volume, queue & lyrics buttons |
| 🔊 **Live equalizer** | Bass / treble adjustment with one-click reset |
| 📜 **Queue management** | Remove, move, clear, seek, shuffle, and repeat modes (off / track / queue) |
| ❤️ **Favourites & playlists** | Save songs and whole queues per user |
| 🎤 **Lyrics lookup** | Pulled from public lyrics APIs |
| 🌙 **24/7 mode** | Stay in voice all day, with configurable idle / empty-channel disconnect |
| 🔒 **Server allow-list** | Make sure your bot only runs where you want it |
| 🩹 **Voice self-healing** | Auto reconnect, retry/backoff and diagnostics (`/voicetest`, `/voicecheck`) |
| 💬 **Rotating presence** | Custom activity and status text |
| 🗣️ **Bengali TTS** *(optional)* | `/say`, `/voice`, `/phrase` |

---

## 📋 Requirements

> Only needed if you **self-host**. If you just want to use Musco, [add it here](https://musco-1vj.pages.dev/) instead.

| Requirement | Notes |
| --- | --- |
| 🐍 Python **3.11+** | 3.13 is supported (`audioop-lts` is installed automatically) |
| 🎞️ [FFmpeg](https://ffmpeg.org/) | Must be on your `PATH` |
| 📡 [Lavalink](https://github.com/lavalink-devs/Lavalink) server | v4, with the YouTube source plugin if you want YouTube playback |
| 🔑 Discord bot token | Create one in the [Developer Portal](https://discord.com/developers/applications) |
| 🎶 Spotify API credentials *(optional)* | Only used to read track metadata from Spotify links |

**Discord bot setup:** in the Developer Portal, enable the **Message Content Intent** and invite the bot with the `bot` and `applications.commands` scopes plus *Connect*, *Speak*, *Send Messages*, *Embed Links* and *Manage Emojis and Stickers* (used to create the player button icons).

---

## 🛠️ Self-hosting guide

```bash
# 1. Clone
git clone https://github.com/rajdev-m/Musco.git
cd Musco

# 2. Create a virtual environment
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure
cp .env.example .env              # then edit .env (see below)

# 5. Run
python bot.py
```

> 💡 Start your Lavalink server first, and make sure `LAVALINK_URL`, `LAVALINK_PORT` and `LAVALINK_PASSWORD` in `.env` match its `application.yml`.

---

## ⚙️ Configuration

All settings live in `.env`. Copy [`.env.example`](.env.example) and fill it in.

> ⚠️ **Never commit your `.env` file.**

| Variable | Default | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | – | **Required.** Your bot token |
| `GUILD_ID` | *(empty)* | Sync slash commands instantly to one server (handy for development) |
| `ALLOWED_SERVER` | *(empty)* | Restrict the bot to specific servers. Comma/space separated IDs or invite links |
| `BOT_NAME` | `Musco` | Name shown in embeds |
| `BOT_CREDIT` | *(empty)* | Optional credit line shown in `/about` and footers |
| `LAVALINK_URL` / `LAVALINK_PORT` | `127.0.0.1` / `2333` | Lavalink host and port |
| `LAVALINK_PASSWORD` | – | Lavalink password |
| `LAVALINK_SECURE` | `false` | Use `https`/`wss` to reach Lavalink |
| `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` | *(empty)* | Optional, for Spotify link support |
| `COMMAND_PREFIXES` | `+,!` | Comma-separated text-command prefixes |
| `DEFAULT_SEARCH_SOURCE` | `youtube` | Search provider for plain-text queries (e.g. `youtube`, `soundcloud`) |
| `DEFAULT_AUTOPLAY` | `false` | Keep playing related songs when the queue ends |
| `MAX_QUEUE_SIZE` | `500` | Maximum tracks in a queue |
| `MAX_PLAYLIST_ITEMS` | `50` | Maximum tracks imported from a playlist link |
| `IDLE_DISCONNECT_SECONDS` | `300` | Leave after this long with nothing playing |
| `BOT_PRESENCE_MODE` | `rotate` | `rpc`, `think` or `rotate` |
| `BOT_PRESENCE_INTERVAL` | `30` | Seconds between presence switches (min 15) |
| `BOT_STATUS` | `online` | `online`, `idle` or `dnd` |
| `BOT_RPC_TYPE` / `BOT_RPC_TEXT` | `listening` / *(built-in)* | Activity type and text |
| `VOICE_CONNECT_TIMEOUT` / `_ATTEMPTS` / `_BACKOFF` | `12` / `3` / `1.5` | Voice connection tuning |
| `VOICE_DEBUG` | `false` | Verbose voice diagnostics |

---

## ⌨️ Commands

Most commands work both as a slash command (`/play`) and with a text prefix (default `+` or `!`). Run `+help` in Discord for the full list.

| Category | Commands |
| --- | --- |
| ▶️ **Playback** | `play` · `join` · `pause` · `resume` · `skip` · `stop` · `leave` · `seek` |
| 📜 **Queue** | `queue` · `nowplaying` · `clear` · `remove` · `move` · `shuffle` · `repeat` · `autoplay` |
| 🔊 **Audio** | `volume` · `reset` (equalizer) · `247` |
| ❤️ **Favourites** | `favourite add` · `remove` · `list` · `play` |
| 📂 **Playlists** | `playlist save` · `load` · `delete` · `list` |
| ℹ️ **Info & diagnostics** | `about` · `help` · `safety` · `voicetest` · `voicecheck` |
| 🗣️ **Speech** *(optional)* | `say` · `voices` · `voice set` · `voice settings` · `phrase save/play/list/delete` |

---

## 🐳 Docker

```bash
docker build -t musco .
docker run -d --name musco --env-file .env --restart unless-stopped musco
```

Include Bengali TTS in the image:

```bash
docker build --build-arg WITH_TTS=true -t musco .
```

> 💡 If Lavalink runs on the host machine, set `LAVALINK_URL` to an address reachable from inside the container (for example `host.docker.internal`), or run both in a shared Docker network.

---

## 🗣️ Optional: Bengali text-to-speech

The `/say` command uses the [`facebook/mms-tts-ben`](https://huggingface.co/facebook/mms-tts-ben) model. It is optional and heavy (PyTorch), so it is not part of the default install:

```bash
pip install -r requirements-tts.txt
```

The model is downloaded automatically on first use.

---

## 🗂️ Project structure

```text
Musco/
├── bot.py                 # Bot entry point (commands, player, UI)
├── assets/emojis/         # Icons uploaded as custom emojis for player buttons
├── requirements.txt       # Core dependencies
├── requirements-tts.txt   # Optional TTS dependencies
├── Dockerfile
├── .env.example           # Configuration template
└── LICENSE
```

Runtime files such as `favourites.json`, `playlists.json` and `voice_settings.json` are created automatically and are git-ignored.

---

## 🩺 Troubleshooting

| Problem | Fix |
| --- | --- |
| **Slash commands don't appear** | Set `GUILD_ID` for instant sync during development; global sync can take up to an hour. |
| **Bot joins but plays no audio** | Verify Lavalink is running and the host, port and password in `.env` match. Run `/voicecheck` and `/voicetest`. |
| **YouTube tracks fail to load** | Make sure your Lavalink server has a current YouTube source plugin and `yt-dlp` is up to date (`pip install -U yt-dlp`). |
| **Prefix commands don't respond** | Enable the **Message Content Intent** in the Developer Portal. |
| **Player button icons missing** | Grant the bot *Manage Emojis and Stickers* so it can create them on first run. |

---

## 🤝 Contributing

Issues and pull requests are welcome! Please don't include tokens, cookies or server IDs in bug reports or logs.

---

## 📄 License

Released under the [MIT License](LICENSE).

<div align="center">

<br>

**Made with 💜 for music lovers everywhere.**

[**➕ Add Musco to your server — it's free!**](https://musco-1vj.pages.dev/)

⭐ If you like Musco, consider starring the repo!

</div>
