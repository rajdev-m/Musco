import asyncio
import contextlib
import importlib
import json
import logging
import os
import random
import re
import shutil
import socket
import struct
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from http.cookiejar import LoadError
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from typing import Optional, List
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from discord.utils import MISSING
from dotenv import load_dotenv

wavelink = None
try:
    wavelink = importlib.import_module("wavelink")
except Exception:
    wavelink = None

try:
    from wavelink.filters import EqualizerBand as _EqualizerBand
except Exception:
    _EqualizerBand = None

try:
    import spotipy
    from spotipy.oauth2 import SpotifyClientCredentials
except Exception:
    spotipy = None


load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _env_int(name: str, default: int, minimum: Optional[int] = None) -> int:
    """int() on an env var without crashing the boot on a stray space."""
    raw = os.getenv(name)
    try:
        value = int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    if minimum is not None:
        value = max(minimum, value)
    return value


def _env_float(name: str, default: float, minimum: Optional[float] = None) -> float:
    raw = os.getenv(name)
    try:
        value = float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        value = default
    if minimum is not None:
        value = max(minimum, value)
    return value


def _env_flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
guild_id_value = (os.getenv("GUILD_ID") or "").strip()
GUILD_ID = int(guild_id_value) if guild_id_value.isdigit() else 0

DEFAULT_AUTOPLAY = _env_flag("DEFAULT_AUTOPLAY")
MAX_PLAYLIST_ITEMS = _env_int("MAX_PLAYLIST_ITEMS", 50, 1)
IDLE_DISCONNECT_SECONDS = _env_int("IDLE_DISCONNECT_SECONDS", 300, 30)
IO_WORKERS = _env_int("IO_WORKERS", 4, 1)

# Text prefixes. "+" is the documented one; "!" is kept so older habits work.
COMMAND_PREFIXES = [
    item
    for item in (os.getenv("COMMAND_PREFIXES") or "+,!").split(",")
    if item.strip()
] or ["+", "!"]

# -- Safety limits -----------------------------------------------------------
EMPTY_VC_LEAVE = _env_flag("EMPTY_VC_LEAVE", "true")
EMPTY_VC_GRACE = _env_int("EMPTY_VC_GRACE", 30, 0)
PAUSE_TIMEOUT = _env_int("PAUSE_TIMEOUT", 300, 0)
MAX_QUEUE_SIZE = _env_int("MAX_QUEUE_SIZE", 500, 1)
USER_COOLDOWN = _env_float("USER_COOLDOWN", 2.0, 0.0)
WATCHDOG_INTERVAL = 5.0

MIN_AUTO_TRACK_SECONDS = _env_int("MIN_AUTO_TRACK_SECONDS", 45, 0)
MAX_AUTO_TRACK_SECONDS = _env_int("MAX_AUTO_TRACK_SECONDS", 900, 60)

MAX_REPORTED_FAILURES = _env_int("MAX_REPORTED_FAILURES", 3, 1)
MAX_CONSECUTIVE_FAILURES = _env_int("MAX_CONSECUTIVE_FAILURES", 6, 1)
FAILURE_RETRY_DELAY = _env_float("FAILURE_RETRY_DELAY", 0.75, 0.0)

# Voice connect budget per attempt. 12s is enough for a healthy handshake; a
# 20s budget just makes every failure take a minute.
VOICE_CONNECT_TIMEOUT = _env_float("VOICE_CONNECT_TIMEOUT", 12.0, 5.0)
VOICE_CONNECT_ATTEMPTS = _env_int("VOICE_CONNECT_ATTEMPTS", 3, 1)
VOICE_CONNECT_ATTEMPTS = min(6, VOICE_CONNECT_ATTEMPTS)
VOICE_CONNECT_BACKOFF = _env_float("VOICE_CONNECT_BACKOFF", 1.5, 0.0)
VOICE_REGION = (os.getenv("VOICE_REGION") or "").strip()
VOICE_FORCE_AUTO_REGION = _env_flag("VOICE_FORCE_AUTO_REGION", "true")
VOICE_STATE_SETTLE_TIMEOUT = 6.0
VOICE_AUTO_RECOVER = _env_flag("VOICE_AUTO_RECOVER", "true")
VOICE_RECOVER_ON_KICK = _env_flag("VOICE_RECOVER_ON_KICK")
VOICE_DISCONNECT_NOTICE = _env_flag("VOICE_DISCONNECT_NOTICE")
MAX_RECOVERY_FAILURES = _env_int("MAX_RECOVERY_FAILURES", 3, 1)
FORCE_IPV4 = _env_flag("FORCE_IPV4", "true")

# discord.py's own voice reconnector. Kept on by default; turn it off when you
# want every recovery to run through this file's retry path instead.
VOICE_RECONNECT = _env_flag("VOICE_RECONNECT", "true")

# How long the dispatch watchdog waits before forcing the voice update itself.
# Discord normally delivers both payloads inside a second; this only fires when
# the library never dispatched.
VOICE_DISPATCH_GRACE = _env_float("VOICE_DISPATCH_GRACE", 2.5, 0.5)

# How long to wait for a returned client to report itself connected. The
# watchdog can set the connection event a moment before the socket is up.
VOICE_CONNECTED_GRACE = _env_float("VOICE_CONNECTED_GRACE", 2.0, 0.5)

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")

LAVALINK_URL = os.getenv("LAVALINK_URL")
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD")
LAVALINK_PORT = _env_int("LAVALINK_PORT", 2333, 1)
LAVALINK_NAME = os.getenv("LAVALINK_NAME", "musico-lavalink")
LAVALINK_SECURE = _env_flag("LAVALINK_SECURE")
LAVALINK_NODE = None
LAVALINK_HOST = None
LAVALINK_READY = False

DEFAULT_SEARCH_SOURCE = (os.getenv("DEFAULT_SEARCH_SOURCE") or "youtube").strip().lower()

BENGALI_TTS_MODEL = "facebook/mms-tts-ben"
BENGALI_VOICE_NAME = "bn"

TTS_HTTP_HOST = os.getenv("TTS_HTTP_HOST", "127.0.0.1")
TTS_HTTP_PORT = _env_int("TTS_HTTP_PORT", 8765, 1)
TTS_PUBLIC_BASE = (os.getenv("TTS_PUBLIC_BASE") or f"http://{TTS_HTTP_HOST}:{TTS_HTTP_PORT}").rstrip("/")
TTS_DIR = os.path.join(BASE_DIR, ".tts-cache")

PLAYER_EMOJI_DIR = os.path.join(BASE_DIR, "assets", "emojis")
PLAYER_EMOJI_ASSETS = {
    "play": ("musico_play", "66137-blue-play.png"),
    "shuffle": ("musico_shuffle", "43888-blue-shuffle.png"),
    "music": ("musico_music", "721701-music.png"),
    "repeat": ("musico_repeat", "3943-blue-repeat.png"),
    "pause": ("musico_pause", "53672-pause.png"),
    "cd": ("musico_cd", "60263-cd.gif"),
    "skip": ("musico_skip", "skip.png"),
    "stop": ("musico_stop", "stop.png"),
    "queue": ("musico_queue", "queue.png"),
    "like": ("musico_like", "like.png"),
    "volume": ("musico_volume", "volume.png"),
    "effects": ("musico_effects", "effects.png"),
    "history": ("musico_history", "history.png"),
}
FAVOURITES_FILE = os.path.join(BASE_DIR, "favourites.json")
PLAYLISTS_FILE = os.path.join(BASE_DIR, "playlists.json")
VOICE_SETTINGS_FILE = os.path.join(BASE_DIR, "voice_settings.json")

BOT_NAME = (os.getenv("BOT_NAME") or "Musico").strip()
BOT_CREDIT = (os.getenv("BOT_CREDIT") or "").strip()
BOT_CREDIT_TEXT = "A high-quality Discord music bot."

REPEAT_MODES = ("off", "track", "queue")

RPC_TYPES = {
    "listening": discord.ActivityType.listening,
    "playing": discord.ActivityType.playing,
    "watching": discord.ActivityType.watching,
    "competing": discord.ActivityType.competing,
}
BOT_RPC_TYPE = (os.getenv("BOT_RPC_TYPE") or "listening").strip().lower()
BOT_RPC_TEXT = os.getenv(
    "BOT_RPC_TEXT",
    "🎶 High-quality audio • /play or +play • YouTube, Spotify & SoundCloud • Queue, loop, shuffle • 24/7 mode",
).strip()
BOT_THINK_STATUS = (os.getenv("BOT_THINK_STATUS") or "").strip()
BOT_STATUS = (os.getenv("BOT_STATUS") or "online").strip().lower()
if BOT_STATUS not in {"online", "idle", "dnd"}:
    BOT_STATUS = "online"
BOT_PRESENCE_MODE = (os.getenv("BOT_PRESENCE_MODE") or "rotate").strip().lower()
if BOT_PRESENCE_MODE not in {"rpc", "think", "rotate"}:
    BOT_PRESENCE_MODE = "rotate"
BOT_PRESENCE_INTERVAL = _env_int("BOT_PRESENCE_INTERVAL", 30, 15)

ALLOWED_SERVER_ENTRIES = [
    item for item in re.split(r"[,\s]+", os.getenv("ALLOWED_SERVER") or "") if item
]
ALLOWED_GUILD_IDS: set[int] = set()

try:
    _nice = int(os.getenv("BOT_NICE", "5"))
    if _nice and hasattr(os, "nice"):
        os.nice(_nice)
except Exception:
    pass

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("musico")
TTS_MODEL_CACHE = {}
TTS_SYNTHESIS_LOCK = Lock()
PLAYER_EMOJI_CACHE: dict[int, dict[str, discord.PartialEmoji]] = {}
IO_POOL = ThreadPoolExecutor(max_workers=IO_WORKERS)

# Rolling trace of the last voice handshake, so a failure can be read back.
CONNECT_TRACE: deque = deque(maxlen=60)
CONNECT_TRACE_ORIGIN = 0.0

# VOICE_SERVER_UPDATE payloads, captured at the client level.
#
# This is the fix for the hang: wavelink only dispatches from inside its own two
# event handlers, and only when the *other* half has already been stored. If
# either store step is skipped - a library version whose attribute names moved,
# a super() call that raises, an event delivered to a handler that bailed - the
# connection event is never set and connect() runs out its full timeout. Keeping
# our own copy means the dispatch can always be rebuilt from the gateway data
# without depending on library internals.
VOICE_SERVER_EVENTS: dict[int, dict] = {}

USER_COOLDOWNS: dict[int, float] = {}

# voice_settings.json is small but read on nearly every command in a guild with
# no player yet, so it is cached and invalidated on write.
_VOICE_CONFIG_CACHE: dict[int, dict] = {}

if not DISCORD_TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN in .env")

if wavelink is None:
    raise RuntimeError(
        "Wavelink is required. Install it with `pip install -U wavelink` and run a "
        "Lavalink v4 node."
    )

if not (LAVALINK_URL and LAVALINK_PASSWORD):
    raise RuntimeError("Missing LAVALINK_URL / LAVALINK_PASSWORD in .env")

spotify_client = None
if spotipy and SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET:
    spotify_client = spotipy.Spotify(
        client_credentials_manager=SpotifyClientCredentials(
            client_id=SPOTIFY_CLIENT_ID,
            client_secret=SPOTIFY_CLIENT_SECRET,
        )
    )


URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
HTTP_START_RE = re.compile(r"https?://", re.IGNORECASE)
SPOTIFY_URL_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?(track|playlist|album)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
SPOTIFY_URI_RE = re.compile(
    r"spotify:(track|playlist|album):([A-Za-z0-9]+)",
    re.IGNORECASE,
)
MENTION_RE = re.compile(r"<@[!&]?\d+>|<#\d+>|<a?:\w+:\d+>|@\d{15,}")
SLASH_JUNK_RE = re.compile(r"^\s*/play\b[\s:]*(?:query\s*:)?\s*", re.IGNORECASE)
YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YT_ID_IN_URL_RE = re.compile(
    r"(?:[?&]v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})"
)

AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".ogg", ".opus", ".flac", ".m4a", ".aac", ".webm", ".mp4"
}

LAVALINK_RESOLVE_SEM = asyncio.Semaphore(_env_int("LAVALINK_RESOLVE_CONCURRENCY", 5, 1))

LRCLIB_HEADERS = {
    "User-Agent": "MusicoBot/2.0 (discord music bot; lyrics via lrclib)",
    "Accept": "application/json",
    "Connection": "close",
}
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 522, 524}
LYRICS_CACHE: dict = {}
LYRICS_CACHE_TTL = 3600
LYRICS_CACHE_MAX = 200

TRANSIENT_NET_ERRORS = (
    aiohttp.ClientConnectorError,
    aiohttp.ClientOSError,
    aiohttp.ServerDisconnectedError,
    asyncio.TimeoutError,
    ConnectionResetError,
    OSError,
)

DNS_PROBE_PACKET = (
    b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    b"\x07discord\x03com\x00"
    b"\x00\x01\x00\x01"
)


class VoiceConnectError(RuntimeError):
    """Raised when the voice handshake never completed."""


def trace(message: str):
    """Record one handshake step, relative to the last reset."""
    elapsed = time.monotonic() - CONNECT_TRACE_ORIGIN if CONNECT_TRACE_ORIGIN else 0.0
    CONNECT_TRACE.append(f"+{elapsed:6.2f}s  {message}")
    log.debug("voice trace: %s", message)


def trace_reset():
    global CONNECT_TRACE_ORIGIN
    CONNECT_TRACE.clear()
    CONNECT_TRACE_ORIGIN = time.monotonic()


def describe_error(exc: Optional[BaseException]) -> str:
    if exc is None:
        return "unknown"
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def check_cooldown(user_id: int) -> Optional[float]:
    if USER_COOLDOWN <= 0:
        return None

    now = time.monotonic()
    last = USER_COOLDOWNS.get(user_id)
    if last is not None and now - last < USER_COOLDOWN:
        return USER_COOLDOWN - (now - last)

    if len(USER_COOLDOWNS) > 5000:
        USER_COOLDOWNS.clear()
    USER_COOLDOWNS[user_id] = now
    return None


async def guard_cooldown(interaction: discord.Interaction) -> bool:
    remaining = check_cooldown(interaction.user.id)
    if remaining is None:
        return True

    with contextlib.suppress(discord.HTTPException):
        if interaction.response.is_done():
            await interaction.followup.send(
                f"Slow down a moment — try again in {remaining:.1f}s.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                f"Slow down a moment — try again in {remaining:.1f}s.",
                ephemeral=True,
            )
    return False


async def prefix_cooldown(ctx: commands.Context) -> bool:
    remaining = check_cooldown(ctx.author.id)
    if remaining is None:
        return True
    await safe_reply(ctx, f"Slow down a moment — try again in {remaining:.1f}s.")
    return False


async def safe_reply(ctx: commands.Context, message: str):
    with contextlib.suppress(discord.HTTPException):
        await ctx.reply(message, mention_author=False)


# -- DNS layer ---------------------------------------------------------------

async def _resolve_ipv4(host: str, attempts: int = 3) -> List[str]:
    loop = asyncio.get_running_loop()
    last_error: Optional[BaseException] = None

    for attempt in range(attempts):
        try:
            infos = await loop.run_in_executor(
                None,
                partial(
                    socket.getaddrinfo, host, None, socket.AF_INET, socket.SOCK_STREAM
                ),
            )
        except OSError as exc:
            last_error = exc
        else:
            addresses = list(dict.fromkeys(info[4][0] for info in infos))
            if addresses:
                return addresses

        if attempt < attempts - 1:
            await asyncio.sleep(0.4 * (attempt + 1))

    if last_error is not None:
        log.warning(
            "DNS resolution for %s failed: %s", host, describe_error(last_error)
        )
    return []


class IPv4Resolver(aiohttp.abc.AbstractResolver):
    """Resolver that only asks for A records and survives EAI_AGAIN."""

    def __init__(self):
        self._inner: Optional[aiohttp.resolver.ThreadedResolver] = None

    def _get_inner(self) -> aiohttp.resolver.ThreadedResolver:
        if self._inner is None:
            self._inner = aiohttp.resolver.ThreadedResolver()
        return self._inner

    async def resolve(self, host, port=0, family=socket.AF_INET):
        inner = self._get_inner()

        if not FORCE_IPV4:
            return await inner.resolve(host, port, family)

        last_error: Optional[BaseException] = None
        for attempt in range(3):
            try:
                results = await inner.resolve(host, port, socket.AF_INET)
            except OSError as exc:
                last_error = exc
            else:
                if results:
                    return results
            if attempt < 2:
                await asyncio.sleep(0.3 * (attempt + 1))

        try:
            results = await inner.resolve(host, port, socket.AF_UNSPEC)
            if results:
                return results
        except OSError:
            pass

        if last_error is not None:
            raise last_error
        return []

    async def close(self):
        inner = self._inner
        self._inner = None
        if inner is None:
            return
        with contextlib.suppress(Exception):
            await inner.close()


def _build_connector() -> Optional[aiohttp.TCPConnector]:
    try:
        return aiohttp.TCPConnector(
            limit=0,
            family=socket.AF_INET if FORCE_IPV4 else socket.AF_UNSPEC,
            happy_eyeballs_delay=0.25,
            resolver=IPv4Resolver(),
            ttl_dns_cache=300,
        )
    except Exception:
        log.exception("Could not build a custom connector; using the default")
        return None


def _log_resolver_state():
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8") as handle:
            servers = [
                line.split()[1]
                for line in handle
                if line.strip().startswith("nameserver") and len(line.split()) > 1
            ]
    except OSError as exc:
        log.warning("Could not read /etc/resolv.conf: %s", exc)
        return

    if servers:
        log.info("Container nameservers: %s", ", ".join(servers))
    else:
        log.error(
            "No nameservers configured in /etc/resolv.conf. DNS will fail until "
            "the host fixes the container network."
        )


async def _dns_ready(host: str) -> bool:
    return bool(await _resolve_ipv4(host, attempts=2))


# -- Voice client registry ---------------------------------------------------

def _forget_voice_client(guild: discord.Guild):
    """Remove a dead client from every registry discord.py keeps for it.

    ``Guild.voice_client`` is a property that reads ``ConnectionState``'s map,
    not an attribute on the guild. Popping the wrong place left the corpse
    registered, so ``channel.connect()`` saw an existing client, took the
    ``move_to()`` branch and waited on a connection event for a socket that was
    already gone - the exact 20s hang this file used to produce. Both locations
    are cleared here, and the official remover is used when it exists.
    """
    state = getattr(guild, "_state", None)

    remover = getattr(state, "_remove_voice_client", None)
    if callable(remover):
        with contextlib.suppress(Exception):
            remover(guild.id)

    for holder in (state, guild):
        store = getattr(holder, "_voice_clients", None)
        if isinstance(store, dict):
            with contextlib.suppress(Exception):
                store.pop(guild.id, None)


def captured_endpoint(client) -> Optional[str]:
    """Read the voice endpoint this session was handed.

    Falls back to the client-level capture, so the endpoint survives even when
    the library never stored it on the player.
    """
    if client is not None:
        state = getattr(client, "_voice_state", None) or {}
        event = state.get("event") or {}
        endpoint = event.get("endpoint")
        if isinstance(endpoint, str) and endpoint:
            return endpoint

        guild = getattr(client, "guild", None)
        if guild is not None:
            event = VOICE_SERVER_EVENTS.get(guild.id) or {}
            endpoint = event.get("endpoint")
            if isinstance(endpoint, str) and endpoint:
                return endpoint
    return None


# -- Network probes ----------------------------------------------------------

async def _tcp_probe(host: str, port: int = 443, timeout: float = 6.0) -> Optional[float]:
    start = time.monotonic()
    writer = None
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception:
        return None
    finally:
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
    return (time.monotonic() - start) * 1000


async def probe_endpoint(endpoint: Optional[str], timeout: float = 4.0):
    """TCP-probe a voice endpoint. Returns (milliseconds or None, host:port)."""
    if not endpoint:
        return None, None
    host, _, port_text = endpoint.rpartition(":")
    if not host:
        host, port_text = endpoint, "443"
    try:
        port = int(port_text)
    except ValueError:
        return None, endpoint
    return await _tcp_probe(host, port, timeout=timeout), endpoint


class _UdpProbe(asyncio.DatagramProtocol):
    def __init__(self):
        self.received = asyncio.Event()
        self.error: Optional[BaseException] = None

    def datagram_received(self, data, addr):
        self.received.set()

    def error_received(self, exc):
        self.error = exc
        self.received.set()


async def _udp_probe(host: str, port: int, timeout: float = 5.0) -> Optional[float]:
    """Send a DNS query over UDP and wait for any reply.

    Proves UDP egress to an arbitrary host. It does not prove the high port
    range Discord voice uses is open - use :func:`_udp_voice_probe` for that.
    """
    loop = asyncio.get_running_loop()
    protocol = _UdpProbe()
    start = time.monotonic()

    try:
        transport, _ = await asyncio.wait_for(
            loop.create_datagram_endpoint(lambda: protocol, remote_addr=(host, port)),
            timeout=timeout,
        )
    except Exception:
        return None

    try:
        transport.sendto(DNS_PROBE_PACKET)
        await asyncio.wait_for(protocol.received.wait(), timeout)
        if protocol.error is not None:
            return None
        return (time.monotonic() - start) * 1000
    except asyncio.TimeoutError:
        return None
    finally:
        transport.close()


def _ip_discovery_packet(ssrc: int, port: int) -> bytes:
    """74-byte IP-discovery request, the same shape Discord's client sends."""
    return (
        struct.pack(">HHI", 0x1, 70, ssrc)
        + b"\x00" * 64
        + struct.pack(">H", port)
        + b"\x00" * 2
    )


async def _udp_voice_probe(host: str, port: int, timeout: float = 4.0) -> Optional[float]:
    """IP-discovery round trip against a real voice host.

    This is the only probe that actually exercises what a voice session needs:
    a datagram to a high port on Discord's media network, and a reply back.
    """
    loop = asyncio.get_running_loop()
    protocol = _UdpProbe()
    start = time.monotonic()

    try:
        transport, _ = await asyncio.wait_for(
            loop.create_datagram_endpoint(lambda: protocol, remote_addr=(host, port)),
            timeout=timeout,
        )
    except Exception:
        return None

    try:
        transport.sendto(_ip_discovery_packet(random.getrandbits(32), port))
        await asyncio.wait_for(protocol.received.wait(), timeout)
        if protocol.error is not None:
            return None
        return (time.monotonic() - start) * 1000
    except asyncio.TimeoutError:
        return None
    finally:
        transport.close()


def captured_udp_target(client) -> tuple[Optional[str], Optional[int]]:
    """The UDP ip/port the voice websocket handed us, once it got that far."""
    connection = getattr(client, "_connection", None)
    ip = getattr(connection, "ip", None)
    port = getattr(connection, "port", None)
    if ip and port:
        return ip, port
    return None, None


async def _net_probe() -> List[str]:
    lines = []

    addresses = await _resolve_ipv4("discord.com", attempts=2)
    lines.append(f"DNS discord.com: {', '.join(addresses) if addresses else 'FAILED'}")

    tcp = await _tcp_probe("discord.com", 443)
    lines.append(f"TCP 443 discord.com: {f'{tcp:.0f}ms' if tcp else 'FAILED'}")

    for port in (8443, 2053):
        ms = await _tcp_probe("discord.media", port)
        lines.append(f"TCP {port} discord.media: {f'{ms:.0f}ms' if ms else 'FAILED'}")

    udp = await _udp_probe("1.1.1.1", 53)
    lines.append(f"UDP 53 1.1.1.1: {f'{udp:.0f}ms' if udp else 'NO REPLY'}")

    return lines


async def _voice_media_probe(client) -> Optional[str]:
    """UDP probe against this session's actual voice media port."""
    ip, port = captured_udp_target(client)
    if not ip or not port:
        return None
    ms = await _udp_voice_probe(ip, port)
    if ms is None:
        return f"UDP {port} {ip}: NO REPLY (voice media blocked or host unreachable)"
    return f"UDP {port} {ip}: {ms:.0f}ms"


def _lyrics_cache_get(key: str):
    entry = LYRICS_CACHE.get(key)
    if not entry:
        return None
    stored, value = entry
    if time.time() - stored > LYRICS_CACHE_TTL:
        LYRICS_CACHE.pop(key, None)
        return None
    return value


def _lyrics_cache_put(key: str, value: str):
    if len(LYRICS_CACHE) >= LYRICS_CACHE_MAX:
        LYRICS_CACHE.clear()
    LYRICS_CACHE[key] = (time.time(), value)


def _lyrics_get_json(url: str, timeout: float = 12.0):
    request = urllib.request.Request(url, headers=LRCLIB_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def _split_artist_title(title: str):
    cleaned = re.sub(r"\(.*?\)|\[.*?\]", " ", title or "")
    parts = re.split(r"\s+-\s+", cleaned.strip(), maxsplit=1)
    if len(parts) == 2 and all(part.strip() for part in parts):
        return parts[0].strip(), parts[1].strip()
    return None, None


def _interpolate_plain_lyrics(plain: str, duration: Optional[int]) -> str:
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    if not lines:
        return ""
    interval = max(2.0, float(duration or 180) / max(len(lines), 1))
    return "\n".join(
        f"[{int(index * interval // 60):02}:{index * interval % 60:05.2f}]{line}"
        for index, line in enumerate(lines)
    )


def _lookup_lrclib(title: str, duration: Optional[int]) -> Optional[str]:
    cleaned = re.sub(
        r"\(.*?\)|\[.*?\]|official(?: music video| audio| video)?|lyrics?|\bhd\b|\b4k\b",
        " ",
        title or "",
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")

    artist, track = _split_artist_title(title)
    requests = []
    if artist and track:
        requests.append(
            (
                "https://lrclib.net/api/get?"
                + urlencode({"artist_name": artist, "track_name": track}),
                True,
            )
        )
    for candidate in dict.fromkeys((title, cleaned)):
        if candidate and candidate.strip():
            requests.append(
                ("https://lrclib.net/api/search?" + urlencode({"q": candidate}), False)
            )

    plain = None
    for url, is_exact in requests:
        try:
            data = _lyrics_get_json(url)
        except HTTPError as exc:
            if exc.code in {400, 404}:
                continue
            raise
        results = data if isinstance(data, list) else [data]

        for result in results:
            if not isinstance(result, dict) or result.get("instrumental"):
                continue
            if result.get("syncedLyrics"):
                return result["syncedLyrics"]
            if not plain and result.get("plainLyrics"):
                plain = result["plainLyrics"]

        if plain:
            break

    if plain:
        return _interpolate_plain_lyrics(plain, duration)
    return None


def _lookup_lyrics_ovh(title: str, duration: Optional[int]) -> Optional[str]:
    artist, track = _split_artist_title(title)
    if not artist or not track:
        return None
    url = (
        "https://api.lyrics.ovh/v1/"
        + urllib.parse.quote(artist, safe="")
        + "/"
        + urllib.parse.quote(track, safe="")
    )
    try:
        data = _lyrics_get_json(url)
    except HTTPError as exc:
        if exc.code in {400, 404}:
            return None
        raise
    lyrics = (data or {}).get("lyrics")
    if not lyrics:
        return None
    return _interpolate_plain_lyrics(lyrics, duration)


def _fetch_lyrics_sync(title: str, duration: Optional[int]) -> Optional[str]:
    error: Optional[Exception] = None

    try:
        found = _lookup_lrclib(title, duration)
        if found:
            return found
    except (HTTPError, URLError, OSError, ValueError) as exc:
        error = exc

    try:
        found = _lookup_lyrics_ovh(title, duration)
        if found:
            return found
    except (HTTPError, URLError, OSError, ValueError) as exc:
        error = error or exc

    if error:
        raise error
    return None


def _parse_lyrics(raw: Optional[str]):
    if not raw:
        return []
    lines = []
    for line in raw.splitlines():
        match = re.match(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)", line)
        if match:
            minutes, seconds, text = match.groups()
            lines.append((int(minutes) * 60 + float(seconds), text.strip()))
    return sorted(lines)


async def fetch_synced_lyrics(title: str, duration: Optional[int] = None):
    loop = asyncio.get_running_loop()
    cache_key = (history_key(f"{title}|{duration or 0}") or (title or "")).lower()

    cached = _lyrics_cache_get(cache_key)
    if cached is not None:
        return _parse_lyrics(cached)

    last_error: Optional[Exception] = None
    for attempt in range(4):
        try:
            raw = await loop.run_in_executor(None, _fetch_lyrics_sync, title, duration)
            _lyrics_cache_put(cache_key, raw or "")
            return _parse_lyrics(raw)
        except HTTPError as exc:
            last_error = exc
            if exc.code not in RETRYABLE_STATUS:
                raise RuntimeError(
                    f"The lyrics service answered HTTP {exc.code} for this song."
                ) from exc
        except (URLError, OSError) as exc:
            last_error = exc

        if attempt < 3:
            await asyncio.sleep((2 ** attempt) + random.uniform(0, 0.6))

    raise RuntimeError(
        "The lyrics service is not responding right now. Try again in a moment."
    ) from last_error


def is_url(text: str) -> bool:
    return bool(text and URL_RE.match(text.strip()))


def is_spotify_link(text: str) -> bool:
    if not text:
        return False
    return bool(SPOTIFY_URL_RE.search(text) or SPOTIFY_URI_RE.search(text))


def spotify_kind_id(text: str):
    m = SPOTIFY_URL_RE.search(text) or SPOTIFY_URI_RE.search(text)
    if not m:
        return None, None
    return m.group(1).lower(), m.group(2)


def is_youtube_host(host: str) -> bool:
    host = (host or "").lower().split(":")[0]
    return (
        host == "youtu.be"
        or host == "youtube.com"
        or host.endswith(".youtube.com")
        or host.endswith(".youtube-nocookie.com")
    )


def is_youtube_url(url: str) -> bool:
    try:
        return is_youtube_host(urlparse(url).netloc)
    except ValueError:
        return False


def normalize_youtube_url(url: str) -> Optional[str]:
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if not is_youtube_host(parsed.netloc):
        return None

    host = parsed.netloc.lower()
    path = parsed.path or ""
    params = parse_qs(parsed.query)
    video_id = None
    looks_like_video_link = False

    if host.endswith("youtu.be"):
        looks_like_video_link = True
        video_id = path.strip("/").split("/")[0] if path.strip("/") else ""
    elif path.startswith("/watch"):
        looks_like_video_link = True
        video_id = (params.get("v") or [""])[0]
    else:
        match = re.match(r"^/(?:shorts|embed|live|v)/([^/?#]+)", path)
        if match:
            looks_like_video_link = True
            video_id = match.group(1)

    if video_id and not YT_VIDEO_ID_RE.match(video_id):
        video_id = None

    playlist_id = (params.get("list") or [""])[0]
    if playlist_id and not re.fullmatch(r"[A-Za-z0-9_-]{10,}", playlist_id):
        playlist_id = ""

    if video_id and playlist_id:
        return f"https://www.youtube.com/watch?v={video_id}&list={playlist_id}"
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    if playlist_id and path.startswith("/playlist"):
        return f"https://www.youtube.com/playlist?list={playlist_id}"
    if playlist_id and looks_like_video_link:
        return f"https://www.youtube.com/playlist?list={playlist_id}"
    if looks_like_video_link:
        raise RuntimeError("That YouTube link is incomplete or invalid.")
    return url


def clean_query(raw: Optional[str]) -> str:
    text = (raw or "").strip()
    text = MENTION_RE.sub(" ", text)

    starts = [m.start() for m in HTTP_START_RE.finditer(text)]
    if starts:
        candidate = re.split(r"[\s<>\"']", text[starts[-1]:], maxsplit=1)[0]
        candidate = candidate.rstrip(".,;)]}")
        normalized = normalize_youtube_url(candidate)
        return normalized or candidate

    text = SLASH_JUNK_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip().strip("<>").strip()
    if not text:
        raise RuntimeError("Give me a song name or a link.")
    return text


def clean_search_title(title: str) -> str:
    cleaned = re.sub(
        r"\(.*?\)|\[.*?\]|official(?: music video| audio| video)?|lyrics?|\bhd\b|\b4k\b",
        " ",
        title or "",
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    return cleaned or (title or "")


def soundcloud_search_terms(title: str) -> List[str]:
    if not title or is_url(title):
        return []
    base = re.sub(r"\(.*?\)|\[.*?\]", " ", title)
    first_part = re.split(r"[|•·]", base)[0]
    variants = [first_part, base, clean_search_title(title)]
    terms = []
    for variant in variants:
        words = re.findall(r"[\w']+", variant, flags=re.UNICODE)
        for count in (8, 4):
            term = " ".join(words[:count]).strip()
            if term and term not in terms:
                terms.append(term)
    return terms[:5]


def trim(text: str, size: int = 80) -> str:
    if not text:
        return "Unknown"
    if len(text) <= size:
        return text
    if size <= 3:
        return text[:size]
    return text[: size - 3] + "..."


def escape(text: str) -> str:
    return discord.utils.escape_markdown(text or "Unknown")


async def log_interaction_error(
    interaction: discord.Interaction, error: Exception, context: str
):
    original = getattr(error, "original", error)
    log.error(
        "%s: %s",
        context,
        describe_error(original),
        exc_info=(type(original), original, original.__traceback__),
    )
    message = "Something went wrong while handling this command. Please try again."
    if isinstance(original, RuntimeError):
        message = trim(str(original), 180)

    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(message, ephemeral=True)
        else:
            await interaction.edit_original_response(
                content=message,
                embed=None,
                view=None,
            )
    except discord.NotFound:
        log.warning("Interaction expired before its error could be reported")
    except discord.HTTPException:
        log.exception("Could not report the interaction error")


async def report_view_error(
    interaction: discord.Interaction,
    error: Exception,
    context: str,
):
    original = getattr(error, "original", error)
    log.error(
        "%s: %s",
        context,
        describe_error(original),
        exc_info=(type(original), original, original.__traceback__),
    )
    message = "Something went wrong. Please try again."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        log.exception("Could not report the component interaction error")


def format_duration(seconds: Optional[int]) -> str:
    if not seconds:
        return "Unknown/live"

    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)

    if h:
        return f"{h}:{m:02}:{s:02}"
    return f"{m}:{s:02}"


def format_clock(seconds: Optional[float]) -> str:
    try:
        total = max(0, int(float(seconds or 0)))
    except (TypeError, ValueError):
        total = 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02}:{s:02}"
    return f"{m}:{s:02}"


def history_key(text: Optional[str]) -> Optional[str]:
    if not text:
        return None

    text = text.lower().strip()
    text = re.sub(r"[?&]list=[^&]+", "", text)
    text = re.sub(r"[?&]index=\d+", "", text)
    text = re.sub(r"\s+", " ", text)

    return text[:250] if text else None


def build_bands(pairs):
    if _EqualizerBand is not None:
        try:
            return [_EqualizerBand(band=band, gain=gain) for band, gain in pairs]
        except Exception:
            pass
    return [{"band": band, "gain": gain} for band, gain in pairs]


@dataclass
class Track:
    title: str
    query: str
    requester_id: int
    requester_name: str
    webpage_url: Optional[str] = None
    duration: Optional[int] = None
    thumbnail: Optional[str] = None
    platform: str = "YouTube"
    source_id: Optional[str] = None
    autoplay: bool = False
    temporary_file: Optional[str] = None
    lavalink_track: Optional[object] = None


def track_from_playable(playable, requester: discord.abc.User) -> Track:
    source = str(getattr(playable, "source", "") or "").lower()
    if source.startswith("youtube"):
        platform = "YouTube"
    elif source.startswith("soundcloud"):
        platform = "SoundCloud"
    elif source.startswith("http"):
        platform = "Direct link"
    else:
        platform = source.title() or "Lavalink"

    length = int(getattr(playable, "length", 0) or 0)
    identifier = getattr(playable, "identifier", None)
    uri = getattr(playable, "uri", None)

    return Track(
        title=str(getattr(playable, "title", None) or "Unknown"),
        query=uri or identifier or "Unknown",
        requester_id=requester.id,
        requester_name=requester.display_name,
        webpage_url=uri,
        duration=int(length / 1000) if length else None,
        thumbnail=getattr(playable, "artwork", None),
        platform=platform,
        source_id=identifier if platform == "YouTube" else None,
        lavalink_track=playable,
    )


def is_playable(candidate) -> bool:
    return bool(candidate is not None and hasattr(candidate, "encoded"))


def playables_of(result) -> List[object]:
    if result is None:
        return []

    if isinstance(result, wavelink.Playlist):
        return [p for p in result.tracks if is_playable(p)]

    if isinstance(result, (list, tuple)):
        return [p for p in result if is_playable(p)]

    tracks = getattr(result, "tracks", None)
    if tracks:
        return [p for p in tracks if is_playable(p)]

    return [result] if is_playable(result) else []


def first_playable(result):
    found = playables_of(result)
    return found[0] if found else None


def pick_reasonable(candidates: List[object]):
    for playable in candidates:
        length = int(getattr(playable, "length", 0) or 0) / 1000
        if not length:
            return playable
        if MIN_AUTO_TRACK_SECONDS <= length <= MAX_AUTO_TRACK_SECONDS:
            return playable
    return candidates[0] if candidates else None


def node_status_name(node) -> str:
    status = getattr(node, "status", None)
    return str(getattr(status, "name", status) or "UNKNOWN").upper()


async def node_search(query: str, source=None, timeout: float = 10.0):
    if not lavalink_node_online():
        raise RuntimeError("The music backend (Lavalink) is offline right now.")

    last_error: Optional[BaseException] = None
    for attempt in (1, 2):
        try:
            async with LAVALINK_RESOLVE_SEM:
                return await asyncio.wait_for(
                    wavelink.Playable.search(query, source=source), timeout=timeout
                )
        except TRANSIENT_NET_ERRORS as exc:
            last_error = exc
            if attempt == 1:
                await asyncio.sleep(0.4)
                continue
            raise

    if last_error is not None:
        raise last_error
    raise RuntimeError("The music backend did not answer.")


async def search_tracks(query: str, requester: discord.abc.User) -> List[Track]:
    query = clean_query(query)

    if is_url(query):
        found = playables_of(await node_search(query, timeout=10))
        if not found:
            raise RuntimeError("Nothing playable was found at that link.")
        return [
            track_from_playable(p, requester)
            for p in found[:MAX_PLAYLIST_ITEMS]
        ]

    if query.startswith(("ytsearch", "ytmsearch", "scsearch")):
        prefix, _, term = query.partition(":")
        source = {
            "ytsearch": wavelink.TrackSource.YouTube,
            "ytmsearch": wavelink.TrackSource.YouTubeMusic,
            "scsearch": wavelink.TrackSource.SoundCloud,
        }[prefix]
        term = term.strip()
    else:
        term = query
        source = (
            wavelink.TrackSource.SoundCloud
            if DEFAULT_SEARCH_SOURCE.startswith("soundcloud")
            else wavelink.TrackSource.YouTube
        )

    if not term:
        raise RuntimeError("Give me a song name or a link.")

    sources = [source]
    if source is not wavelink.TrackSource.SoundCloud:
        sources.append(wavelink.TrackSource.SoundCloud)

    results = await asyncio.gather(
        *(node_search(term, source=each, timeout=8) for each in sources),
        return_exceptions=True,
    )

    candidates: List[object] = []
    for result in results:
        if isinstance(result, BaseException):
            log.warning("Node search failed for %r: %s", term, describe_error(result))
            continue
        candidates.extend(playables_of(result))

    playable = pick_reasonable(candidates)

    if playable is None:
        raise RuntimeError(f"No results found for **{escape(trim(term, 60))}**.")

    return [track_from_playable(playable, requester)]


async def spotify_to_tracks(query: str, requester: discord.abc.User) -> List[Track]:
    if not spotify_client:
        raise RuntimeError(
            "Spotify support is not configured. Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to .env"
        )

    kind, sp_id = spotify_kind_id(query)
    if not kind or not sp_id:
        raise RuntimeError("Invalid Spotify link.")

    loop = asyncio.get_running_loop()

    def run_spotify():
        raw_tracks = []

        if kind == "track":
            raw_tracks.append(spotify_client.track(sp_id))

        elif kind == "playlist":
            results = spotify_client.playlist_items(
                sp_id,
                limit=100,
                additional_types=("track",),
            )

            while results and len(raw_tracks) < MAX_PLAYLIST_ITEMS:
                for item in results.get("items", []):
                    track = item.get("track")
                    if track and track.get("type") == "track":
                        raw_tracks.append(track)

                    if len(raw_tracks) >= MAX_PLAYLIST_ITEMS:
                        break

                if len(raw_tracks) >= MAX_PLAYLIST_ITEMS or not results.get("next"):
                    break

                results = spotify_client.next(results)

        elif kind == "album":
            results = spotify_client.album_tracks(sp_id, limit=50)

            while results and len(raw_tracks) < MAX_PLAYLIST_ITEMS:
                for track in results.get("items", []):
                    if track:
                        raw_tracks.append(track)

                    if len(raw_tracks) >= MAX_PLAYLIST_ITEMS:
                        break

                if len(raw_tracks) >= MAX_PLAYLIST_ITEMS or not results.get("next"):
                    break

                results = spotify_client.next(results)

        else:
            raise RuntimeError("Unsupported Spotify type.")

        return raw_tracks

    raw_tracks = await loop.run_in_executor(IO_POOL, run_spotify)

    tracks = []

    for item in raw_tracks:
        artists = ", ".join(a["name"] for a in item.get("artists", [])) or "Unknown Artist"
        title = item.get("name") or "Unknown Title"

        duration = item.get("duration_ms")
        if duration:
            duration = int(duration / 1000)

        tracks.append(
            Track(
                title=f"{artists} - {title}",
                query=f"{artists} - {title} official audio",
                requester_id=requester.id,
                requester_name=requester.display_name,
                webpage_url=(item.get("external_urls") or {}).get("spotify"),
                duration=duration,
                platform="Spotify → YouTube",
            )
        )

    if not tracks:
        raise RuntimeError("No Spotify tracks found.")

    await warm_playables(tracks)

    return tracks


async def warm_playables(tracks: List[Track], limit: int = 25):
    async def one(track: Track):
        if track.lavalink_track is not None or not track.query:
            return
        try:
            playable = first_playable(
                await node_search(
                    track.query,
                    source=wavelink.TrackSource.YouTube,
                    timeout=8,
                )
            )
            if playable is not None:
                track.lavalink_track = playable
        except Exception:
            pass

    await asyncio.gather(
        *(one(t) for t in tracks[:limit]),
        return_exceptions=True,
    )


async def create_tracks(
    query: Optional[str],
    file: Optional[discord.Attachment],
    requester: discord.abc.User,
) -> List[Track]:
    tracks: List[Track] = []

    if file:
        filename = file.filename or "uploaded-audio"
        lower = filename.lower()
        ext_ok = any(lower.endswith(ext) for ext in AUDIO_EXTENSIONS)
        content_type_ok = file.content_type and (
            file.content_type.startswith("audio/")
            or file.content_type.startswith("video/")
        )

        if not ext_ok and not content_type_ok:
            raise RuntimeError("Please upload a valid audio/video file.")

        tracks.append(
            Track(
                title=filename,
                query=file.url,
                requester_id=requester.id,
                requester_name=requester.display_name,
                webpage_url=file.url,
                duration=None,
                platform="Discord File",
            )
        )

    if query and query.strip():
        query = clean_query(query)
        if is_spotify_link(query):
            tracks.extend(await spotify_to_tracks(query, requester))
        else:
            tracks.extend(await search_tracks(query, requester))

    return tracks


# -- TTS file server ---------------------------------------------------------

class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass


def _start_tts_server():
    os.makedirs(TTS_DIR, exist_ok=True)
    handler = partial(_QuietHandler, directory=TTS_DIR)
    server = ThreadingHTTPServer((TTS_HTTP_HOST, TTS_HTTP_PORT), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _prune_tts_files(max_age: float = 3 * 3600):
    try:
        os.makedirs(TTS_DIR, exist_ok=True)
        now = time.time()
        for name in os.listdir(TTS_DIR):
            path = os.path.join(TTS_DIR, name)
            try:
                if os.path.isfile(path) and now - os.path.getmtime(path) > max_age:
                    os.remove(path)
            except OSError:
                pass
    except OSError:
        pass


# -- Wavelink player ---------------------------------------------------------
class LavalinkPlayer(wavelink.Player):
    """wavelink Player with the voice handshake made self-sufficient.

    The library sets its connection event from inside its own two event
    handlers, and only if the *other* payload is already stored. Anything that
    interrupts that chain - a renamed attribute, a raising super() call, an
    event delivered to a handler that returned early - leaves the event unset
    and ``connect()`` runs out its whole timeout with no error to show.

    This subclass keeps its own copy of the server payload, so the voice update
    can always be rebuilt and pushed to the node directly. A watchdog forces it
    when the library has not dispatched after a short grace period, and sets the
    event itself so connect() returns instead of hanging.
    """

    async def connect(
        self,
        *,
        timeout: float = 60.0,
        reconnect: bool = True,
        self_deaf: bool = False,
        self_mute: bool = False,
    ):
        watchdog = asyncio.create_task(self._handshake_watchdog(timeout))
        try:
            await super().connect(
                timeout=timeout,
                reconnect=reconnect,
                self_deaf=self_deaf,
                self_mute=self_mute,
            )
        finally:
            if not watchdog.done():
                watchdog.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watchdog

    async def on_voice_state_update(self, data):
        session_id = (data or {}).get("session_id")
        channel_id = (data or {}).get("channel_id")
        trace(
            "VOICE_STATE_UPDATE received "
            f"(session_id={session_id or 'none'}, channel_id={channel_id or 'none'})"
        )
        try:
            await super().on_voice_state_update(data)
        except Exception as exc:
            trace(f"super().on_voice_state_update raised: {describe_error(exc)}")
        await self._reconcile_voice_state()

    async def on_voice_server_update(self, data):
        endpoint = (data or {}).get("endpoint")
        trace(f"VOICE_SERVER_UPDATE received (endpoint={endpoint or 'none'})")
        try:
            await super().on_voice_server_update(data)
        except Exception as exc:
            trace(f"super().on_voice_server_update raised: {describe_error(exc)}")
        await self._reconcile_voice_state()

    def _seed_voice_state(self) -> dict:
        """Return ``_voice_state`` with both halves filled in where possible."""
        state = getattr(self, "_voice_state", None)
        if not isinstance(state, dict):
            state = {}
            with contextlib.suppress(Exception):
                self._voice_state = state

        if not state.get("event"):
            captured = VOICE_SERVER_EVENTS.get(self.guild.id)
            if captured:
                state["event"] = captured

        if not state.get("session_id"):
            me = self.guild.me
            voice = getattr(me, "voice", None) if me else None
            if voice is not None and voice.session_id:
                state["session_id"] = voice.session_id
                if voice.channel is not None:
                    state["channel_id"] = voice.channel.id

        return state

    async def _reconcile_voice_state(self, delay: float = 0.45):
        event = getattr(self, "_connection_event", None)
        if event is None or event.is_set():
            return

        if delay:
            await asyncio.sleep(delay)

        event = getattr(self, "_connection_event", None)
        if event is None or event.is_set():
            return

        dispatch = getattr(self, "_dispatch_voice_update", None)
        if dispatch is None:
            trace("wavelink exposes no _dispatch_voice_update; nothing to do")
            return

        state = self._seed_voice_state()
        has_state = bool(state.get("session_id") and state.get("channel_id"))
        has_event = bool(state.get("event"))

        if not has_state or not has_event:
            missing = "server update" if has_state else "voice state"
            trace(f"waiting on the other half ({missing} missing)")
            return

        marker = (state.get("session_id"), (state.get("event") or {}).get("token"))
        if getattr(self, "_last_dispatched_pair", None) == marker:
            return
        self._last_dispatched_pair = marker

        trace("both halves present; dispatching to the node")
        try:
            await dispatch()
        except Exception as exc:
            trace(f"dispatch failed: {describe_error(exc)}")
        else:
            trace("dispatch returned")

    async def _force_voice_update(self) -> bool:
        """Send the voiceUpdate op to the node ourselves. True when sent."""
        state = self._seed_voice_state()
        session_id = state.get("session_id")
        event = state.get("event") or {}
        channel_id = state.get("channel_id")
        endpoint = event.get("endpoint")
        token = event.get("token")

        if not (session_id and channel_id and endpoint and token):
            return False

        node = getattr(self, "node", None)
        if node is None:
            return False

        sender = getattr(node, "send_message", None) or getattr(node, "_send_message", None)
        if sender is None:
            return False

        payload = {
            "op": "voiceUpdate",
            "guildId": str(self.guild.id),
            "sessionId": session_id,
            "event": {
                "token": token,
                "endpoint": endpoint,
                "guild_id": str(self.guild.id),
            },
        }
        await sender(payload)
        return True

    async def _handshake_watchdog(self, budget: float):
        """Force the dispatch when the library has not done it in time."""
        deadline = time.monotonic() + max(1.0, budget)
        forced = 0

        await asyncio.sleep(min(VOICE_DISPATCH_GRACE, max(0.5, budget / 2)))

        while time.monotonic() < deadline:
            event = getattr(self, "_connection_event", None)
            if event is None or event.is_set():
                return

            if forced < 2:
                try:
                    sent = await self._force_voice_update()
                except Exception as exc:
                    trace(f"forced dispatch failed: {describe_error(exc)}")
                    sent = False

                if sent:
                    forced += 1
                    trace(f"forced voice update sent ({forced})")
                    await asyncio.sleep(0.75)
                    event = getattr(self, "_connection_event", None)
                    if event is not None and not event.is_set():
                        # The op is on the wire; believing the session is up is
                        # better than waiting out the timeout. play() verifies it.
                        event.set()
                        trace("connection event set manually")
                        return

            await asyncio.sleep(0.75)


class MusicBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        intents.message_content = True

        if not intents.voice_states:
            raise RuntimeError(
                "The voice_states intent is required for voice playback."
            )

        super().__init__(
            command_prefix=commands.when_mentioned_or(*COMMAND_PREFIXES),
            intents=intents,
            help_command=None,
            case_insensitive=True,
            strip_after_prefix=True,
        )

        self.synced_once = False
        self.persistent_view_guild_ids: set[int] = set()
        self.tts_server = None
        # Guards the one-time startup sweep of voice sessions left over from a
        # previous process. Reset only by a full restart.
        self._voice_swept = False

    def register_persistent_views(self, guild_id: int):
        if guild_id in self.persistent_view_guild_ids:
            return

        self.add_view(MusicControls(guild_id))
        self.add_view(CompactMusicControls(guild_id))
        self.persistent_view_guild_ids.add(guild_id)

    async def _async_setup_hook(self):
        if self.http.connector is MISSING:
            connector = _build_connector()
            if connector is not None:
                self.http.connector = connector

        await super()._async_setup_hook()

    async def setup_hook(self):
        global LAVALINK_NODE, LAVALINK_READY, LAVALINK_HOST

        _log_resolver_state()
        log.info("Text command prefixes: %s", ", ".join(repr(p) for p in COMMAND_PREFIXES))
        log.info(
            "Voice handshake config: %s attempt(s), %ss timeout, %ss backoff, "
            "dispatch_grace=%ss, connected_grace=%ss, reconnect=%s, region=%s, "
            "force_auto_region=%s, ipv4_only=%s, auto_recover=%s, recover_on_kick=%s",
            VOICE_CONNECT_ATTEMPTS,
            VOICE_CONNECT_TIMEOUT,
            VOICE_CONNECT_BACKOFF,
            VOICE_DISPATCH_GRACE,
            VOICE_CONNECTED_GRACE,
            VOICE_RECONNECT,
            VOICE_REGION or "auto",
            VOICE_FORCE_AUTO_REGION,
            FORCE_IPV4,
            VOICE_AUTO_RECOVER,
            VOICE_RECOVER_ON_KICK,
        )
        log.info(
            "Safety config: empty_vc_leave=%s (grace %ss), pause_timeout=%ss, "
            "queue_cap=%s, cooldown=%ss, max_recovery_failures=%s",
            EMPTY_VC_LEAVE,
            EMPTY_VC_GRACE,
            PAUSE_TIMEOUT or "off",
            MAX_QUEUE_SIZE,
            USER_COOLDOWN,
            MAX_RECOVERY_FAILURES,
        )

        loop = asyncio.get_running_loop()
        try:
            self.tts_server = await loop.run_in_executor(None, _start_tts_server)
            log.info("TTS file server on %s (public: %s)", TTS_HTTP_HOST, TTS_PUBLIC_BASE)
        except OSError as exc:
            log.warning("Could not start the TTS file server on %s:%s (%s)", TTS_HTTP_HOST, TTS_HTTP_PORT, exc)

        _prune_tts_files()

        raw_url = LAVALINK_URL.strip()
        if raw_url.startswith(("http://", "https://")):
            parsed_node = urlparse(raw_url)
            node_uri = raw_url
            if parsed_node.port is None and os.getenv("LAVALINK_PORT"):
                node_uri = f"{parsed_node.scheme}://{parsed_node.netloc}:{LAVALINK_PORT}"
            LAVALINK_HOST = parsed_node.hostname
        else:
            scheme = "https" if LAVALINK_SECURE else "http"
            node_uri = f"{scheme}://{raw_url}:{LAVALINK_PORT}"
            LAVALINK_HOST = raw_url

        node_uri = await self._pin_node_host(node_uri, LAVALINK_HOST)

        node = wavelink.Node(
            identifier=LAVALINK_NAME,
            uri=node_uri,
            password=LAVALINK_PASSWORD,
        )
        LAVALINK_NODE = node

        try:
            await wavelink.Pool.connect(client=self, nodes=[node])
        except Exception:
            log.exception("Lavalink Pool.connect raised")

        for _ in range(24):
            if node_status_name(node) == "CONNECTED":
                break
            await asyncio.sleep(0.25)

        LAVALINK_READY = node_status_name(node) == "CONNECTED"
        if LAVALINK_READY:
            log.info("Connected to Lavalink node: %s", node_uri)
        else:
            log.error(
                "Lavalink node did NOT connect (%s, status=%s). Check that the host "
                "and port are right, the password matches, and the node is Lavalink v4.",
                node_uri,
                node_status_name(node),
            )

        if GUILD_ID:
            guild_obj = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild_obj)
            await self.tree.sync(guild=guild_obj)
            log.info("Synced slash commands to guild %s", GUILD_ID)
        else:
            await self.tree.sync()
            log.info("Synced global slash commands")

        if _env_flag("PRELOAD_TTS"):
            asyncio.create_task(self.preload_bengali_tts_model())

    async def _pin_node_host(self, node_uri: str, host: Optional[str]) -> str:
        if not host or LAVALINK_SECURE:
            return node_uri

        addresses = await _resolve_ipv4(host, attempts=3)
        if not addresses:
            log.warning("Could not resolve Lavalink host %s; using the name as-is", host)
            return node_uri

        parsed = urlparse(node_uri)
        pinned = parsed._replace(netloc=f"{addresses[0]}:{parsed.port or LAVALINK_PORT}")
        log.info("Lavalink host %s pinned to %s", host, addresses[0])
        return pinned.geturl()

    async def _refresh_node_host(self):
        node = LAVALINK_NODE
        if node is None or not LAVALINK_HOST or LAVALINK_SECURE:
            return
        try:
            refreshed = await self._pin_node_host(node.uri, LAVALINK_HOST)
            if refreshed != node.uri:
                with contextlib.suppress(Exception):
                    node.uri = refreshed
                    log.info("Lavalink node address refreshed to %s", refreshed)
        except Exception:
            log.exception("Could not refresh the Lavalink node address")

    async def on_wavelink_node_ready(self, payload):
        global LAVALINK_READY, LAVALINK_NODE
        LAVALINK_NODE = getattr(payload, "node", None) or LAVALINK_NODE
        LAVALINK_READY = True
        log.info("Lavalink node ready: %s", getattr(LAVALINK_NODE, "identifier", "?"))

    async def on_wavelink_node_disconnected(self, payload):
        global LAVALINK_READY
        LAVALINK_READY = False
        log.warning(
            "Lavalink node disconnected: %s",
            getattr(getattr(payload, "node", None), "identifier", "?"),
        )
        asyncio.create_task(self._refresh_node_host())

    async def on_wavelink_node_closed(self, node, disconnected_players):
        global LAVALINK_READY
        LAVALINK_READY = False
        log.warning("Lavalink node closed: %s", getattr(node, "identifier", "?"))

    async def preload_bengali_tts_model(self):
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(IO_POOL, _load_bengali_tts_model)
            log.info("Bengali TTS model is ready")
        except Exception:
            log.exception(
                "Could not preload the Bengali TTS model; the first speech "
                "request will retry loading it"
            )

    async def ensure_player_emojis(self, guild: discord.Guild):
        emojis = {emoji.name: emoji for emoji in guild.emojis}
        bot_member = guild.me
        can_create = bool(
            bot_member and bot_member.guild_permissions.manage_emojis_and_stickers
        )
        resolved = {}

        for key, (emoji_name, filename) in PLAYER_EMOJI_ASSETS.items():
            emoji = emojis.get(emoji_name)
            asset_path = os.path.join(PLAYER_EMOJI_DIR, filename)
            if emoji is None and can_create and os.path.isfile(asset_path):
                try:
                    with open(asset_path, "rb") as asset_file:
                        emoji = await guild.create_custom_emoji(
                            name=emoji_name,
                            image=asset_file.read(),
                            reason="Music player controls",
                        )
                except (discord.Forbidden, discord.HTTPException, OSError) as exc:
                    log.warning(
                        "Could not register player emoji %s in guild %s: %s",
                        emoji_name,
                        guild.id,
                        exc,
                    )
            if emoji is not None:
                resolved[key] = discord.PartialEmoji(
                    name=emoji.name,
                    id=emoji.id,
                    animated=emoji.animated,
                )

        PLAYER_EMOJI_CACHE[guild.id] = resolved
        if len(resolved) < len(PLAYER_EMOJI_ASSETS):
            log.info(
                "Player emojis available in guild %s: %s/%s. "
                "Grant Manage Emojis and Stickers to register all supplied icons.",
                guild.id,
                len(resolved),
                len(PLAYER_EMOJI_ASSETS),
            )

    async def resolve_allowed_guilds(self):
        ALLOWED_GUILD_IDS.clear()
        for entry in ALLOWED_SERVER_ENTRIES:
            if entry.isdigit():
                ALLOWED_GUILD_IDS.add(int(entry))
                continue
            try:
                invite = await self.fetch_invite(entry, with_counts=False)
                if invite.guild is None:
                    raise RuntimeError("the invite does not point to a server")
                ALLOWED_GUILD_IDS.add(invite.guild.id)
                log.info("Allowed server: %s (%s)", invite.guild.name, invite.guild.id)
            except Exception as exc:
                log.warning("Could not read ALLOWED_SERVER entry %r: %s", entry, describe_error(exc))

        if ALLOWED_SERVER_ENTRIES and not ALLOWED_GUILD_IDS:
            log.warning(
                "ALLOWED_SERVER is set but no server could be resolved, so the "
                "restriction is NOT applied. Use a valid, non-expired invite link or a server ID."
            )

    async def leave_if_not_allowed(self, guild: discord.Guild) -> bool:
        if not ALLOWED_GUILD_IDS or guild.id in ALLOWED_GUILD_IDS:
            return False
        log.warning("Leaving %s (%s): not in ALLOWED_SERVER", guild.name, guild.id)
        player = players.pop(guild.id, None)
        if player:
            with contextlib.suppress(Exception):
                await player.stop()
        try:
            await guild.leave()
        except discord.HTTPException:
            log.exception("Could not leave %s", guild.id)
        return True

    async def on_guild_join(self, guild: discord.Guild):
        if await self.leave_if_not_allowed(guild):
            return
        self.register_persistent_views(guild.id)
        await self.ensure_player_emojis(guild)

    async def on_guild_remove(self, guild: discord.Guild):
        player = players.pop(guild.id, None)
        if player:
            with contextlib.suppress(Exception):
                await player.stop()
        # Drop the registry entry too, otherwise a re-join can inherit a corpse.
        _forget_voice_client(guild)
        PLAYER_EMOJI_CACHE.pop(guild.id, None)
        VOICE_SERVER_EVENTS.pop(guild.id, None)
        _VOICE_CONFIG_CACHE.pop(guild.id, None)
        self.persistent_view_guild_ids.discard(guild.id)

    async def sweep_stale_voice(self, force: bool = False) -> int:
        """Force-disconnect voice sessions left over from a previous process.

        After a container restart Discord still holds the dead session's voice
        state. A fresh op 4 against it gets no VOICE_SERVER_UPDATE, which is
        exactly the timeout in the logs. Running once at startup clears it.
        """
        if self._voice_swept and not force:
            return 0

        self._voice_swept = True
        await asyncio.sleep(1.5)  # let the gateway session settle first

        swept = 0
        for guild in list(self.guilds):
            client = guild.voice_client
            if client is not None:
                try:
                    await client.disconnect(force=True)
                except Exception as exc:
                    log.debug(
                        "Sweep could not disconnect guild %s: %s",
                        guild.id,
                        describe_error(exc),
                    )
                swept += 1
            _forget_voice_client(guild)
            VOICE_SERVER_EVENTS.pop(guild.id, None)

        if swept:
            log.info("Swept %s stale voice session(s) from the previous run", swept)
            await asyncio.sleep(1.0)  # Discord needs a beat to clear the state
        return swept

    def _finished(self, payload):
        lava_player = getattr(payload, "player", None)
        guild = getattr(lava_player, "guild", None)
        music_player = players.get(guild.id) if guild else None
        if music_player:
            music_player.next_event.set()

    async def on_wavelink_track_end(self, payload):
        reason = getattr(payload, "reason", None)
        name = str(getattr(reason, "name", reason) or "").lower()
        if "replac" in name:
            return
        self._finished(payload)

    async def on_wavelink_track_exception(self, payload):
        exception = getattr(payload, "exception", None)
        reason = getattr(exception, "message", None) or str(exception or payload)
        log.warning("Lavalink track exception: %s", reason)
        guild = getattr(getattr(payload, "player", None), "guild", None)
        music_player = players.get(guild.id) if guild else None
        if music_player:
            music_player.lavalink_error = reason
        self._finished(payload)

    async def on_wavelink_track_stuck(self, payload):
        log.warning("Lavalink track stuck; skipping it.")
        guild = getattr(getattr(payload, "player", None), "guild", None)
        music_player = players.get(guild.id) if guild else None
        if music_player:
            music_player.lavalink_error = "the track got stuck"
        self._finished(payload)

    async def on_command_error(self, context, exception):
        if isinstance(exception, commands.CommandNotFound):
            return

        if isinstance(exception, commands.MissingRequiredArgument):
            await safe_reply(
                context,
                f"Missing `{exception.param.name}`. Try `{context.prefix}help`.",
            )
            return

        if isinstance(exception, commands.BadArgument):
            await safe_reply(context, str(exception) or "That argument does not look right.")
            return

        if isinstance(exception, commands.CheckFailure):
            await safe_reply(context, "That command only works inside an allowed server.")
            return

        if isinstance(exception, commands.CommandOnCooldown):
            await safe_reply(context, f"Slow down — {exception.retry_after:.1f}s left.")
            return

        log.error(
            "Prefix command failed: %s",
            describe_error(exception),
            exc_info=(type(exception), exception, exception.__traceback__),
        )
        message = (
            trim(str(exception), 200)
            if isinstance(exception, RuntimeError)
            else "Something went wrong while handling this command. Please try again."
        )
        await safe_reply(context, message)

    async def apply_presence(self):
        rpc = (
            discord.Activity(
                type=RPC_TYPES.get(BOT_RPC_TYPE, discord.ActivityType.listening),
                name=BOT_RPC_TEXT[:128],
            )
            if BOT_RPC_TEXT
            else None
        )
        think = (
            discord.CustomActivity(name=BOT_THINK_STATUS[:128])
            if BOT_THINK_STATUS
            else None
        )
        status = discord.Status(BOT_STATUS)

        if BOT_PRESENCE_MODE == "rpc":
            choices = [rpc] if rpc else []
        elif BOT_PRESENCE_MODE == "think":
            choices = [think] if think else []
        else:
            choices = [a for a in (rpc, think) if a]

        old_task = getattr(self, "presence_task", None)
        if old_task and not old_task.done():
            old_task.cancel()
        self.presence_task = None

        if len(choices) <= 1:
            await self.change_presence(
                activity=choices[0] if choices else None,
                status=status,
            )
            return

        self.presence_task = asyncio.create_task(
            self._rotate_presence(choices, status)
        )

    async def _rotate_presence(self, choices, status):
        try:
            while True:
                for activity in choices:
                    await self.change_presence(activity=activity, status=status)
                    await asyncio.sleep(BOT_PRESENCE_INTERVAL)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Presence rotation stopped")

    async def console_loop(self):
        loop = asyncio.get_running_loop()
        print("Console ready. Type 'help' for commands.")
        while not self.is_closed():
            try:
                line = await loop.run_in_executor(None, input, "")
            except (EOFError, OSError):
                log.info("Console input is not available; terminal commands disabled.")
                return
            except asyncio.CancelledError:
                raise

            parts = line.strip().split()
            if not parts:
                continue
            cmd, args = parts[0].lower(), parts[1:]

            try:
                if cmd in {"help", "?"}:
                    print(
                        "Commands:\n"
                        "  servers          list servers the bot is in\n"
                        "  leave <id>       leave a server by ID (or number from 'servers')\n"
                        "  invite           print the link to add the bot to a server\n"
                        "  node             show the Lavalink node state\n"
                        "  net              DNS, TCP and UDP egress probes\n"
                        "  trace            show the last voice handshake trace\n"
                        "  voice            show voice state for every guild\n"
                        "  sweep            force-disconnect every stale voice client\n"
                        "  region <guild>   clear a pinned voice region\n"
                        "  reconnect        retry the Lavalink node connection\n"
                        "  help             show this message"
                    )

                elif cmd == "node":
                    node = LAVALINK_NODE
                    if not node:
                        print("No Lavalink node is registered.")
                    else:
                        print(
                            f"{node.identifier} | uri={node.uri} | "
                            f"status={node_status_name(node)} | "
                            f"online={lavalink_node_online()} | "
                            f"players={len(node.players)}"
                        )

                elif cmd == "net":
                    for line in await _net_probe():
                        print(line)

                elif cmd == "trace":
                    if not CONNECT_TRACE:
                        print("No handshake recorded yet.")
                    for entry in CONNECT_TRACE:
                        print(entry)

                elif cmd == "sweep":
                    swept = await self.sweep_stale_voice(force=True)
                    print(f"Swept {swept} voice client(s).")

                elif cmd == "voice":
                    if not players:
                        print("No guilds have a music player.")
                    for guild_id, music_player in list(players.items()):
                        client = music_player.player
                        channel = music_player.channel
                        print(
                            f"guild={guild_id} | client={type(client).__name__ if client else 'None'} "
                            f"| connected={music_player.is_connected()} "
                            f"| channel={getattr(channel, 'id', None)} "
                            f"| region={getattr(channel, 'rtc_region', None) or 'auto'} "
                            f"| locked={music_player._voice_lock.locked()} "
                            f"| 247={music_player.stay_247} "
                            f"| paused={music_player.is_paused()} "
                            f"| playing={music_player.is_playing()} "
                            f"| controller={music_player.controller_id}"
                        )

                elif cmd == "region":
                    if not args or not args[0].isdigit():
                        print("Usage: region <guild id>")
                        continue
                    guild = self.get_guild(int(args[0]))
                    if guild is None:
                        print("No such guild.")
                        continue
                    me = guild.me
                    channels = [
                        ch
                        for ch in guild.voice_channels
                        if getattr(ch, "rtc_region", None)
                        and (me is None or ch.permissions_for(me).manage_channels)
                    ]
                    if not channels:
                        print("No pinned voice channels I can edit.")
                        continue
                    for ch in channels:
                        print(f"{ch.name} ({ch.id}): pinned to {ch.rtc_region}")
                        try:
                            await ch.edit(rtc_region=None)
                        except discord.HTTPException as exc:
                            print(f"  failed: {describe_error(exc)}")
                        else:
                            print("  cleared")

                elif cmd == "reconnect":
                    try:
                        await self._refresh_node_host()
                        await wavelink.Pool.reconnect()
                    except Exception as exc:
                        print(f"Reconnect failed: {describe_error(exc)}")
                    else:
                        print(
                            "Reconnect attempted. Node status: "
                            + (node_status_name(LAVALINK_NODE) if LAVALINK_NODE else "no node")
                        )

                elif cmd in {"servers", "guilds", "list"}:
                    if not self.guilds:
                        print("The bot is not in any server.")
                    for index, guild in enumerate(self.guilds, start=1):
                        print(
                            f"{index}. {guild.name} | ID: {guild.id} | "
                            f"members: {guild.member_count}"
                        )
                    print(f"Total: {len(self.guilds)} server(s)")

                elif cmd == "invite":
                    permissions = discord.Permissions(
                        view_channel=True,
                        send_messages=True,
                        embed_links=True,
                        read_message_history=True,
                        connect=True,
                        speak=True,
                        use_voice_activation=True,
                        manage_channels=True,
                        manage_emojis_and_stickers=True,
                    )
                    print(
                        discord.utils.oauth_url(
                            self.user.id,
                            permissions=permissions,
                            scopes=("bot", "applications.commands"),
                        )
                    )
                    print("Open this link in a browser as someone with Manage Server in the target server.")

                elif cmd == "leave":
                    if not args:
                        print("Usage: leave <server id or number>")
                        continue
                    target = None
                    if args[0].isdigit():
                        value = int(args[0])
                        target = self.get_guild(value)
                        if target is None and 1 <= value <= len(self.guilds):
                            target = self.guilds[value - 1]
                    if target is None:
                        print("No matching server. Run 'servers' to see the list.")
                        continue

                    player = players.pop(target.id, None)
                    if player:
                        with contextlib.suppress(Exception):
                            await player.stop()
                    await target.leave()
                    print(f"Left server: {target.name} ({target.id})")

                else:
                    print("Unknown command. Type 'help'.")
            except Exception as exc:
                print(f"Command failed: {describe_error(exc)}")

    async def on_ready(self):
        await self.apply_presence()
        # Clear anything the previous process left behind before the first
        # play command can collide with it.
        await self.sweep_stale_voice()
        await self.resolve_allowed_guilds()
        for guild in list(self.guilds):
            await self.leave_if_not_allowed(guild)
        if not getattr(self, "console_task", None):
            self.console_task = asyncio.create_task(self.console_loop())
        for guild in self.guilds:
            self.register_persistent_views(guild.id)
            with contextlib.suppress(Exception):
                await self.ensure_player_emojis(guild)
        log.info("Logged in as %s (%s)", self.user, self.user.id)

    async def on_voice_server_update(self, data):
        """Keep our own copy of the voice server payload.

        wavelink also listens here. This copy is the fallback the player's
        watchdog dispatches from when the library's own store step does not
        produce a connection.
        """
        guild_id = data.get("guild_id")
        try:
            guild_id = int(guild_id)
        except (TypeError, ValueError):
            return

        VOICE_SERVER_EVENTS[guild_id] = dict(data)
        if len(VOICE_SERVER_EVENTS) > 200:
            for stale in list(VOICE_SERVER_EVENTS)[:-100]:
                VOICE_SERVER_EVENTS.pop(stale, None)

        trace(f"client captured VOICE_SERVER_UPDATE for guild {guild_id}")

    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if not self.user:
            return

        if member.id != self.user.id:
            player = players.get(member.guild.id)
            if player and player.is_connected():
                bot_channel = player.channel
                if bot_channel is not None and (
                    (before.channel and before.channel.id == bot_channel.id)
                    or (after.channel and after.channel.id == bot_channel.id)
                ):
                    asyncio.create_task(player._evaluate_presence())
            return

        player = players.get(member.guild.id)
        if not player:
            return

        if (
            player.expecting_voice_change
            or player.stopping
            or player.recovering
            or player._recovery_lock.locked()
        ):
            return

        if before.channel is not None and after.channel is None:
            asyncio.create_task(
                player.handle_forced_disconnect("I was disconnected from voice.")
            )
            return

        if (
            before.channel is not None
            and after.channel is not None
            and before.channel.id != after.channel.id
        ):
            asyncio.create_task(
                player.handle_forced_voice_change(
                    "The bot was moved to another voice channel.",
                    target_channel=after.channel,
                )
            )


bot = MusicBot()


async def _allowed_server_gate(interaction: discord.Interaction) -> bool:
    if not ALLOWED_GUILD_IDS:
        return True
    return interaction.guild_id in ALLOWED_GUILD_IDS


bot.tree.interaction_check = _allowed_server_gate
players = {}
guild_likes: dict = {}


@bot.check
async def _prefix_allowed_gate(ctx: commands.Context) -> bool:
    if ctx.guild is None or not ALLOWED_GUILD_IDS:
        return True
    return ctx.guild.id in ALLOWED_GUILD_IDS


def guild_only():
    async def predicate(ctx: commands.Context) -> bool:
        return ctx.guild is not None

    return commands.check(predicate)


def lavalink_node_online() -> bool:
    node = LAVALINK_NODE
    if node is None:
        return False

    if node_status_name(node) == "CONNECTED":
        return True

    checker = getattr(node, "is_connected", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:
            return False

    return False


class MusicPlayer:
    """Per-guild playback session."""

    def __init__(self, bot_instance: MusicBot, guild: discord.Guild):
        self.bot = bot_instance
        self.guild = guild
        self.guild_id = guild.id

        self.queue: asyncio.Queue[Track] = asyncio.Queue()
        self.current: Optional[Track] = None
        self.last_track: Optional[Track] = None

        self.autoplay = DEFAULT_AUTOPLAY
        self.player: Optional[LavalinkPlayer] = None
        self.text_channel_id: Optional[int] = None
        self.last_voice_channel_id: Optional[int] = None

        self.next_event = asyncio.Event()
        self.task: Optional[asyncio.Task] = None
        self.stopping = False
        self.recovering = False
        self._paused = False

        self.stay_247 = bool(_voice_config(guild.id).get("stay_247"))
        self.empty_since: Optional[float] = None
        self.empty_warned = False
        self.pause_started: Optional[float] = None
        self.pause_expired = False
        self.watchdog_task: Optional[asyncio.Task] = None
        self._watchdog_stop = False
        self._presence_lock = asyncio.Lock()

        self.bass_db = 0.0
        self.treble_db = 0.0
        self.bass_boost = 1
        self.speed = 1.0
        self.pitch = 1.0
        self.reverb = False
        self.effect_preset = "Off"
        self.repeat_mode = "off"
        self.volume = 1.0
        self.shuffle_enabled = False

        self.lyrics_task: Optional[asyncio.Task] = None
        self.lyrics_message = None
        self.voice_status_channel_id: Optional[int] = None
        self.voice_status: Optional[str] = None

        self.now_playing_message = None
        self._controller_messages: deque = deque(maxlen=8)
        self._controller_lock = asyncio.Lock()
        self._controller_serial = 0

        # Guards the voice handshake. Timed acquisition, so a wedged holder can
        # never block every future command silently.
        self._voice_lock = asyncio.Lock()
        self._voice_lock_since = 0.0
        self._voice_lock_forced = 0
        self._voice_guard_depth = 0

        self.history = deque(maxlen=120)
        self.play_history: deque[Track] = deque(maxlen=120)
        self.lavalink_error: Optional[str] = None

        self.consecutive_failures = 0
        self._halt_queue = False
        self.prefetch_task: Optional[asyncio.Task] = None

        self._recovery_lock = asyncio.Lock()
        self.recovery_failures = 0
        self._last_recovery_at = 0.0

    # -- Voice state helpers -------------------------------------------------

    @contextlib.contextmanager
    def _voice_guard(self):
        self._voice_guard_depth += 1
        try:
            yield
        finally:
            self._voice_guard_depth = max(0, self._voice_guard_depth - 1)

    @property
    def expecting_voice_change(self) -> bool:
        return self._voice_guard_depth > 0

    @property
    def controller_id(self) -> Optional[int]:
        message = self.now_playing_message
        return message.id if message is not None else None

    @property
    def busy(self) -> bool:
        return self.current is not None or not self.queue.empty()

    def _live_client(self):
        guild_client = self.guild.voice_client
        if guild_client is not None and getattr(guild_client, "connected", False):
            if self.player is not guild_client:
                self.player = guild_client
            return guild_client

        if self.player is not None and not getattr(self.player, "connected", False):
            self.player = None
        return None

    @property
    def channel(self):
        client = self._live_client()
        if not client:
            return None
        return client.channel

    def is_connected(self) -> bool:
        return self._live_client() is not None

    def is_paused(self) -> bool:
        return self._paused and self.is_connected()

    def is_playing(self) -> bool:
        client = self._live_client()
        return bool(client and getattr(client, "playing", False)) and not self._paused

    def playback_position(self) -> float:
        client = self._live_client()
        if not client:
            return 0.0
        with contextlib.suppress(Exception):
            return max(0.0, float(client.position) / 1000)
        return 0.0

    def _spawn(self, coro):
        task = asyncio.ensure_future(coro)

        def done(t):
            if not t.cancelled() and t.exception():
                log.warning("Lavalink command failed: %s", describe_error(t.exception()))

        task.add_done_callback(done)

    # -- Safety watchdog -----------------------------------------------------

    def _ensure_watchdog(self):
        if self.watchdog_task and not self.watchdog_task.done():
            return
        self._watchdog_stop = False
        self.watchdog_task = asyncio.create_task(self._watchdog_loop())

    def _stop_watchdog(self):
        self._watchdog_stop = True
        task = self.watchdog_task
        self.watchdog_task = None
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        self.empty_since = None
        self.empty_warned = False

    async def _watchdog_loop(self):
        try:
            while not self._watchdog_stop:
                await asyncio.sleep(WATCHDOG_INTERVAL)
                if self._watchdog_stop:
                    break
                if self.stopping or self.recovering or self.expecting_voice_change:
                    continue
                if not self.is_connected():
                    self.empty_since = None
                    continue
                with contextlib.suppress(Exception):
                    await self._evaluate_presence()
        except asyncio.CancelledError:
            raise

    async def _evaluate_presence(self):
        if self._presence_lock.locked():
            return

        async with self._presence_lock:
            if not self.is_connected() or self.stopping:
                return

            channel = self.channel
            if channel is None:
                return

            if await self._check_afk(channel):
                return
            if await self._check_empty(channel):
                return
            await self._check_pause_expiry()

    async def _check_afk(self, channel) -> bool:
        if self.stay_247:
            return False

        afk = self.guild.afk_channel
        if afk is None or channel.id != afk.id:
            return False

        await self._leave_with("💤 Moved to the AFK channel, so I left. Use `/play` to start again.")
        return True

    async def _check_empty(self, channel) -> bool:
        if not EMPTY_VC_LEAVE or self.stay_247:
            self.empty_since = None
            return False

        humans = [m for m in channel.members if not m.bot]

        if humans:
            if self.empty_since is not None:
                self.empty_since = None
                if self.empty_warned:
                    self.empty_warned = False
                    await self.send_text("👋 Someone came back — staying put.")
            return False

        now = time.monotonic()
        if self.empty_since is None:
            self.empty_since = now
            self.empty_warned = True
            if EMPTY_VC_GRACE:
                await self.send_text(
                    f"👋 Everyone left the channel. Leaving in {EMPTY_VC_GRACE}s "
                    "unless someone rejoins."
                )
            else:
                await self._leave_with("👋 Everyone left the channel, so I left.")
                return True
            return False

        if now - self.empty_since >= EMPTY_VC_GRACE:
            await self._leave_with("👋 Everyone left the channel, so I left.")
            return True

        return False

    async def _check_pause_expiry(self) -> bool:
        if not PAUSE_TIMEOUT:
            return False

        if not self._paused:
            self.pause_started = None
            return False

        if self.pause_started is None:
            self.pause_started = time.monotonic()
            return False

        if time.monotonic() - self.pause_started < PAUSE_TIMEOUT:
            return False

        self.pause_expired = True
        self.pause_started = None
        await self._leave_with(
            f"⏸️ Paused for {format_duration(PAUSE_TIMEOUT)} — pause window expired, "
            "so I left. Use `/play` to start again."
        )
        return True

    async def _leave_with(self, message: str):
        log.info("Auto-leaving guild %s: %s", self.guild_id, message)
        await self.send_text(message)
        await self.stop()

    # -- Filters -------------------------------------------------------------

    def filters(self):
        filters = wavelink.Filters()

        def gain(db: float) -> float:
            return max(-0.25, min(1.0, db * 0.05))

        bass = self.bass_db + 3 * (self.bass_boost - 1)
        treble = self.treble_db
        pairs = []
        if bass:
            pairs += [(band, gain(bass)) for band in (0, 1, 2, 3)]
        if treble:
            pairs += [(band, gain(treble)) for band in (11, 12, 13, 14)]

        if pairs:
            with contextlib.suppress(Exception):
                filters.equalizer.set(bands=build_bands(pairs))
        if self.speed != 1.0 or self.pitch != 1.0:
            filters.timescale.set(speed=self.speed, pitch=self.pitch)
        if self.reverb:
            with contextlib.suppress(Exception):
                filters.low_pass.set(smoothing=15.0)
                filters.low_pass.enabled = True
        return filters

    def schedule_filters(self):
        client = self._live_client()
        if client is None:
            return
        try:
            self._spawn(client.set_filters(self.filters()))
        except Exception as exc:
            log.warning("Could not apply Lavalink filters: %s", describe_error(exc))

    def set_equalizer(self, bass_db: float = 0.0, treble_db: float = 0.0) -> bool:
        self.bass_db = bass_db
        self.treble_db = treble_db
        if self.is_connected():
            self.schedule_filters()
            return True
        return False

    def set_volume(self, value: float):
        self.volume = max(0.0, min(2.0, float(value)))
        client = self._live_client()
        if client is not None:
            self._spawn(client.set_volume(int(self.volume * 100)))

    def set_text_channel(self, channel_id: int):
        self.text_channel_id = channel_id

    # -- Lyrics --------------------------------------------------------------

    async def stop_lyrics(self):
        task = self.lyrics_task
        self.lyrics_task = None
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def start_lyrics(self, channel):
        if not self.current:
            raise RuntimeError("Nothing is playing.")

        track = self.current
        await self.stop_lyrics()

        message = await channel.send("Searching for lyrics...")
        self.lyrics_message = message

        try:
            lyrics = await fetch_synced_lyrics(track.title, track.duration)
            if not lyrics:
                raise RuntimeError("No synced lyrics were found for this song.")
        except Exception:
            self.lyrics_message = None
            with contextlib.suppress(discord.NotFound, discord.HTTPException):
                await message.delete()
            raise

        self.lyrics_task = asyncio.create_task(
            self.update_lyrics(message, track, lyrics)
        )
        return message

    async def delete_track_messages(self):
        message = self.lyrics_message
        self.lyrics_message = None
        if message:
            with contextlib.suppress(discord.NotFound, discord.HTTPException):
                await message.delete()

    async def update_lyrics(self, message, track: Track, lyrics):
        try:
            line_index = 0
            while self.current is track and self.is_connected():
                elapsed = self.playback_position()

                while (
                    line_index + 1 < len(lyrics)
                    and lyrics[line_index + 1][0] <= elapsed
                ):
                    line_index += 1

                text = lyrics[line_index][1] or "..."
                with contextlib.suppress(discord.NotFound, discord.HTTPException):
                    await message.edit(content=f"{text}")

                if line_index + 1 >= len(lyrics):
                    break

                delay = max(0.25, lyrics[line_index + 1][0] - elapsed)
                await asyncio.sleep(min(delay, 2.0))
        except asyncio.CancelledError:
            raise

    # -- Queue ---------------------------------------------------------------

    def queued_tracks(self) -> List[Track]:
        return list(self.queue._queue)

    def _replace_queue(self, items: List[Track]):
        while True:
            try:
                old = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if old.temporary_file and all(old is not item for item in items):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(old.temporary_file)

        for item in items:
            self.queue.put_nowait(item)
        self.schedule_prefetch()

    def clear_queue(self) -> int:
        count = 0

        while True:
            try:
                track = self.queue.get_nowait()
                count += 1
                if track.temporary_file:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(track.temporary_file)
            except asyncio.QueueEmpty:
                break

        return count

    def _in_use(self, track: Track) -> bool:
        key = get_track_key(track)
        if not key:
            return False
        if self.current is not None and get_track_key(self.current) == key:
            return True
        return any(get_track_key(queued) == key for queued in self.queued_tracks())

    async def enqueue_many(self, tracks: List[Track]) -> int:
        kept = [track for track in tracks if not self._in_use(track)]
        dropped_dupes = len(tracks) - len(kept)
        tracks = kept

        room = MAX_QUEUE_SIZE - self.queue.qsize()
        dropped_cap = 0

        if room <= 0:
            dropped_cap = len(tracks)
            tracks = []
        elif len(tracks) > room:
            dropped_cap = len(tracks) - room
            tracks = tracks[:room]

        for track in tracks:
            await self.queue.put(track)

        if tracks:
            await warm_playables(tracks, limit=min(len(tracks), 25))

        if dropped_cap:
            log.info(
                "Queue cap hit in guild %s: dropped %s track(s)", self.guild_id, dropped_cap
            )
        if dropped_dupes:
            log.info(
                "Duplicate(s) skipped in guild %s: %s", self.guild_id, dropped_dupes
            )

        return dropped_cap + dropped_dupes

    async def put_front(self, track: Track):
        self._replace_queue([track] + self.queued_tracks())

    def start(self):
        if not self.task or self.task.done():
            self.stopping = False
            self.consecutive_failures = 0
            self._halt_queue = False
            self.task = asyncio.create_task(self.player_loop())

    # -- Resolution ----------------------------------------------------------

    def schedule_prefetch(self):
        if self.prefetch_task and not self.prefetch_task.done():
            return
        self.prefetch_task = asyncio.create_task(self._prefetch_next())

    async def _prefetch_next(self):
        try:
            items = self.queued_tracks()
            if not items:
                return
            nxt = items[0]
            if nxt.lavalink_track is not None:
                return
            nxt.lavalink_track = await self._resolve_playable(nxt)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.info("Prefetch failed: %s", describe_error(exc))

    async def _resolve_playable(self, track: Track):
        if is_playable(track.lavalink_track):
            return track.lavalink_track

        track.lavalink_track = None

        query = (track.query or track.title or "").strip()
        if not query:
            return None

        if is_url(query):
            try:
                playable = first_playable(await node_search(query, timeout=8))
            except Exception as exc:
                log.warning("Node resolve failed for %r: %s", query, describe_error(exc))
                playable = None
            if playable is not None:
                track.lavalink_track = playable
                return playable
        else:
            results = await asyncio.gather(
                node_search(query, source=wavelink.TrackSource.YouTube, timeout=8),
                node_search(query, source=wavelink.TrackSource.SoundCloud, timeout=8),
                return_exceptions=True,
            )
            candidates: List[object] = []
            for result in results:
                if isinstance(result, BaseException):
                    log.warning("Node search failed for %r: %s", query, describe_error(result))
                    continue
                candidates.extend(playables_of(result))
            playable = pick_reasonable(candidates)
            if playable is not None:
                track.lavalink_track = playable
                return playable

        for term in soundcloud_search_terms(track.title)[:2]:
            try:
                playable = first_playable(
                    await node_search(term, source=wavelink.TrackSource.SoundCloud, timeout=8)
                )
            except Exception as exc:
                log.warning("SoundCloud fallback failed for %r: %s", term, describe_error(exc))
                continue
            if playable is not None:
                track.lavalink_track = playable
                return playable

        return None

    # -- Voice connection ----------------------------------------------------

    async def _teardown_client(self, client):
        """Disconnect a client and remove it from discord.py's real registry."""
        guild = getattr(client, "guild", None)
        with self._voice_guard():
            with contextlib.suppress(Exception):
                await client.disconnect(force=True)
        if guild is not None:
            _forget_voice_client(guild)
        if self.player is client:
            self.player = None

    async def _drop_client(self):
        client = self.player
        if client is None:
            client = self.guild.voice_client
        if client is not None:
            await self._teardown_client(client)
        _forget_voice_client(self.guild)
        self.player = None

    async def _wait_for_gateway_voice_clear(self, guild) -> bool:
        deadline = time.monotonic() + VOICE_STATE_SETTLE_TIMEOUT
        while time.monotonic() < deadline:
            me = guild.me
            still_in = bool(me and me.voice and me.voice.channel)
            if not still_in and guild.voice_client is None:
                return True
            await asyncio.sleep(0.2)
        return False

    async def _reset_voice_state(self, guild: discord.Guild):
        """Force Discord to forget a stale voice state before a retry.

        A half-applied state is what makes Discord skip a fresh
        VOICE_STATE_UPDATE, and without that payload the handshake can only
        time out.
        """
        client = guild.voice_client
        if client is not None:
            await self._teardown_client(client)
        _forget_voice_client(guild)
        VOICE_SERVER_EVENTS.pop(guild.id, None)

        me = guild.me
        if me and me.voice and me.voice.channel:
            with self._voice_guard():
                with contextlib.suppress(discord.HTTPException, asyncio.TimeoutError):
                    await asyncio.wait_for(
                        guild.change_voice_state(channel=None), timeout=5
                    )
            if not await self._wait_for_gateway_voice_clear(guild):
                log.warning(
                    "Gateway did not confirm leaving voice in guild %s within %ss",
                    guild.id,
                    VOICE_STATE_SETTLE_TIMEOUT,
                )

        await asyncio.sleep(0.4)

    async def _apply_region(self, channel: discord.VoiceChannel, region) -> bool:
        try:
            await channel.edit(rtc_region=region)
            return True
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.info("Could not set voice region to %r: %s", region, describe_error(exc))
            return False

    async def _ensure_auto_region(self, channel: discord.VoiceChannel):
        """Release a channel-level region pin before connecting."""
        pinned = getattr(channel, "rtc_region", None)
        if not pinned:
            return "already", None

        if not VOICE_FORCE_AUTO_REGION:
            trace(f"channel region pinned to {pinned} (auto-clear disabled)")
            return "disabled", pinned

        me = channel.guild.me
        if me is not None and not channel.permissions_for(me).manage_channels:
            trace(f"channel region pinned to {pinned}; Manage Channels missing")
            log.warning(
                "Channel %s is pinned to voice region %s and I lack Manage Channels "
                "to clear it; every attempt will use the same host.",
                channel.id,
                pinned,
            )
            return "denied", pinned

        if await self._apply_region(channel, None):
            trace(f"cleared pinned voice region {pinned}")
            log.info("Cleared pinned voice region %s on channel %s", pinned, channel.id)
            await asyncio.sleep(0.5)
            return "cleared", pinned

        return "denied", pinned

    async def _connect_once(
        self, channel: discord.VoiceChannel, self_deaf: bool = True
    ) -> LavalinkPlayer:
        trace(
            f"opening voice websocket (self_deaf={self_deaf}, "
            f"timeout={VOICE_CONNECT_TIMEOUT}s)"
        )
        started = time.monotonic()
        guild = channel.guild

        # A previous session's token must not be reused for this handshake.
        VOICE_SERVER_EVENTS.pop(guild.id, None)

        # Drop a dead client *and* its registry entry. Without the registry pop
        # connect() sees an existing client, takes move_to() and waits on a
        # connection event that will never be set for the dead socket.
        existing = guild.voice_client
        if existing is not None:
            if getattr(existing, "connected", False) and existing.channel is not None:
                trace("reusing the live client via move_to()")
            else:
                trace("found a stale voice client; tearing it down before connecting")
                await self._teardown_client(existing)
        _forget_voice_client(guild)

        with self._voice_guard():
            client = await channel.connect(
                cls=LavalinkPlayer,
                self_deaf=self_deaf,
                self_mute=False,
                timeout=VOICE_CONNECT_TIMEOUT,
                reconnect=VOICE_RECONNECT,
            )

        elapsed = time.monotonic() - started
        trace(f"connect() returned after {elapsed:.2f}s")

        # The watchdog can set the connection event a moment before the socket
        # is actually up, so give the client a short grace period to agree.
        if not getattr(client, "connected", False):
            deadline = time.monotonic() + VOICE_CONNECTED_GRACE
            while time.monotonic() < deadline and not getattr(client, "connected", False):
                await asyncio.sleep(0.1)

        if not getattr(client, "connected", False):
            raise VoiceConnectError("the voice client closed right after connecting")
        if client.channel is None or client.channel.id != channel.id:
            raise VoiceConnectError("the voice client landed in the wrong channel")

        # The watchdog should have handled this, but a client that reports
        # connected while the node still has no voice state will fail at play().
        # One last forced dispatch costs nothing and closes the gap.
        if not getattr(client, "_last_dispatched_pair", None):
            with contextlib.suppress(Exception):
                if await client._force_voice_update():
                    trace("post-connect voice update sent")

        trace(
            "connected: endpoint={} ip={} latency={}".format(
                getattr(client, "endpoint", "?"),
                getattr(client, "endpoint_ip", "?"),
                getattr(client, "latency", "?"),
            )
        )
        return client

    async def _connect_with_retry(self, channel: discord.VoiceChannel) -> LavalinkPlayer:
        last_error: Optional[BaseException] = None
        guild = channel.guild
        unreachable = 0
        probed: List[str] = []

        region_state, pinned = await self._ensure_auto_region(channel)
        if region_state == "cleared" and self.text_channel_id:
            await self.send_text(
                f"🌍 Cleared the pinned voice region (**{pinned}**) on "
                f"{channel.mention}. A pinned region is the usual reason every "
                "connection attempt fails the same way."
            )
        elif region_state == "denied" and self.text_channel_id:
            await self.send_text(
                f"⚠️ {channel.mention} is pinned to voice region **{pinned}** and I "
                "cannot clear it without the Manage Channels permission."
            )

        for attempt in range(1, VOICE_CONNECT_ATTEMPTS + 1):
            trace(f"--- attempt {attempt}/{VOICE_CONNECT_ATTEMPTS} ---")

            if attempt > 1 and not await _dns_ready("discord.com"):
                trace("DNS is failing; waiting before retrying")
                log.warning(
                    "DNS is failing; waiting before voice attempt %s/%s",
                    attempt,
                    VOICE_CONNECT_ATTEMPTS,
                )

            try:
                player = await self._connect_once(channel, self_deaf=True)
                log.info(
                    "Connected to voice in guild %s on attempt %s/%s",
                    guild.id,
                    attempt,
                    VOICE_CONNECT_ATTEMPTS,
                )
                self.last_voice_channel_id = channel.id
                self.empty_since = None
                self.empty_warned = False
                self._ensure_watchdog()
                return player
            except (
                wavelink.ChannelTimeoutException,
                asyncio.TimeoutError,
                VoiceConnectError,
                discord.ClientException,
                discord.HTTPException,
                OSError,
            ) as exc:
                last_error = exc
                trace(f"attempt {attempt} failed: {describe_error(exc)}")
                log.warning(
                    "Voice connect attempt %s/%s failed in guild %s: %s",
                    attempt,
                    VOICE_CONNECT_ATTEMPTS,
                    guild.id,
                    describe_error(exc),
                )

                endpoint = captured_endpoint(guild.voice_client)
                if endpoint:
                    ms, label = await probe_endpoint(endpoint)
                    if ms is None:
                        unreachable += 1
                        probed.append(f"{label} UNREACHABLE")
                        trace(f"TCP probe {label}: FAILED")
                        log.warning("Voice endpoint %s is unreachable", label)
                    else:
                        probed.append(f"{label} {ms:.0f}ms")
                        trace(f"TCP probe {label}: {ms:.0f}ms")
                else:
                    trace("no endpoint captured for the probe")

                udp_line = await _voice_media_probe(guild.voice_client)
                if udp_line:
                    probed.append(udp_line)
                    trace(udp_line)

                if attempt >= VOICE_CONNECT_ATTEMPTS:
                    break

                if attempt == 1:
                    await self._ensure_auto_region(channel)

                if VOICE_REGION and attempt == 2:
                    if await self._apply_region(channel, VOICE_REGION):
                        log.info("Pinned voice region %s for guild %s", VOICE_REGION, guild.id)

                await self._reset_voice_state(guild)
                if VOICE_CONNECT_BACKOFF:
                    await asyncio.sleep(
                        VOICE_CONNECT_BACKOFF * attempt + random.uniform(0, 0.8)
                    )

        hints = []
        if region_state == "denied" and pinned:
            hints.append(
                f"The channel is pinned to the **{pinned}** voice region and I "
                "cannot clear it — grant Manage Channels, or set Region Override "
                "to Automatic by hand."
            )
        if unreachable and unreachable >= VOICE_CONNECT_ATTEMPTS:
            hints.append(
                "Every attempt failed to open a TCP socket to the voice host, so "
                "outbound traffic to Discord voice ports is being blocked. Open "
                "outbound TCP 80/443/2053/8443 and UDP 50000-65535, or move the "
                "Lavalink node off this host."
            )
        if probed:
            hints.append("Probes: " + "; ".join(probed))

        hint = (" " + " ".join(hints)) if hints else ""

        raise VoiceConnectError(
            "Could not connect to voice after "
            f"{VOICE_CONNECT_ATTEMPTS} attempts.{hint} Run `/voicetest` and read "
            "the trace it prints. Last error: "
            f"{describe_error(last_error)}"
        ) from last_error

    async def _acquire_voice_lock(self):
        """Take the handshake lock, breaking a wedged one instead of blocking."""
        budget = (VOICE_CONNECT_TIMEOUT * VOICE_CONNECT_ATTEMPTS) + 20
        try:
            await asyncio.wait_for(self._voice_lock.acquire(), timeout=budget)
        except asyncio.TimeoutError:
            trace(f"voice lock still held after {budget:.0f}s; breaking it")
            log.warning(
                "Voice lock in guild %s was held for over %.0fs; breaking it",
                self.guild_id,
                budget,
            )
            self._voice_lock_forced += 1
            with contextlib.suppress(RuntimeError):
                self._voice_lock.release()
            await asyncio.wait_for(self._voice_lock.acquire(), timeout=10)

        self._voice_lock_since = time.monotonic()

    def _release_voice_lock(self):
        self._voice_lock_since = 0.0
        with contextlib.suppress(RuntimeError):
            self._voice_lock.release()

    async def _ensure_voice_client(
        self, target: discord.VoiceChannel, *, take_lock: bool = True
    ) -> LavalinkPlayer:
        """Public entry point. Takes the handshake lock unless the caller has it."""
        if take_lock:
            await self._acquire_voice_lock()
        try:
            return await self._ensure_voice_client_inner(target)
        finally:
            if take_lock:
                self._release_voice_lock()

    async def _ensure_voice_client_inner(
        self, target: discord.VoiceChannel
    ) -> LavalinkPlayer:
        guild = target.guild
        current = guild.voice_client
        if current is None:
            current = self._live_client()

        if (
            current is not None
            and isinstance(current, LavalinkPlayer)
            and getattr(current, "connected", False)
            and current.channel is not None
            and current.channel.id == target.id
        ):
            self.player = current
            self.last_voice_channel_id = target.id
            self.empty_since = None
            self.empty_warned = False
            self._ensure_watchdog()
            return current

        if current is not None:
            same_channel = current.channel is not None and current.channel.id == target.id
            if not same_channel and (self.is_playing() or self.is_paused()):
                raise RuntimeError(
                    "I am already playing in another voice channel. "
                    "One bot can only join one voice channel per server."
                )
            await self._teardown_client(current)
            await asyncio.sleep(0.5)

        self._paused = False
        self.player = await self._connect_with_retry(target)
        return self.player

    async def _recover_connection(self) -> bool:
        if self.recovering:
            for _ in range(60):
                if not self.recovering:
                    break
                await asyncio.sleep(0.25)
            return self.is_connected()

        channel = None
        if self.last_voice_channel_id:
            channel = self.guild.get_channel(self.last_voice_channel_id)
        if channel is None:
            channel = self.channel
        if channel is None:
            return False

        self.recovering = True
        try:
            # Take the lock so a recovery never races a user command.
            await self._ensure_voice_client(channel)
        except Exception as exc:
            log.warning(
                "Reconnect to channel %s failed: %s", channel.id, describe_error(exc)
            )
            return False
        finally:
            self.recovering = False

        return self.is_connected()

    async def connect_member_voice(self, guild: discord.Guild, member: discord.Member):
        if not isinstance(member, discord.Member):
            raise RuntimeError("This command can only be used inside a server.")

        if not member.voice or not member.voice.channel:
            raise RuntimeError("Join a voice channel first.")

        if not lavalink_node_online():
            raise RuntimeError(
                "The music backend (Lavalink) is offline right now. Try again in a moment."
            )

        target_channel = member.voice.channel
        me = guild.me

        if me is not None:
            perms = target_channel.permissions_for(me)
            missing = [
                name
                for name, allowed in (
                    ("View Channel", perms.view_channel),
                    ("Connect", perms.connect),
                    ("Speak", perms.speak),
                )
                if not allowed
            ]
            if missing:
                raise RuntimeError(
                    f"I am missing these permissions in {target_channel.mention}: "
                    + ", ".join(missing)
                    + "."
                )

            if (
                isinstance(target_channel, discord.VoiceChannel)
                and target_channel.user_limit
                and len(target_channel.members) >= target_channel.user_limit
                and me not in target_channel.members
            ):
                raise RuntimeError(
                    f"{target_channel.mention} is full ({target_channel.user_limit} users)."
                )

        await self._ensure_voice_client(target_channel)

    async def connect_to_member_voice(self, interaction: discord.Interaction):
        await self.connect_member_voice(interaction.guild, interaction.user)

    def user_in_same_voice(self, user: discord.abc.User) -> bool:
        if not isinstance(user, discord.Member):
            return False

        channel = self.channel
        if not channel:
            return False

        return bool(
            user.voice
            and user.voice.channel
            and user.voice.channel.id == channel.id
        )

    # -- Messaging -----------------------------------------------------------

    async def send_text(self, content=None, embed=None, view=None):
        channel = self.bot.get_channel(self.text_channel_id) if self.text_channel_id else None

        if channel:
            with contextlib.suppress(Exception):
                await channel.send(content=content, embed=embed, view=view)

    def remember(self, track: Track):
        if not self.play_history or self.play_history[-1] is not track:
            self.play_history.append(track)
        for value in (track.webpage_url, track.query, track.title):
            key = history_key(value)
            if key:
                self.history.append(key)

    def mark_failed(self, track: Track):
        for value in (track.webpage_url, track.query, track.title):
            key = history_key(value)
            if key and key not in self.history:
                self.history.append(key)

    def seen(self, url: Optional[str], title: Optional[str]) -> bool:
        url_key = history_key(url)
        title_key = history_key(title)
        return bool((url_key and url_key in self.history) or (title_key and title_key in self.history))

    async def update_now_playing_progress(self, track: Track, serial: int):
        try:
            while self.current is track and self._controller_serial == serial:
                await asyncio.sleep(8)
                if self.current is not track or self._controller_serial != serial:
                    break
                if self.is_playing():
                    await self.send_now_playing()
        except asyncio.CancelledError:
            raise

    async def make_autoplay_track(self) -> Optional[Track]:
        seed = self.last_track
        if not seed:
            return None

        requester_id = self.bot.user.id if self.bot.user else 0
        requester_name = "Autoplay"

        attempts: List[str] = []
        if seed.source_id:
            attempts.append(
                f"https://www.youtube.com/watch?v={seed.source_id}&list=RD{seed.source_id}"
            )

        cleaned = clean_search_title(seed.title)
        if cleaned:
            attempts.append(f"ytmsearch:{cleaned}")
            attempts.append(f"ytsearch:{cleaned} similar songs")

        for search in attempts:
            try:
                result = await node_search(search, timeout=8)
            except Exception as exc:
                log.warning("Autoplay search failed for %r: %s", search, describe_error(exc))
                continue

            for playable in playables_of(result):
                url = getattr(playable, "uri", None)
                title = getattr(playable, "title", None)
                if not title or self.seen(url, title):
                    continue

                track = track_from_playable(playable, self.bot.user)
                track.requester_id = requester_id
                track.requester_name = requester_name
                track.autoplay = True
                if track.platform == "YouTube":
                    track.platform = "YouTube Autoplay"
                return track

        return None

    def now_embed(self) -> discord.Embed:
        track = self.current
        cd_emoji = PLAYER_EMOJI_CACHE.get(self.guild_id, {}).get("cd")
        title_icon = str(cd_emoji) if cd_emoji else ""

        embed = discord.Embed(
            title=f"{title_icon} Now Playing",
            color=discord.Color.blurple(),
        )

        if not track:
            embed.description = "Nothing is playing."
            embed.set_footer(text=BOT_CREDIT_TEXT)
            return embed

        title = escape(track.title)
        url = track.webpage_url

        if url and is_url(url):
            embed.description = f"**[{title}]({url})**"
        else:
            embed.description = f"**{title}**"

        position = self.playback_position()
        if track.duration:
            duration = max(1, int(track.duration))
            position = min(position, duration)
            segments = 24
            playhead_index = min(
                segments - 1,
                int(position / duration * segments),
            )
            progress_bar = (
                "=" * playhead_index
                + ">"
                + "-" * (segments - playhead_index - 1)
            )
            progress = (
                f"`{format_duration(int(position))}`  {progress_bar}  "
                f"`{format_duration(track.duration)}`"
            )
        else:
            progress = f"LIVE  |  `{format_duration(int(position))}`"
        embed.add_field(name="Progress", value=progress, inline=False)

        embed.add_field(name="Source", value=track.platform, inline=True)
        embed.add_field(name="Requested by", value=track.requester_name, inline=True)
        embed.add_field(name="Autoplay", value="ON" if self.autoplay else "OFF", inline=True)
        embed.add_field(name="Queue", value=str(self.queue.qsize()), inline=True)
        track_key = get_track_key(track)
        likes = len(guild_likes.get(self.guild_id, {}).get(track_key or "", set())) if track_key else 0
        embed.add_field(name="Likes", value=str(likes), inline=True)

        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)

        embed.set_footer(text=BOT_CREDIT_TEXT)
        return embed

    def queue_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"{BOT_NAME} Queue",
            color=discord.Color.red(),
        )

        if self.current:
            embed.add_field(
                name="Now Playing",
                value=f"**{escape(trim(self.current.title, 90))}**",
                inline=False,
            )

        queued = self.queued_tracks()

        if not queued:
            embed.description = "Queue is empty."
        else:
            lines = []
            for index, track in enumerate(queued[:10], start=1):
                lines.append(
                    f"`{index}.` **{escape(trim(track.title, 60))}** "
                    f"`{format_duration(track.duration)}`"
                )

            if len(queued) > 10:
                lines.append(f"...and **{len(queued) - 10}** more.")

            embed.description = "\n".join(lines)

        embed.set_footer(
            text=f"Autoplay: {'ON' if self.autoplay else 'OFF'}  |  {BOT_CREDIT_TEXT}"
        )
        return embed

    # -- Controller card lifecycle ------------------------------------------

    async def spawn_controller(self) -> int:
        channel = self.bot.get_channel(self.text_channel_id) if self.text_channel_id else None
        if channel is None:
            return self._controller_serial

        async with self._controller_lock:
            old = self.now_playing_message
            self.now_playing_message = None
            if old is not None:
                with contextlib.suppress(discord.NotFound, discord.HTTPException):
                    await old.delete()

            self._controller_serial += 1
            serial = self._controller_serial

            try:
                message = await channel.send(
                    embed=self.now_embed(),
                    view=CompactMusicControls(self.guild_id),
                )
            except discord.HTTPException as exc:
                log.warning(
                    "Could not post the player controller in guild %s: %s",
                    self.guild_id,
                    describe_error(exc),
                )
                return serial

            self.now_playing_message = message
            self._controller_messages.append(message)
            return serial

    async def retire_controller(self):
        async with self._controller_lock:
            live = self.now_playing_message
            self.now_playing_message = None
            self._controller_serial += 1

            doomed = list(self._controller_messages)
            self._controller_messages.clear()

            if live is not None and all(live.id != m.id for m in doomed):
                doomed.append(live)

        for message in doomed:
            with contextlib.suppress(discord.NotFound, discord.HTTPException):
                await message.delete()

    async def send_now_playing(self):
        if self.stopping:
            return

        channel = self.bot.get_channel(self.text_channel_id) if self.text_channel_id else None
        if channel is None:
            return

        message = self.now_playing_message
        if message is None:
            await self.spawn_controller()
            return

        try:
            await message.edit(
                embed=self.now_embed(),
                view=CompactMusicControls(self.guild_id),
            )
        except discord.NotFound:
            self.now_playing_message = None
            await self.spawn_controller()
        except discord.HTTPException:
            pass

    async def update_voice_status(self, track: Optional[Track]):
        channel = self.channel if self.is_connected() else None
        channel_id = channel.id if channel else None

        if track:
            cd_emoji = PLAYER_EMOJI_CACHE.get(self.guild_id, {}).get("cd")
            emoji_text = f"{cd_emoji} " if cd_emoji else ""
            status = f"{emoji_text}{track.title}"[:500]
        else:
            status = ""

        if (
            self.voice_status_channel_id is not None
            and self.voice_status_channel_id != channel_id
        ):
            if not await self._set_voice_channel_status(
                self.voice_status_channel_id,
                "",
            ):
                return
            self.voice_status_channel_id = None
            self.voice_status = None

        if channel_id is None:
            return

        if not status and self.voice_status_channel_id is None:
            return

        if (
            channel_id == self.voice_status_channel_id
            and status == self.voice_status
        ):
            return

        if await self._set_voice_channel_status(channel_id, status):
            self.voice_status_channel_id = channel_id if status else None
            self.voice_status = status if status else None

    async def _set_voice_channel_status(self, channel_id: int, status: str) -> bool:
        try:
            route = discord.http.Route(
                "PUT",
                "/channels/{channel_id}/voice-status",
                channel_id=channel_id,
            )
            await self.bot.http.request(route, json={"status": status})
        except discord.HTTPException as exc:
            log.warning(
                "Could not update voice channel status for channel %s: %s",
                channel_id,
                describe_error(exc),
            )
            return False
        return True

    # -- Playback loop -------------------------------------------------------

    async def player_loop(self):
        await self.bot.wait_until_ready()

        try:
            while not self.stopping:
                self.next_event.clear()

                try:
                    if not self.queue.empty():
                        track = self.queue.get_nowait()
                    elif self.autoplay and self.last_track:
                        track = await self.make_autoplay_track()

                        if not track:
                            track = await asyncio.wait_for(
                                self.queue.get(),
                                timeout=IDLE_DISCONNECT_SECONDS,
                            )
                    else:
                        self.current = None
                        track = await asyncio.wait_for(
                            self.queue.get(),
                            timeout=IDLE_DISCONNECT_SECONDS,
                        )

                except asyncio.TimeoutError:
                    if self.stay_247:
                        continue
                    await self.send_text("Left voice because I was idle.")
                    await self.disconnect()
                    players.pop(self.guild_id, None)
                    break

                await self.play_one(track)

                if self._halt_queue:
                    self._halt_queue = False
                    self.consecutive_failures = 0
                    break

                if self.consecutive_failures:
                    await asyncio.sleep(FAILURE_RETRY_DELAY)

        except asyncio.CancelledError:
            pass

        finally:
            self.current = None
            self.task = None

    async def play_one(self, track: Track):
        started = False
        progress_task = None
        keep_temp = False
        serial = 0

        try:
            self.current = track
            self.pause_expired = False

            if not self.is_connected():
                if not await self._recover_connection():
                    log.warning(
                        "Requeueing %s: the voice connection is gone", track.title
                    )
                    keep_temp = True
                    await self.put_front(track)
                    self._halt_queue = True
                    await self.send_text(
                        "⚠️ I lost the voice connection and could not get back in. "
                        "The queue is kept — use `/play` to resume."
                    )
                    return

            if self.player is None:
                raise RuntimeError("the voice connection is gone")

            resolve_started = time.monotonic()
            playable = await self._resolve_playable(track)
            log.info(
                "Resolved %r in %.2fs",
                trim(track.title, 40),
                time.monotonic() - resolve_started,
            )

            if not is_playable(playable):
                detail = self.lavalink_error or "the node could not resolve it"
                raise RuntimeError(
                    f"The Lavalink server could not load **{escape(trim(track.title, 50))}** "
                    f"({trim(detail, 90)})."
                )

            if not track.duration and getattr(playable, "length", 0):
                track.duration = int(playable.length / 1000)
            if not track.thumbnail and getattr(playable, "artwork", None):
                track.thumbnail = playable.artwork

            for attempt in range(2):
                self.lavalink_error = None
                self.next_event.clear()
                self.schedule_filters()
                await self.player.play(
                    playable,
                    replace=True,
                    volume=int(self.volume * 100),
                    paused=self._paused,
                )
                started = True
                self.consecutive_failures = 0

                if progress_task is None:
                    self.remember(track)
                    self.schedule_prefetch()
                    await self.update_voice_status(track)
                    serial = await self.spawn_controller()
                    progress_task = asyncio.create_task(
                        self.update_now_playing_progress(track, serial)
                    )

                await self.next_event.wait()

                if not self.lavalink_error:
                    break

                log.warning("Lavalink could not stream %s: %s", track.title, self.lavalink_error)
                if attempt == 0:
                    alternative = None
                    for term in soundcloud_search_terms(track.title)[:2]:
                        try:
                            alternative = first_playable(
                                await node_search(
                                    term,
                                    source=wavelink.TrackSource.SoundCloud,
                                    timeout=8,
                                )
                            )
                        except Exception as exc:
                            log.warning("SoundCloud fallback failed: %s", describe_error(exc))
                            continue
                        if alternative is not None:
                            break

                    if alternative is not None:
                        playable = alternative
                        track.lavalink_track = alternative
                        await self.send_text(
                            f"⚠️ YouTube blocked **{escape(trim(track.title, 50))}**; "
                            "playing a SoundCloud version instead."
                        )
                        continue

                raise RuntimeError(
                    "YouTube refused to stream this song and no SoundCloud version "
                    "was found. The Lavalink host needs YouTube login (OAuth) set up."
                )

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            log.exception("Could not play track")
            self.consecutive_failures += 1
            self.mark_failed(track)

            if self.consecutive_failures <= MAX_REPORTED_FAILURES:
                reason = (
                    trim(str(exc), 200)
                    if isinstance(exc, RuntimeError)
                    else "an unexpected error occurred (see the bot console)."
                )
                await self.send_text(
                    f"⚠️ Could not play **{escape(trim(track.title, 60))}**: {reason}"
                )
            elif self.consecutive_failures == MAX_CONSECUTIVE_FAILURES:
                await self.send_text(
                    f"⚠️ **{self.consecutive_failures} tracks in a row failed.** "
                    "Stopping here — check the Lavalink node, then try again."
                )
                self._halt_queue = True

        finally:
            if progress_task and not progress_task.done():
                progress_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await progress_task
            await self.stop_lyrics()
            await self.delete_track_messages()

            temporary = track.temporary_file
            if temporary and not keep_temp:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(temporary)
                track.temporary_file = None

            if started and not temporary and not self.stopping and not self.recovering:
                self.last_track = track

                if self.repeat_mode == "track":
                    await self.put_front(track)
                elif self.repeat_mode == "queue":
                    await self.queue.put(track)

            self.current = None
            await self.update_voice_status(None)
            await self.retire_controller()

    async def skip(self) -> bool:
        client = self._live_client()
        if client is not None and (self.is_playing() or self.is_paused()):
            with contextlib.suppress(Exception):
                await client.skip(force=True)
            return True
        return False

    async def pause(self):
        client = self._live_client()
        if client is not None and self.current and self.is_playing():
            self._paused = True
            self.pause_started = time.monotonic()
            self.pause_expired = False
            with contextlib.suppress(Exception):
                await client.pause(True)
            await self.send_now_playing()

    async def resume(self):
        client = self._live_client()
        if client is not None and self.current and self.is_paused():
            self._paused = False
            self.pause_started = None
            self.pause_expired = False
            with contextlib.suppress(Exception):
                await client.pause(False)
            await self.send_now_playing()

    def set_repeat_mode(self, mode: str) -> str:
        mode = (mode or "").strip().lower()
        if mode not in REPEAT_MODES:
            raise RuntimeError("Repeat mode must be off, track, or queue.")
        self.repeat_mode = mode
        return mode

    def cycle_repeat_mode(self) -> str:
        try:
            index = REPEAT_MODES.index(self.repeat_mode)
        except ValueError:
            index = 0
        self.repeat_mode = REPEAT_MODES[(index + 1) % len(REPEAT_MODES)]
        return self.repeat_mode

    async def shuffle_queue(self):
        items = self.queued_tracks()
        if len(items) < 2:
            return
        random.shuffle(items)
        self._replace_queue(items)

    async def disconnect(self):
        await self.update_voice_status(None)
        await self.retire_controller()
        self._stop_watchdog()
        await self._drop_client()
        self.player = None
        self._paused = False
        self.pause_started = None
        # A dead session's token must not leak into the next handshake.
        VOICE_SERVER_EVENTS.pop(self.guild_id, None)

    async def _halt_loop(self):
        task = self.task
        self.task = None
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _resume_after_drop(self, track: Optional[Track], target) -> bool:
        if self.recovery_failures >= MAX_RECOVERY_FAILURES:
            await self.send_text(
                f"⚠️ Voice keeps dropping ({self.recovery_failures} times in a row) "
                "— giving up and clearing the queue."
            )
            await self.retire_controller()
            await self._drop_client()
            return False

        self.recovering = True
        try:
            channel = target
            if channel is None and self.last_voice_channel_id:
                channel = self.guild.get_channel(self.last_voice_channel_id)
            if channel is None:
                return False

            await self._halt_loop()
            await self.retire_controller()
            await asyncio.sleep(0.75)

            if not VOICE_AUTO_RECOVER or track is None:
                await self._drop_client()
                return False

            try:
                self.player = await self._ensure_voice_client(channel)
            except Exception as exc:
                log.warning("Recovery connect failed: %s", describe_error(exc))
                self.recovery_failures += 1
                await self.send_text(
                    "⚠️ Voice dropped and I could not get back in. Clearing the queue."
                )
                return False

            await asyncio.sleep(1.0)
            if not self.is_connected():
                log.warning("Recovery connected, but the client died again")
                self.recovery_failures += 1
                await self._drop_client()
                return False

            self.recovery_failures = 0
            self._last_recovery_at = time.monotonic()
            self.empty_since = None
            self.empty_warned = False
            self.pause_started = None
            self._paused = False

            track.lavalink_track = None
            if not any(existing is track for existing in self.queued_tracks()):
                await self.put_front(track)

            self.current = None
            self.consecutive_failures = 0
            self.start()
            await self.send_text("🔁 Voice dropped — reconnected and resuming.")
            return True
        finally:
            self.recovering = False

    async def _teardown_session(self):
        self.stopping = True
        try:
            await self.stop_lyrics()
            await self.delete_track_messages()
            self.clear_queue()
            await self.update_voice_status(None)
            await self.retire_controller()
            await self._drop_client()
            self._paused = False
            self.pause_started = None
            await self._halt_loop()
            self.current = None
            self.last_track = None
            self.consecutive_failures = 0
            self._halt_queue = False
            self.recovery_failures = 0
        finally:
            self.stopping = False
            self._stop_watchdog()
            self.empty_since = None
            self.empty_warned = False
            VOICE_SERVER_EVENTS.pop(self.guild_id, None)
            if players.get(self.guild_id) is self:
                players.pop(self.guild_id, None)

    async def handle_forced_disconnect(self, reason: str):
        if self.stopping or self.recovering or self._recovery_lock.locked():
            log.info("%s (teardown already running)", reason)
            return

        if time.monotonic() - self._last_recovery_at < 2.0 and self.is_connected():
            log.info("%s (connection already restored)", reason)
            return

        async with self._recovery_lock:
            if VOICE_RECOVER_ON_KICK and self.current is not None:
                log.warning("%s Trying to rejoin.", reason)
                if await self._resume_after_drop(self.current, None):
                    return

            log.warning("%s Stopping playback and clearing the queue.", reason)
            if VOICE_DISCONNECT_NOTICE:
                await self.send_text(
                    f"🔌 {reason} Playback stopped and the queue was cleared — "
                    "use `/play` or `+play` to start again."
                )
            await self._teardown_session()

    async def handle_forced_voice_change(self, reason: str, target_channel=None):
        if self.stopping or self.recovering or self._recovery_lock.locked():
            log.info("%s (recovery already in progress)", reason)
            return

        if time.monotonic() - self._last_recovery_at < 2.0 and self.is_connected():
            log.info("%s (connection already restored)", reason)
            return

        async with self._recovery_lock:
            log.warning("%s Attempting to recover.", reason)

            if await self._resume_after_drop(self.current, target_channel):
                return

            log.warning("Tearing the queue down after the drop.")
            await self._teardown_session()

    async def stop(self):
        self.stopping = True
        self.clear_queue()

        client = self._live_client()
        if client is not None and (self.is_playing() or self.is_paused()):
            with contextlib.suppress(Exception):
                await client.skip(force=True)

        await self.disconnect()
        await self._halt_loop()

        prefetch = self.prefetch_task
        self.prefetch_task = None
        if prefetch and not prefetch.done():
            prefetch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await prefetch

        self.current = None
        self.last_track = None
        self.stopping = False
        self.consecutive_failures = 0
        self._halt_queue = False
        self.recovery_failures = 0
        self.pause_started = None
        self.empty_since = None
        self.empty_warned = False

        if players.get(self.guild_id) is self:
            players.pop(self.guild_id, None)

    async def seek(self, seconds: float):
        client = self._live_client()
        if client is None or not self.current:
            return
        await client.seek(int(max(0.0, float(seconds)) * 1000))
        await self.send_now_playing()

    def restart_current_with_effects(self) -> bool:
        if not self.current or not self.is_connected():
            return False
        self.schedule_filters()
        return True

    def audio_effects_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Audio Effects Studio",
            description=(
                f"**Preset:** {self.effect_preset}\n"
                f"**Bass Boost:** {self.bass_boost}x   |   "
                f"**Speed:** {self.speed:.1f}x   |   "
                f"**Pitch:** {self.pitch:.1f}x   |   "
                f"**Reverb:** {'On' if self.reverb else 'Off'}\n\n"
                "Effects apply live on the node — no restart, no interruption."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=BOT_CREDIT_TEXT)
        return embed

    def play_history_embed(self, page: int = 0) -> discord.Embed:
        page_size = 10
        recent_tracks = list(reversed(self.play_history))
        start = page * page_size
        page_tracks = recent_tracks[start : start + page_size]
        lines = []

        for index, track in enumerate(page_tracks, start=start + 1):
            title = escape(trim(track.title, 80))
            if track.webpage_url and is_url(track.webpage_url):
                title = f"[{title}]({track.webpage_url})"
            lines.append(
                f"`{index}.` **{title}**  |  `{format_duration(track.duration)}`"
            )

        embed = discord.Embed(
            title="Play History",
            description="\n".join(lines) if lines else "No tracks played this session yet.",
            color=discord.Color.blurple(),
        )
        total_pages = max(1, (len(recent_tracks) + page_size - 1) // page_size)
        embed.set_footer(text=f"Page {page + 1}/{total_pages}  |  This session")
        return embed


def get_player(guild: discord.Guild) -> MusicPlayer:
    player = players.get(guild.id)

    if not player:
        player = MusicPlayer(bot, guild)
        players[guild.id] = player

    return player


# -- Persistence helpers -----------------------------------------------------

def _load_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save_json(path: str, data: dict):
    directory = os.path.dirname(path) or "."
    try:
        os.makedirs(directory, exist_ok=True)
        handle, temp_path = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    except OSError as exc:
        log.warning("Could not save %s: %s", path, describe_error(exc))


def _voice_config(guild_id: int) -> dict:
    cached = _VOICE_CONFIG_CACHE.get(guild_id)
    if cached is not None:
        return cached

    data = _load_json(VOICE_SETTINGS_FILE)
    config = data.get(str(guild_id))
    if not isinstance(config, dict):
        config = {}
    if not isinstance(config.get("users"), dict):
        config["users"] = {}
    if not isinstance(config.get("phrases"), dict):
        config["phrases"] = {}

    _VOICE_CONFIG_CACHE[guild_id] = config
    return config


def _save_voice_config(guild_id: int, config: dict):
    # Keep the cached object authoritative so later reads see the same values.
    _VOICE_CONFIG_CACHE[guild_id] = config
    data = _load_json(VOICE_SETTINGS_FILE)
    data[str(guild_id)] = config
    _save_json(VOICE_SETTINGS_FILE, data)


def _user_voice_config(guild_id: int, user_id: int) -> dict:
    user_configs = _voice_config(guild_id)["users"]
    config = user_configs.get(str(user_id), {})
    if not isinstance(config, dict):
        config = {}
    return {
        "voice": config.get("tts_voice") or BENGALI_VOICE_NAME,
        "volume": config.get("piper_volume", 1.0),
        "speed": config.get("piper_speed", 1.0),
        "noise_scale": config.get("piper_noise_scale", 0.667),
    }


def _available_tts_voices() -> List[str]:
    return [BENGALI_VOICE_NAME]


def _load_bengali_tts_model():
    try:
        from transformers import AutoTokenizer, VitsModel
    except ImportError as exc:
        raise RuntimeError(
            "Bengali TTS dependencies are missing. Install the packages from requirements.txt."
        ) from exc

    with TTS_SYNTHESIS_LOCK:
        cached_model = TTS_MODEL_CACHE.get(BENGALI_TTS_MODEL)
        if cached_model is None:
            try:
                tokenizer = AutoTokenizer.from_pretrained(BENGALI_TTS_MODEL)
                model = VitsModel.from_pretrained(BENGALI_TTS_MODEL)
            except Exception as exc:
                raise RuntimeError(
                    "Could not load the Bengali TTS model. Check the internet connection "
                    "for the first download, then retry."
                ) from exc
            model.eval()
            cached_model = (tokenizer, model)
            TTS_MODEL_CACHE[BENGALI_TTS_MODEL] = cached_model
        return cached_model


def _synthesize_bengali_audio(text: str, settings: dict) -> str:
    import torch

    tokenizer, model = _load_bengali_tts_model()
    with TTS_SYNTHESIS_LOCK:
        if re.search(r"[A-Za-z]", text):
            raise RuntimeError(
                "The Bengali voice requires Bengali-script text; Latin-script "
                "English or transliteration is not supported."
            )

        inputs = tokenizer(text, return_tensors="pt")
        if inputs["input_ids"].numel() == 0:
            raise RuntimeError(
                "The Bengali voice could not read this text. Enter it using Bengali script."
            )
        model.noise_scale = float(settings.get("noise_scale", 0.667))
        model.speaking_rate = float(settings.get("speed", 1.0))
        with torch.inference_mode():
            waveform = model(**inputs).waveform[0]

        volume = float(settings.get("volume", 1.0))
        pcm_audio = (
            waveform.clamp(-1.0, 1.0)
            .mul(volume)
            .clamp(-1.0, 1.0)
            .mul(32767)
            .to(torch.int16)
            .cpu()
            .numpy()
            .tobytes()
        )

        os.makedirs(TTS_DIR, exist_ok=True)
        audio_path = os.path.join(TTS_DIR, f"{uuid.uuid4().hex}.wav")

        try:
            with wave.open(audio_path, "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(model.config.sampling_rate)
                wav_file.writeframes(pcm_audio)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.remove(audio_path)
            raise

        return audio_path


async def _generate_voice_audio(text: str, voice_config: dict) -> str:
    if not text.strip():
        raise RuntimeError("Speech text cannot be empty.")
    if len(text) > 500:
        raise RuntimeError("Speech text must be 500 characters or fewer.")
    voice_name = voice_config.get("voice") or BENGALI_VOICE_NAME
    if voice_name != BENGALI_VOICE_NAME:
        raise RuntimeError(f"Unsupported Bengali TTS voice: {voice_name}")
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        IO_POOL,
        _synthesize_bengali_audio,
        text,
        voice_config,
    )


async def _queue_voice_message(
    player: "MusicPlayer",
    guild: discord.Guild,
    member: discord.Member,
    user_id: int,
    user_name: str,
    text: str,
    voice_config: dict,
):
    synthesis_task = asyncio.create_task(_generate_voice_audio(text, voice_config))
    connection_task = asyncio.create_task(
        player.connect_member_voice(guild, member)
    )
    audio_path = None

    try:
        audio_path, _ = await asyncio.gather(synthesis_task, connection_task)
        filename = os.path.basename(audio_path)
        track = Track(
            title=f"Speech: {trim(text, 70)}",
            query=f"{TTS_PUBLIC_BASE}/{filename}",
            requester_id=user_id,
            requester_name=user_name,
            platform="Bengali TTS",
            temporary_file=audio_path,
        )
        await player.enqueue_many([track])
        player.start()
        audio_path = None
    except BaseException:
        for task in (synthesis_task, connection_task):
            if not task.done():
                task.cancel()
        results = await asyncio.gather(
            synthesis_task,
            connection_task,
            return_exceptions=True,
        )
        if audio_path is None and isinstance(results[0], str):
            audio_path = results[0]
        if audio_path:
            with contextlib.suppress(FileNotFoundError):
                os.remove(audio_path)
        raise


def track_to_dict(track: Track) -> dict:
    return {
        "title": track.title,
        "query": track.query,
        "webpage_url": track.webpage_url,
        "platform": track.platform,
        "duration": track.duration,
        "thumbnail": track.thumbnail,
    }

def dict_to_track(d: dict, requester_id: int, requester_name: str) -> Track:
    return Track(
        title=d.get("title", "Unknown"),
        query=d.get("query", ""),
        requester_id=requester_id,
        requester_name=requester_name,
        webpage_url=d.get("webpage_url"),
        duration=d.get("duration"),
        thumbnail=d.get("thumbnail"),
        platform=d.get("platform", "YouTube"),
    )

def get_track_key(track: Track) -> Optional[str]:
    return track.source_id or track.webpage_url or history_key(track.title)


def toggle_track_like(guild_id: int, track: Track, user_id: int) -> bool:
    track_key = get_track_key(track)
    if not track_key:
        raise RuntimeError("Cannot like this track.")

    guild_track_likes = guild_likes.setdefault(guild_id, {})
    users = guild_track_likes.setdefault(track_key, set())
    if user_id in users:
        users.remove(user_id)
        return False

    users.add(user_id)
    return True


def _scope_persistent_view_custom_ids(view: discord.ui.View, guild_id: int):
    for child in view.children:
        if isinstance(child, discord.ui.Button) and child.custom_id:
            child.custom_id = f"{child.custom_id}:{guild_id}"


class MusicControls(discord.ui.View):
    """Full control panel."""

    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        _scope_persistent_view_custom_ids(self, guild_id)
        self.update_buttons()

    def get_player(self) -> Optional[MusicPlayer]:
        return players.get(self.guild_id)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "Music control interaction failed")

    async def guard(self, interaction: discord.Interaction) -> Optional[MusicPlayer]:
        player = self.get_player()

        if not player or not player.is_connected():
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return None

        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use the controls.",
                ephemeral=True,
            )
            return None

        return player

    def update_buttons(self):
        player = self.get_player()
        emoji_map = PLAYER_EMOJI_CACHE.get(self.guild_id, {})

        if player and player.is_paused():
            self.pause_resume.label = "Play"
            self.pause_resume.emoji = emoji_map.get("play")
        else:
            self.pause_resume.label = "Pause"
            self.pause_resume.emoji = emoji_map.get("pause")

        self.repeat.emoji = emoji_map.get("repeat")
        self.shuffle.emoji = emoji_map.get("shuffle")
        self.lyrics.emoji = emoji_map.get("music")
        self.skip.emoji = emoji_map.get("skip")
        self.stop_button.emoji = emoji_map.get("stop")
        self.queue.emoji = emoji_map.get("queue")
        self.like.emoji = emoji_map.get("like")
        self.volume_down.emoji = emoji_map.get("volume")
        self.volume_up.emoji = emoji_map.get("volume")

        if player and player.autoplay:
            self.autoplay.label = "Autoplay: ON"
            self.autoplay.style = discord.ButtonStyle.success
        else:
            self.autoplay.label = "Autoplay: OFF"
            self.autoplay.style = discord.ButtonStyle.secondary

        if player:
            self.shuffle.label = "Shuffle" if not player.shuffle_enabled else "Shuffled"
            self.bass_down.label = f"- Bass ({player.bass_db:+.0f}dB)"
            self.bass_up.label = f"+ Bass ({player.bass_db:+.0f}dB)"
            self.treble_down.label = f"- Treble ({player.treble_db:+.0f}dB)"
            self.treble_up.label = f"+ Treble ({player.treble_db:+.0f}dB)"

        mode = player.repeat_mode if player else "off"
        self.repeat.label = f"Repeat: {mode.upper()}"
        self.repeat.style = (
            discord.ButtonStyle.success
            if mode != "off"
            else discord.ButtonStyle.secondary
        )

    async def apply_eq(self, interaction: discord.Interaction, bass_delta: float, treble_delta: float, reset: bool = False):
        player = await self.guard(interaction)
        if not player:
            return

        if reset:
            player.bass_db = 0.0
            player.treble_db = 0.0
        else:
            player.bass_db = max(-10.0, min(10.0, player.bass_db + bass_delta))
            player.treble_db = max(-10.0, min(10.0, player.treble_db + treble_delta))

        applied = player.set_equalizer(player.bass_db, player.treble_db)

        self.update_buttons()
        await interaction.response.edit_message(view=self)

        if not applied:
            await interaction.followup.send(
                "Equalizer saved. It will apply as soon as something is playing.",
                ephemeral=True,
            )

    @discord.ui.button(
        label="Pause",
        style=discord.ButtonStyle.primary,
        custom_id="musico_music_pause_resume",
        row=0,
    )
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        await interaction.response.defer()
        if player.is_paused():
            await player.resume()
        elif player.is_playing():
            await player.pause()

        self.update_buttons()
        with contextlib.suppress(discord.NotFound, discord.HTTPException):
            await interaction.edit_original_response(view=self)

    @discord.ui.button(
        label="Skip",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_skip",
        row=0,
    )
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        await player.skip()
        await interaction.response.send_message("Skipped.", ephemeral=True)

    @discord.ui.button(
        label="Stop",
        style=discord.ButtonStyle.danger,
        custom_id="musico_music_stop",
        row=0,
    )
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        await interaction.response.defer()
        await player.stop()

        for child in self.children:
            child.disabled = True

        try:
            await interaction.edit_original_response(
                content="Stopped and left voice.", view=self
            )
        except discord.NotFound:
            with contextlib.suppress(discord.HTTPException):
                await interaction.followup.send("Stopped and left voice.", ephemeral=True)
        except discord.HTTPException:
            pass

    @discord.ui.button(
        label="Repeat: OFF",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_repeat",
        row=1,
    )
    async def repeat(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        mode = player.cycle_repeat_mode()
        self.update_buttons()
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f"Repeat mode: {mode.upper()}", ephemeral=True)

    @discord.ui.button(
        label="Shuffle",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_shuffle",
        row=1,
    )
    async def shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        player.shuffle_enabled = not player.shuffle_enabled
        if player.shuffle_enabled:
            await player.shuffle_queue()
        self.update_buttons()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(
        label="Autoplay: OFF",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_autoplay",
        row=1,
    )
    async def autoplay(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        player.autoplay = not player.autoplay
        self.update_buttons()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(
        label="Like",
        style=discord.ButtonStyle.danger,
        custom_id="musico_music_like",
        row=1,
    )
    async def like(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return

        # send_now_playing() edits a message; acknowledge first so a slow edit
        # cannot blow the 3s interaction budget.
        await interaction.response.defer(ephemeral=True)

        try:
            liked = toggle_track_like(self.guild_id, player.current, interaction.user.id)
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        await player.send_now_playing()
        await interaction.followup.send("Liked" if liked else "Unliked", ephemeral=True)

    @discord.ui.button(
        label="- Vol",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_volume_down",
        row=2,
    )
    async def volume_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        player.set_volume(player.volume - 0.1)
        await interaction.response.send_message(f"Volume: {player.volume:.1f}x", ephemeral=True)

    @discord.ui.button(
        label="+ Vol",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_volume_up",
        row=2,
    )
    async def volume_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        player.set_volume(player.volume + 0.1)
        await interaction.response.send_message(f"Volume: {player.volume:.1f}x", ephemeral=True)

    @discord.ui.button(
        label="Queue",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_queue",
        row=2,
    )
    async def queue(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()

        if not player:
            await interaction.response.send_message("Queue is empty.", ephemeral=True)
            return

        await interaction.response.send_message(embed=player.queue_embed(), ephemeral=True)

    @discord.ui.button(
        label="Lyrics",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_lyrics",
        row=2,
    )
    async def lyrics(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await player.start_lyrics(interaction.channel)
            await interaction.followup.send(
                "Live lyrics started in this channel.", ephemeral=True
            )
        except Exception as exc:
            await log_interaction_error(interaction, exc, "Could not start lyrics")

    @discord.ui.button(
        label="- Bass",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_bass_down",
        row=3,
    )
    async def bass_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.apply_eq(interaction, bass_delta=-1.0, treble_delta=0.0)

    @discord.ui.button(
        label="+ Bass",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_bass_up",
        row=3,
    )
    async def bass_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.apply_eq(interaction, bass_delta=1.0, treble_delta=0.0)

    @discord.ui.button(
        label="- Treble",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_treble_down",
        row=3,
    )
    async def treble_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.apply_eq(interaction, bass_delta=0.0, treble_delta=-1.0)

    @discord.ui.button(
        label="+ Treble",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_music_treble_up",
        row=3,
    )
    async def treble_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.apply_eq(interaction, bass_delta=0.0, treble_delta=1.0)

    @discord.ui.button(
        label="Reset EQ",
        style=discord.ButtonStyle.danger,
        custom_id="musico_music_reset_eq",
        row=4,
    )
    async def reset_eq(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.apply_eq(interaction, bass_delta=0.0, treble_delta=0.0, reset=True)


class PlayHistoryView(discord.ui.View):
    def __init__(self, guild_id: int, page: int = 0):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.page = page
        self.update_buttons()

    def get_player(self) -> Optional[MusicPlayer]:
        return players.get(self.guild_id)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "Play history interaction failed")

    def update_buttons(self):
        player = self.get_player()
        total_pages = max(
            1,
            ((len(player.play_history) if player else 0) + 9) // 10,
        )
        self.previous_page.disabled = self.page <= 0
        self.next_page.disabled = self.page >= total_pages - 1

    @discord.ui.button(
        label="Close", style=discord.ButtonStyle.danger, row=0,
    )
    async def close(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        await interaction.response.edit_message(
            content="Play history closed.",
            embed=None,
            view=None,
        )

    @discord.ui.button(
        label="Previous", style=discord.ButtonStyle.secondary, row=0,
    )
    async def previous_page(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        self.page = max(0, self.page - 1)
        self.update_buttons()
        player = self.get_player()
        await interaction.response.edit_message(
            embed=player.play_history_embed(self.page) if player else None,
            view=self,
        )

    @discord.ui.button(
        label="Next", style=discord.ButtonStyle.secondary, row=0,
    )
    async def next_page(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        player = self.get_player()
        total_pages = max(
            1,
            ((len(player.play_history) if player else 0) + 9) // 10,
        )
        self.page = min(total_pages - 1, self.page + 1)
        self.update_buttons()
        await interaction.response.edit_message(
            embed=player.play_history_embed(self.page) if player else None,
            view=self,
        )


class AudioEffectsStudio(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.update_buttons()

    def get_player(self) -> Optional[MusicPlayer]:
        return players.get(self.guild_id)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "Audio effects interaction failed")

    def update_buttons(self):
        player = self.get_player()
        if not player:
            return
        self.bass_down.label = f"- Bass ({player.bass_boost}x)"
        self.bass_up.label = f"+ Bass ({player.bass_boost}x)"
        self.speed_down.label = f"- Speed ({player.speed:.1f}x)"
        self.speed_up.label = f"+ Speed ({player.speed:.1f}x)"
        self.pitch_down.label = f"- Pitch ({player.pitch:.1f}x)"
        self.pitch_up.label = f"+ Pitch ({player.pitch:.1f}x)"
        self.reverb.label = f"Reverb: {'ON' if player.reverb else 'OFF'}"
        self.reverb.style = (
            discord.ButtonStyle.success
            if player.reverb
            else discord.ButtonStyle.secondary
        )

    async def guard(self, interaction: discord.Interaction) -> Optional[MusicPlayer]:
        player = self.get_player()
        if not player or not player.is_connected() or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return None
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use audio effects.",
                ephemeral=True,
            )
            return None
        return player

    async def refresh(self, interaction: discord.Interaction, player: MusicPlayer):
        applied = player.restart_current_with_effects()
        self.update_buttons()
        with contextlib.suppress(discord.NotFound, discord.HTTPException):
            await interaction.response.edit_message(
                embed=player.audio_effects_embed(),
                view=self,
            )
        if applied:
            await player.send_now_playing()
        else:
            await interaction.followup.send(
                "Effect saved. It will apply as soon as something is playing.",
                ephemeral=True,
            )

    @discord.ui.button(
        label="Nightcore", style=discord.ButtonStyle.success,
        row=0,
    )
    async def nightcore(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.speed = 1.25
        player.pitch = 1.25
        player.reverb = False
        player.effect_preset = "Nightcore"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Slowed + Reverb", style=discord.ButtonStyle.secondary,
        row=0,
    )
    async def slowed_reverb(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        player = await self.guard(interaction)
        if not player:
            return
        player.speed = 0.85
        player.pitch = 0.9
        player.reverb = True
        player.effect_preset = "Slowed + Reverb"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Reverb: OFF", style=discord.ButtonStyle.secondary,
        row=0,
    )
    async def reverb(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.reverb = not player.reverb
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Reset Effects", style=discord.ButtonStyle.danger,
        row=0,
    )
    async def reset_effects(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.bass_boost = 1
        player.speed = 1.0
        player.pitch = 1.0
        player.reverb = False
        player.effect_preset = "Off"
        player.bass_db = 0.0
        player.treble_db = 0.0
        player.set_equalizer(0.0, 0.0)
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Bass -", style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def bass_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.bass_boost = max(1, player.bass_boost - 1)
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Bass +", style=discord.ButtonStyle.secondary,
        row=1,
    )
    async def bass_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.bass_boost = min(5, player.bass_boost + 1)
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Speed -", style=discord.ButtonStyle.secondary,
        row=2,
    )
    async def speed_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.speed = max(0.1, round(player.speed - 0.1, 1))
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Speed +", style=discord.ButtonStyle.secondary,
        row=2,
    )
    async def speed_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.speed = min(3.0, round(player.speed + 0.1, 1))
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Pitch -", style=discord.ButtonStyle.secondary,
        row=3,
    )
    async def pitch_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.pitch = max(0.5, round(player.pitch - 0.1, 1))
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)

    @discord.ui.button(
        label="Pitch +", style=discord.ButtonStyle.secondary,
        row=3,
    )
    async def pitch_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = await self.guard(interaction)
        if not player:
            return
        player.pitch = min(2.0, round(player.pitch + 0.1, 1))
        player.effect_preset = "Custom"
        await self.refresh(interaction, player)


class CompactMusicControls(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        _scope_persistent_view_custom_ids(self, guild_id)
        self.update_buttons()

    def get_player(self) -> Optional[MusicPlayer]:
        return players.get(self.guild_id)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ):
        await report_view_error(interaction, error, "Music control interaction failed")

    def update_buttons(self):
        player = self.get_player()
        emoji_map = PLAYER_EMOJI_CACHE.get(self.guild_id, {})
        paused = bool(player and player.is_paused())
        self.pause_resume.label = "Play" if paused else "Pause"
        self.pause_resume.emoji = emoji_map.get("play" if paused else "pause")
        self.stop_button.emoji = emoji_map.get("stop")
        self.like.emoji = emoji_map.get("like")
        self.open_controls.emoji = emoji_map.get("music")
        self.open_audio_effects.emoji = emoji_map.get("effects")
        self.open_play_history.emoji = emoji_map.get("history")
        if player:
            mode = player.repeat_mode
            self.repeat.label = f"Repeat: {mode.upper()}"
            self.repeat.style = (
                discord.ButtonStyle.success
                if mode != "off"
                else discord.ButtonStyle.secondary
            )
            self.repeat.emoji = emoji_map.get("repeat")

    @discord.ui.button(
        label="Pause",
        style=discord.ButtonStyle.primary,
        custom_id="musico_compact_pause_resume",
        row=0,
    )
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.is_connected() or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use the controls.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        if player.is_paused():
            await player.resume()
            await interaction.followup.send("Resumed.", ephemeral=True)
        elif player.is_playing():
            await player.pause()
            await interaction.followup.send("Paused.", ephemeral=True)
        else:
            await interaction.followup.send("Nothing is playing.", ephemeral=True)

    @discord.ui.button(
        label="Repeat",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_compact_repeat",
        row=0,
    )
    async def repeat(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.is_connected() or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use the controls.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        mode = player.cycle_repeat_mode()
        await player.send_now_playing()
        await interaction.followup.send(f"Repeat mode: {mode.upper()}", ephemeral=True)

    @discord.ui.button(
        label="Stop",
        style=discord.ButtonStyle.danger,
        custom_id="musico_compact_stop",
        row=0,
    )
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.is_connected():
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use the controls.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        await player.stop()

        for child in self.children:
            child.disabled = True

        try:
            await interaction.edit_original_response(
                content="Stopped and left voice.", view=self
            )
        except discord.NotFound:
            with contextlib.suppress(discord.HTTPException):
                await interaction.followup.send("Stopped and left voice.", ephemeral=True)
        except discord.HTTPException:
            pass

    @discord.ui.button(
        label="Like",
        style=discord.ButtonStyle.secondary,
        custom_id="musico_compact_like",
        row=1,
    )
    async def like(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        try:
            liked = toggle_track_like(
                self.guild_id, player.current, interaction.user.id
            )
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        await player.send_now_playing()
        await interaction.followup.send(
            "Liked this track." if liked else "Removed your like.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Open music controls", style=discord.ButtonStyle.secondary,
        custom_id="musico_compact_open_controls",
        row=1,
    )
    async def open_controls(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self.get_player()
        if not player or not player.is_connected() or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use the controls.",
                ephemeral=True,
            )
            return

        controls = MusicControls(self.guild_id)
        await interaction.response.send_message(
            embed=player.now_embed(),
            view=controls,
            ephemeral=True,
        )

    @discord.ui.button(
        label="Audio Effects", style=discord.ButtonStyle.secondary,
        custom_id="musico_compact_audio_effects",
        row=1,
    )
    async def open_audio_effects(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        player = self.get_player()
        if not player or not player.is_connected() or not player.current:
            await interaction.response.send_message("Nothing is playing.", ephemeral=True)
            return
        if not player.user_in_same_voice(interaction.user):
            await interaction.response.send_message(
                "Join my voice channel first to use audio effects.",
                ephemeral=True,
            )
            return

        effects = AudioEffectsStudio(self.guild_id)
        await interaction.response.send_message(
            embed=player.audio_effects_embed(),
            view=effects,
            ephemeral=True,
        )

    @discord.ui.button(
        label="Play History", style=discord.ButtonStyle.secondary,
        custom_id="musico_compact_play_history",
        row=1,
    )
    async def open_play_history(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        player = self.get_player()
        if not player or not player.play_history:
            await interaction.response.send_message(
                "No tracks have been played in this session yet.",
                ephemeral=True,
            )
            return

        history = PlayHistoryView(self.guild_id)
        await interaction.response.send_message(
            embed=player.play_history_embed(),
            view=history,
            ephemeral=True,
        )


# -- Slash commands ----------------------------------------------------------

@bot.tree.command(name="play", description="Play a song, search, URL, Spotify link, or uploaded file.")
@app_commands.describe(
    query="Song name or URL. If it is not a URL, the default search source is used.",
    file="Optional audio/video file upload.",
)
@app_commands.guild_only()
async def play(
    interaction: discord.Interaction,
    query: Optional[str] = None,
    file: Optional[discord.Attachment] = None,
):
    if not (query and query.strip()) and not file:
        await interaction.response.send_message(
            "Give me a song name, URL, Spotify link, or upload an audio file.",
            ephemeral=True,
        )
        return

    if not await guard_cooldown(interaction):
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)
    player.pause_expired = False

    try:
        await player.connect_to_member_voice(interaction)
        tracks = await create_tracks(query, file, interaction.user)

        if not tracks:
            await interaction.edit_original_response(content="No tracks found.")
            return

        was_busy = player.busy

        dropped = await player.enqueue_many(tracks)
        player.start()

        if not was_busy and len(tracks) == 1:
            with contextlib.suppress(discord.NotFound, discord.HTTPException):
                await interaction.delete_original_response()
            return

        note = f" ({dropped} skipped — cap or duplicate)" if dropped else ""

        if len(tracks) == 1:
            track = tracks[0]
            await interaction.edit_original_response(
                content=f"✅ Added to queue: **{escape(trim(track.title, 100))}**{note}"
            )
        else:
            await interaction.edit_original_response(
                content=(
                    f"✅ Added **{len(tracks)}** tracks to the queue{note}. "
                    f"Playlist cap is **{MAX_PLAYLIST_ITEMS}**."
                )
            )

    except Exception as exc:
        await log_interaction_error(interaction, exc, "Play command failed")


@bot.tree.command(name="join", description="Join your voice channel.")
@app_commands.guild_only()
async def join(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)

    try:
        await player.connect_to_member_voice(interaction)
        await interaction.followup.send("✅ Joined your voice channel.", ephemeral=True)
    except Exception as exc:
        await log_interaction_error(interaction, exc, "Join command failed")


@bot.tree.command(name="leave", description="Stop music and leave voice.")
@app_commands.guild_only()
async def leave(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.followup.send(
            "Join my voice channel first to make me leave.",
            ephemeral=True,
        )
        return

    await player.stop()
    await interaction.followup.send("Left voice.", ephemeral=True)


@bot.tree.command(name="skip", description="Skip the current song.")
@app_commands.guild_only()
async def skip(interaction: discord.Interaction):
    if not await guard_cooldown(interaction):
        return

    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)

    if not player.is_connected() or not player.current:
        await interaction.followup.send("Nothing is playing.", ephemeral=True)
        return

    if not player.user_in_same_voice(interaction.user):
        await interaction.followup.send(
            "Join my voice channel first.",
            ephemeral=True,
        )
        return

    await player.skip()
    await interaction.followup.send("Skipped.", ephemeral=True)


@bot.tree.command(name="pause", description="Pause the current song.")
@app_commands.guild_only()
async def pause(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)

    if not player.is_playing():
        if player.pause_expired:
            await interaction.followup.send(
                f"The {format_duration(PAUSE_TIMEOUT)} pause window already expired, "
                "so playback stopped. Use `/play` to start again.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send("Nothing is playing.", ephemeral=True)
        return

    if not player.user_in_same_voice(interaction.user):
        await interaction.followup.send("Join my voice channel first.", ephemeral=True)
        return

    await player.pause()
    if PAUSE_TIMEOUT:
        await interaction.followup.send(
            f"Paused. This expires in {format_duration(PAUSE_TIMEOUT)}.",
            ephemeral=True,
        )
    else:
        await interaction.followup.send("Paused.", ephemeral=True)


@bot.tree.command(name="resume", description="Resume paused music.")
@app_commands.guild_only()
async def resume(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)

    if not player.is_paused():
        if player.pause_expired:
            await interaction.followup.send(
                f"The {format_duration(PAUSE_TIMEOUT)} pause window is over, so "
                "playback stopped. Use `/play` to start again.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send("Music is not paused.", ephemeral=True)
        return

    if not player.user_in_same_voice(interaction.user):
        await interaction.followup.send("Join my voice channel first.", ephemeral=True)
        return

    await player.resume()
    await interaction.followup.send("Resumed.", ephemeral=True)


@bot.tree.command(name="stop", description="Stop music, clear queue, and leave voice.")
@app_commands.guild_only()
async def stop(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)

    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.followup.send("Join my voice channel first.", ephemeral=True)
        return

    await player.stop()
    await interaction.followup.send("Stopped, cleared queue, and left voice.", ephemeral=True)


@bot.tree.command(name="clear", description="Clear the music queue.")
@app_commands.guild_only()
async def clear(interaction: discord.Interaction):
    if not await guard_cooldown(interaction):
        return

    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    count = player.clear_queue()
    await interaction.response.send_message(f"Cleared **{count}** queued tracks.", ephemeral=True)


@bot.tree.command(name="queue", description="Show the current queue.")
@app_commands.guild_only()
async def queue_command(interaction: discord.Interaction):
    player = get_player(interaction.guild)
    await interaction.response.send_message(embed=player.queue_embed())


@bot.tree.command(name="nowplaying", description="Show the current song with control buttons.")
@app_commands.guild_only()
async def nowplaying(interaction: discord.Interaction):
    player = get_player(interaction.guild)
    await interaction.response.send_message(
        embed=player.now_embed(),
        view=CompactMusicControls(interaction.guild.id),
    )


@bot.tree.command(name="safety", description="Show the active safety limits for this server.")
@app_commands.guild_only()
async def safety(interaction: discord.Interaction):
    player = players.get(interaction.guild.id)

    def onoff(value) -> str:
        return "on" if value else "off"

    lines = [
        f"Leave when alone in channel: **{onoff(EMPTY_VC_LEAVE and not (player and player.stay_247))}**"
        + (f" (grace {EMPTY_VC_GRACE}s)" if EMPTY_VC_LEAVE else ""),
        f"Pause window: **{format_duration(PAUSE_TIMEOUT) if PAUSE_TIMEOUT else 'off'}**",
        f"Idle disconnect: **{format_duration(IDLE_DISCONNECT_SECONDS)}**",
        f"Queue cap: **{MAX_QUEUE_SIZE}** tracks",
        f"Command cooldown: **{USER_COOLDOWN:.0f}s** per user",
        f"24/7 mode: **{'ON' if player and player.stay_247 else 'OFF'}**",
        f"Rejoin after a kick: **{onoff(VOICE_RECOVER_ON_KICK)}**",
        f"Auto-recovery attempts: **{MAX_RECOVERY_FAILURES}**",
        f"Search length window: **{MIN_AUTO_TRACK_SECONDS}-{MAX_AUTO_TRACK_SECONDS}s**",
    ]

    embed = discord.Embed(
        title="Safety settings",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="24/7 mode disables the alone, pause and idle timers.")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="247", description="Toggle 24/7 mode: never leave on its own.")
@app_commands.guild_only()
async def stay_247(interaction: discord.Interaction):
    player = get_player(interaction.guild)
    player.stay_247 = not player.stay_247

    config = _voice_config(interaction.guild_id)
    config["stay_247"] = player.stay_247
    _save_voice_config(interaction.guild_id, config)

    if player.stay_247:
        message = (
            "🌙 **24/7 mode on.** I will stay in voice through empty channels, "
            "pauses and idle periods."
        )
    else:
        message = (
            "24/7 mode off. The alone, pause and idle timers apply again."
        )

    await interaction.response.send_message(message, ephemeral=True)


@bot.tree.command(name="voicetest", description="Run a full voice handshake and print every step.")
@app_commands.guild_only()
async def voicetest(interaction: discord.Interaction):
    guild = interaction.guild
    member = interaction.user

    if not isinstance(member, discord.Member) or not member.voice or not member.voice.channel:
        await interaction.response.send_message("Join a voice channel first.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    trace_reset()
    player = get_player(guild)
    target = member.voice.channel
    probe_lines = await _net_probe()

    region_state, pinned = await player._ensure_auto_region(target)
    if region_state == "cleared":
        probe_lines.append(f"Region: cleared pin (**{pinned}**)")
    elif region_state == "denied":
        probe_lines.append(f"Region: pinned to **{pinned}**, cannot clear")
    elif region_state == "disabled":
        probe_lines.append(f"Region: pinned to **{pinned}** (auto-clear off)")
    else:
        probe_lines.append("Region: automatic")

    try:
        await asyncio.wait_for(player._voice_lock.acquire(), timeout=5)
    except asyncio.TimeoutError:
        probe_lines.append(
            "Lock: still held after 5s — another handshake is wedged"
        )
    else:
        try:
            await player._reset_voice_state(guild)
            client = await player._connect_once(target)
        except Exception as exc:
            result = f"FAILED: {describe_error(exc)}"
            ms, label = await probe_endpoint(captured_endpoint(guild.voice_client))
            if label:
                probe_lines.append(
                    f"Voice endpoint {label}: " + (f"{ms:.0f}ms" if ms else "UNREACHABLE")
                )
            udp_line = await _voice_media_probe(guild.voice_client)
            if udp_line:
                probe_lines.append(udp_line)
        else:
            player.player = client
            player.last_voice_channel_id = target.id
            player._ensure_watchdog()
            result = "SUCCESS"
            udp_line = await _voice_media_probe(client)
            if udp_line:
                probe_lines.append(udp_line)
        finally:
            player._release_voice_lock()

    trace_lines = list(CONNECT_TRACE) or ["(nothing recorded)"]
    embed = discord.Embed(
        title=f"Voice handshake test: {result}",
        color=discord.Color.green() if result == "SUCCESS" else discord.Color.red(),
    )
    embed.add_field(name="Network probes", value="\n".join(probe_lines), inline=False)
    embed.add_field(
        name="Handshake trace",
        value="```\n" + "\n".join(trace_lines)[-1000:] + "\n```",
        inline=False,
    )

    if result != "SUCCESS":
        endpoint_failed = any("UNREACHABLE" in line for line in probe_lines)
        udp_failed = any("NO REPLY" in line for line in probe_lines)
        forced = any("forced voice update sent" in line for line in trace_lines)
        dispatched = any("dispatching to the node" in line for line in trace_lines)
        if endpoint_failed:
            embed.add_field(
                name="Reading",
                value=(
                    "The voice host could not be reached at all. Outbound traffic "
                    "to Discord's voice ports is being blocked — open TCP "
                    "80/443/2053/8443 and UDP 50000-65535 on the Lavalink host, "
                    "or move the node somewhere without egress filtering."
                ),
                inline=False,
            )
        elif udp_failed:
            embed.add_field(
                name="Reading",
                value=(
                    "The voice host answered on TCP but not on the media UDP port. "
                    "UDP 50000-65535 is being filtered on the Lavalink host. The "
                    "node carries the audio, so this host is the one to fix."
                ),
                inline=False,
            )
        elif forced or dispatched:
            embed.add_field(
                name="Reading",
                value=(
                    "The voice update reached the node but the session did not come "
                    "up. Check the node console — it usually means the Lavalink host "
                    "cannot open outbound UDP to Discord's voice range."
                ),
                inline=False,
            )
        elif any("VOICE_STATE_UPDATE" in line for line in trace_lines) and any(
            "VOICE_SERVER_UPDATE" in line for line in trace_lines
        ):
            embed.add_field(
                name="Reading",
                value=(
                    "Both payloads arrived and the host is reachable, so the failing "
                    "step is the handshake itself. Run it again; if it repeats, check "
                    "that only one bot instance is running with this token."
                ),
                inline=False,
            )
        else:
            embed.add_field(
                name="Reading",
                value=(
                    "A voice payload never arrived. Check that only one instance of "
                    "the bot is running with this token, and that the channel region "
                    "is not pinned."
                ),
                inline=False,
            )

    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="voicecheck", description="Show voice, DNS, node and permission diagnostics.")
@app_commands.guild_only()
async def voicecheck(interaction: discord.Interaction):
    guild = interaction.guild
    member = interaction.user
    player = players.get(guild.id)
    client = guild.voice_client

    await interaction.response.defer(ephemeral=True)

    target = member.voice.channel if isinstance(member, discord.Member) and member.voice else None
    probe_lines = await _net_probe()
    node_dns = await _resolve_ipv4(LAVALINK_HOST, attempts=2) if LAVALINK_HOST else []

    region = getattr(target, "rtc_region", None)
    if region:
        region_line = f"**{region}** (PINNED — should be Automatic)"
    else:
        region_line = "automatic"

    lock_line = "absent"
    if player:
        held = player._voice_lock.locked()
        lock_line = "held"
        if held and player._voice_lock_since:
            lock_line += f" for {time.monotonic() - player._voice_lock_since:.0f}s"
        if player._voice_lock_forced:
            lock_line += f" (broken {player._voice_lock_forced}x)"

    lines = [
        f"**Node:** {node_status_name(LAVALINK_NODE) if LAVALINK_NODE else 'none'} "
        f"(online={lavalink_node_online()})",
        f"**DNS node host:** {', '.join(node_dns) if node_dns else ('FAILED' if LAVALINK_HOST else 'n/a')}",
        f"**Gateway latency:** {round(bot.latency * 1000)}ms",
        f"**voice_states intent:** {bot.intents.voice_states}",
        f"**voice_client:** {type(client).__name__ if client else 'None'} "
        f"(connected={getattr(client, 'connected', False)})",
        f"**registered clients:** {len(getattr(getattr(guild, '_state', None), '_voice_clients', {}) or {})}",
        f"**bot.voice:** {guild.me.voice.channel.id if guild.me and guild.me.voice and guild.me.voice.channel else 'not in voice'}",
        f"**player record:** {'present' if player else 'absent'}"
        + (
            f", lock={lock_line}"
            f", recovery={'running' if player.recovering else 'idle'}"
            f", failures={player.recovery_failures}"
            if player
            else ""
        ),
        f"**controller:** {player.controller_id if player and player.controller_id else 'none'}",
        f"**channel region:** {region_line}",
        f"**captured voice server:** {'yes' if VOICE_SERVER_EVENTS.get(guild.id) else 'no'}",
    ]
    if target and guild.me:
        perms = target.permissions_for(guild.me)
        lines.append(
            f"**permissions:** view={perms.view_channel} connect={perms.connect} "
            f"speak={perms.speak} manage_channels={perms.manage_channels}"
        )

    embed = discord.Embed(
        title="Voice diagnostics",
        description="\n".join(lines),
        color=discord.Color.orange() if region else discord.Color.blurple(),
    )
    embed.add_field(name="Network probes", value="\n".join(probe_lines), inline=False)

    if region and not (target and guild.me and target.permissions_for(guild.me).manage_channels):
        embed.add_field(
            name="Action needed",
            value=(
                f"This channel is pinned to **{region}**. Every attempt goes to that "
                "one voice host, so a degraded region looks exactly like a blocked "
                "port. Grant **Manage Channels** and run `/voicetest`, or set Region "
                "Override to Automatic in the channel settings."
            ),
            inline=False,
        )

    embed.set_footer(text=f"Attempts {VOICE_CONNECT_ATTEMPTS} × {VOICE_CONNECT_TIMEOUT}s")
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="autoplay", description="Toggle autoplay.")
@app_commands.describe(enabled="Set autoplay on/off. Leave empty to toggle.")
@app_commands.guild_only()
async def autoplay(interaction: discord.Interaction, enabled: Optional[bool] = None):
    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    if enabled is None:
        player.autoplay = not player.autoplay
    else:
        player.autoplay = enabled

    await interaction.response.send_message(
        f"Autoplay is now **{'ON' if player.autoplay else 'OFF'}**.",
        ephemeral=True,
    )


@bot.tree.command(name="volume", description="Set the bot volume.")
@app_commands.describe(amount="Volume from 0.0 to 2.0, like 0.8 or 1.5")
@app_commands.guild_only()
async def volume_command(interaction: discord.Interaction, amount: float):
    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    player.set_volume(amount)
    await interaction.response.send_message(f"Volume set to {player.volume:.1f}x", ephemeral=True)


@bot.tree.command(name="repeat", description="Set repeat mode: off, track, or queue.")
@app_commands.describe(mode="Pick a mode. Leave empty to cycle to the next one.")
@app_commands.choices(
    mode=[
        app_commands.Choice(name="off", value="off"),
        app_commands.Choice(name="track", value="track"),
        app_commands.Choice(name="queue", value="queue"),
    ]
)
@app_commands.guild_only()
async def repeat_command(
    interaction: discord.Interaction,
    mode: Optional[app_commands.Choice[str]] = None,
):
    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    try:
        new_mode = player.set_repeat_mode(mode.value) if mode else player.cycle_repeat_mode()
    except RuntimeError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return

    suffix = {
        "off": "Playback will stop after the current song.",
        "track": "The current song will repeat forever.",
        "queue": "The queue will loop when it reaches the end.",
    }[new_mode]
    await interaction.response.send_message(
        f"Repeat mode: **{new_mode.upper()}**. {suffix}",
        ephemeral=True,
    )


@bot.tree.command(name="shuffle", description="Shuffle the current queue.")
@app_commands.guild_only()
async def shuffle_command(interaction: discord.Interaction):
    if not await guard_cooldown(interaction):
        return

    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    await player.shuffle_queue()
    await interaction.response.send_message("Queue shuffled.", ephemeral=True)


@bot.tree.command(
    name="reset",
    description="Reset equalizer, audio effects, volume, and repeat state.",
)
@app_commands.guild_only()
async def reset_command(interaction: discord.Interaction):
    player = get_player(interaction.guild)

    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return

    player.bass_db = 0.0
    player.treble_db = 0.0
    player.bass_boost = 1
    player.speed = 1.0
    player.pitch = 1.0
    player.reverb = False
    player.effect_preset = "Off"
    player.set_repeat_mode("off")
    player.set_volume(1.0)
    player.set_equalizer(0.0, 0.0)
    await interaction.response.send_message("✅ All audio settings reset.", ephemeral=True)


@bot.tree.command(name="say", description="Speak Bengali text aloud in your voice channel.")
@app_commands.describe(text="Bengali-script text to speak (up to 500 characters).")
@app_commands.guild_only()
async def say_command(interaction: discord.Interaction, text: str):
    if not await guard_cooldown(interaction):
        return

    await interaction.response.send_message(
        "⏳ Connecting and preparing your speech…",
        ephemeral=True,
    )
    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)
    try:
        await _queue_voice_message(
            player,
            interaction.guild,
            interaction.user,
            interaction.user.id,
            interaction.user.display_name,
            text,
            _user_voice_config(interaction.guild_id, interaction.user.id),
        )
    except (RuntimeError, OSError) as exc:
        await log_interaction_error(interaction, exc, "Text-to-speech command failed")
        return
    await interaction.edit_original_response(
        content="Speech added to the voice queue."
    )


@bot.tree.command(name="voices", description="List available Bengali speech voices.")
@app_commands.describe(search="Optional language or voice name to search for.")
@app_commands.guild_only()
async def voices_command(interaction: discord.Interaction, search: Optional[str] = None):
    voices = _available_tts_voices()
    if search:
        search_lower = search.casefold()
        voices = [
            voice
            for voice in voices
            if search_lower in voice.casefold() or search_lower in "bengali bangla"
        ]

    if not voices:
        await interaction.response.send_message(
            "No Bengali voice matched that search. Run `/voices` without a search "
            "to see the configured local voice.",
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        "Available offline Bengali voice: `bn` (Facebook MMS; one speaker, "
        "voice gender is not specified). No API key or usage credits are needed. "
        "The model is licensed CC BY-NC 4.0 for non-commercial use. "
        "Use `/voice set bn` to select it.",
        ephemeral=True,
    )


voice_group = app_commands.Group(
    name="voice",
    description="Configure your local Bengali speech voice.",
    guild_only=True,
)


@voice_group.command(name="set", description="Choose the Bengali voice for your speech.")
@app_commands.describe(voice_name="Use `bn` for the Bengali voice.")
async def voice_set(interaction: discord.Interaction, voice_name: str):
    voice_name = voice_name.strip()
    if voice_name not in _available_tts_voices():
        await interaction.response.send_message(
            "That Bengali voice is not available. Run `/voices` to see available voices.",
            ephemeral=True,
        )
        return
    config = _voice_config(interaction.guild_id)
    user_config = config["users"].setdefault(str(interaction.user.id), {})
    user_config["tts_voice"] = voice_name
    _save_voice_config(interaction.guild_id, config)
    await interaction.response.send_message(
        f"✅ Your Bengali voice is now **{escape(voice_name)}**.",
        ephemeral=True,
    )


@voice_group.command(name="settings", description="Set your local Bengali speech sound.")
@app_commands.describe(
    volume="Speech volume from 0.1 to 2.0 (default 1.0).",
    speed="Speech speed from 0.5 to 2.0 (default 1.0).",
    noise="Voice variation from 0.0 to 1.5 (default 0.667).",
)
async def voice_settings(
    interaction: discord.Interaction,
    volume: Optional[float] = None,
    speed: Optional[float] = None,
    noise: Optional[float] = None,
):
    values = {
        "piper_volume": volume,
        "piper_speed": speed,
        "piper_noise_scale": noise,
    }
    if all(value is None for value in values.values()):
        current = _user_voice_config(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(
            f"Volume: {current['volume']:.2f}; speed: {current['speed']:.2f}; "
            f"voice variation: {current['noise_scale']:.3f}.",
            ephemeral=True,
        )
        return
    valid_ranges = {
        "piper_volume": (0.1, 2.0),
        "piper_speed": (0.5, 2.0),
        "piper_noise_scale": (0.0, 1.5),
    }
    if any(
        value is not None and not valid_ranges[key][0] <= value <= valid_ranges[key][1]
        for key, value in values.items()
    ):
        await interaction.response.send_message(
            "Volume must be 0.1 to 2.0, speed 0.5 to 2.0, and voice variation 0.0 to 1.5.",
            ephemeral=True,
        )
        return
    config = _voice_config(interaction.guild_id)
    user_config = config["users"].setdefault(str(interaction.user.id), {})
    for key, value in values.items():
        if value is not None:
            user_config[key] = value
    _save_voice_config(interaction.guild_id, config)
    await interaction.response.send_message("✅ Voice settings saved.", ephemeral=True)


phrase_group = app_commands.Group(
    name="phrase",
    description="Save and speak reusable custom phrases.",
    guild_only=True,
)


@phrase_group.command(name="save", description="Save a reusable phrase.")
@app_commands.describe(name="Short name for the phrase.", text="Phrase text (up to 500 characters).")
async def phrase_save(interaction: discord.Interaction, name: str, text: str):
    name = name.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name):
        await interaction.response.send_message(
            "Phrase names may use lowercase letters, numbers, underscores, and hyphens (up to 32 characters).",
            ephemeral=True,
        )
        return
    if not text.strip() or len(text) > 500:
        await interaction.response.send_message(
            "Phrase text must contain 1 to 500 characters.", ephemeral=True
        )
        return
    config = _voice_config(interaction.guild_id)
    if name not in config["phrases"] and len(config["phrases"]) >= 50:
        await interaction.response.send_message(
            "You have reached the 50 saved phrase limit. Delete one before adding another.",
            ephemeral=True,
        )
        return
    config["phrases"][name] = text.strip()
    _save_voice_config(interaction.guild_id, config)
    await interaction.response.send_message(f"✅ Saved phrase `{name}`.", ephemeral=True)


@phrase_group.command(name="play", description="Speak a saved phrase in your voice channel.")
@app_commands.describe(name="Name of the saved phrase.")
async def phrase_play(interaction: discord.Interaction, name: str):
    phrase = _voice_config(interaction.guild_id)["phrases"].get(name.strip().lower())
    if not phrase:
        await interaction.response.send_message("No saved phrase with that name.", ephemeral=True)
        return
    await interaction.response.send_message(
        "⏳ Connecting and preparing your phrase…",
        ephemeral=True,
    )
    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)
    try:
        await _queue_voice_message(
            player,
            interaction.guild,
            interaction.user,
            interaction.user.id,
            interaction.user.display_name,
            phrase,
            _user_voice_config(interaction.guild_id, interaction.user.id),
        )
    except (RuntimeError, OSError) as exc:
        await log_interaction_error(interaction, exc, "Phrase speech command failed")
        return
    await interaction.edit_original_response(
        content=f"✅ Phrase `{escape(name.strip())}` added to the voice queue."
    )


@phrase_group.command(name="delete", description="Delete a saved phrase.")
@app_commands.describe(name="Name of the phrase to delete.")
async def phrase_delete(interaction: discord.Interaction, name: str):
    config = _voice_config(interaction.guild_id)
    if config["phrases"].pop(name.strip().lower(), None) is None:
        await interaction.response.send_message("No saved phrase with that name.", ephemeral=True)
        return
    _save_voice_config(interaction.guild_id, config)
    await interaction.response.send_message("Phrase deleted.", ephemeral=True)


@phrase_group.command(name="list", description="List your saved phrases.")
async def phrase_list(interaction: discord.Interaction):
    phrases = _voice_config(interaction.guild_id)["phrases"]
    if not phrases:
        await interaction.response.send_message("No saved phrases yet.", ephemeral=True)
        return
    listed_names = sorted(phrases)[:25]
    names = ", ".join(f"`{escape(name)}`" for name in listed_names)
    if len(phrases) > len(listed_names):
        names += f"\n…and {len(phrases) - len(listed_names)} more."
    await interaction.response.send_message(f"Saved phrases: {names}", ephemeral=True)


@bot.tree.command(name="about", description="About this music bot.")
async def about(interaction: discord.Interaction):
    embed = discord.Embed(
        title=BOT_NAME,
        description=BOT_CREDIT_TEXT,
        color=discord.Color.red(),
    )

    if BOT_CREDIT:
        embed.add_field(name="Credit", value=BOT_CREDIT, inline=True)
    embed.add_field(name="Default source", value=DEFAULT_SEARCH_SOURCE.title(), inline=True)
    embed.add_field(
        name="Commands",
        value="Slash commands, or text with `+` (also `!`) — `/play` and `+play` do the same thing.",
        inline=False,
    )
    embed.add_field(
        name="Engine",
        value="Lavalink (wavelink) — YouTube, SoundCloud, direct links, Spotify metadata",
        inline=False,
    )
    embed.set_footer(
        text=f"{BOT_NAME}  |  Music Bot" + (f"  |  Credit to {BOT_CREDIT}" if BOT_CREDIT else "")
    )

    await interaction.response.send_message(embed=embed)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    await log_interaction_error(interaction, error, "Slash command failed")


# -- Favourite commands ------------------------------------------------------

favourite_group = app_commands.Group(
    name="favourite",
    description="Manage your favourite songs.",
    guild_only=True,
)


@favourite_group.command(name="add", description="Add the current song to your favourites.")
async def favourite_add(interaction: discord.Interaction):
    player = get_player(interaction.guild)
    if not player.current:
        await interaction.response.send_message("Nothing is playing.", ephemeral=True)
        return
    track = player.current
    uid = str(interaction.user.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])
    if len(favs) >= 50:
        await interaction.response.send_message(
            "❌ You have reached the maximum of 50 favourites. Remove some first.",
            ephemeral=True,
        )
        return
    entry = track_to_dict(track)
    if any(f.get("query") == entry["query"] for f in favs):
        await interaction.response.send_message(
            f"**{escape(trim(track.title, 60))}** is already in your favourites.",
            ephemeral=True,
        )
        return
    favs.append(entry)
    data[uid] = favs
    _save_json(FAVOURITES_FILE, data)
    await interaction.response.send_message(
        f"Added **{escape(trim(track.title, 60))}** to your favourites.",
        ephemeral=True,
    )


@favourite_group.command(name="remove", description="Remove a favourite song by its number.")
@app_commands.describe(index="The number shown in /favourite list")
async def favourite_remove(interaction: discord.Interaction, index: int):
    uid = str(interaction.user.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])
    if not favs:
        await interaction.response.send_message("Your favourites list is empty.", ephemeral=True)
        return
    if index < 1 or index > len(favs):
        await interaction.response.send_message(
            f"❌ Invalid index. You have {len(favs)} favourites.", ephemeral=True
        )
        return
    removed = favs.pop(index - 1)
    data[uid] = favs
    _save_json(FAVOURITES_FILE, data)
    await interaction.response.send_message(
        f"🗑️ Removed **{escape(trim(removed.get('title', 'Unknown'), 60))}** from favourites.",
        ephemeral=True,
    )


@favourite_group.command(name="list", description="Show your favourite songs.")
async def favourite_list(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])
    if not favs:
        await interaction.response.send_message("Your favourites list is empty.", ephemeral=True)
        return
    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Favourites",
        color=discord.Color.red(),
    )
    lines = []
    for i, f in enumerate(favs[:25], start=1):
        title = escape(trim(f.get("title", "Unknown"), 60))
        dur = format_duration(f.get("duration"))
        lines.append(f"`{i}.` **{title}** `{dur}`")
    if len(favs) > 25:
        lines.append(f"...and **{len(favs) - 25}** more.")
    embed.description = "\n".join(lines)
    embed.set_footer(text=f"{len(favs)}/50 favourites  |  {BOT_CREDIT_TEXT}")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@favourite_group.command(name="play", description="Play a song from your favourites.")
@app_commands.describe(index="The number shown in /favourite list")
async def favourite_play(interaction: discord.Interaction, index: int):
    uid = str(interaction.user.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])
    if not favs:
        await interaction.response.send_message("Your favourites list is empty.", ephemeral=True)
        return
    if index < 1 or index > len(favs):
        await interaction.response.send_message(
            f"❌ Invalid index. You have {len(favs)} favourites.", ephemeral=True
        )
        return
    fav = favs[index - 1]
    await interaction.response.defer(ephemeral=True, thinking=True)
    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)
    player.pause_expired = False
    try:
        await player.connect_to_member_voice(interaction)
    except Exception as exc:
        await log_interaction_error(interaction, exc, "Favourite playback failed")
        return
    track = dict_to_track(fav, interaction.user.id, interaction.user.display_name)

    was_busy = player.busy
    await player.enqueue_many([track])
    player.start()

    if not was_busy:
        with contextlib.suppress(discord.NotFound, discord.HTTPException):
            await interaction.delete_original_response()
        return

    await interaction.edit_original_response(
        content=f"Playing favourite: **{escape(trim(track.title, 80))}**"
    )


# -- Playlist commands -------------------------------------------------------

playlist_group = app_commands.Group(
    name="playlist",
    description="Save and load your playlists.",
    guild_only=True,
)


@playlist_group.command(name="save", description="Save the current queue as a named playlist.")
@app_commands.describe(name="Name for your playlist")
async def playlist_save(interaction: discord.Interaction, name: str):
    if len(name) > 50:
        await interaction.response.send_message("❌ Playlist name too long (max 50 chars).", ephemeral=True)
        return
    player = get_player(interaction.guild)
    tracks_to_save = []
    if player.current:
        tracks_to_save.append(track_to_dict(player.current))
    tracks_to_save.extend(track_to_dict(t) for t in player.queued_tracks())
    if not tracks_to_save:
        await interaction.response.send_message("Nothing is playing or queued.", ephemeral=True)
        return
    tracks_to_save = tracks_to_save[:100]
    uid = str(interaction.user.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})
    if name not in user_playlists and len(user_playlists) >= 20:
        await interaction.response.send_message(
            "❌ You already have 20 saved playlists. Delete one first.", ephemeral=True
        )
        return
    user_playlists[name] = tracks_to_save
    data[uid] = user_playlists
    _save_json(PLAYLISTS_FILE, data)
    await interaction.response.send_message(
        f"Saved **{len(tracks_to_save)}** tracks as playlist **{escape(name)}**.",
        ephemeral=True,
    )


@playlist_group.command(name="load", description="Load a saved playlist into the queue.")
@app_commands.describe(name="Name of the playlist to load")
async def playlist_load(interaction: discord.Interaction, name: str):
    uid = str(interaction.user.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})
    if name not in user_playlists:
        await interaction.response.send_message(
            f"❌ No playlist named **{escape(name)}** found.", ephemeral=True
        )
        return
    saved = user_playlists[name]
    await interaction.response.defer(ephemeral=True, thinking=True)
    player = get_player(interaction.guild)
    player.set_text_channel(interaction.channel_id)
    player.pause_expired = False
    try:
        await player.connect_to_member_voice(interaction)
    except Exception as exc:
        await log_interaction_error(interaction, exc, "Playlist loading failed")
        return
    tracks = [dict_to_track(d, interaction.user.id, interaction.user.display_name) for d in saved]

    was_busy = player.busy
    dropped = await player.enqueue_many(tracks)
    player.start()

    if not was_busy and len(tracks) == 1:
        with contextlib.suppress(discord.NotFound, discord.HTTPException):
            await interaction.delete_original_response()
        return

    note = f" ({dropped} skipped — cap or duplicate)" if dropped else ""
    await interaction.edit_original_response(
        content=f"Loaded **{len(tracks)}** tracks from playlist **{escape(name)}**{note}."
    )


@playlist_group.command(name="delete", description="Delete a saved playlist.")
@app_commands.describe(name="Name of the playlist to delete")
async def playlist_delete(interaction: discord.Interaction, name: str):
    uid = str(interaction.user.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})
    if name not in user_playlists:
        await interaction.response.send_message(
            f"❌ No playlist named **{escape(name)}** found.", ephemeral=True
        )
        return
    del user_playlists[name]
    data[uid] = user_playlists
    _save_json(PLAYLISTS_FILE, data)
    await interaction.response.send_message(
        f"Deleted playlist **{escape(name)}**.", ephemeral=True
    )


@playlist_group.command(name="list", description="List all your saved playlists.")
async def playlist_list(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})
    if not user_playlists:
        await interaction.response.send_message("You have no saved playlists.", ephemeral=True)
        return
    embed = discord.Embed(
        title=f"{interaction.user.display_name}'s Playlists",
        color=discord.Color.blurple(),
    )
    lines = []
    for i, (pname, ptracks) in enumerate(user_playlists.items(), start=1):
        lines.append(f"`{i}.` **{escape(pname)}**  |  {len(ptracks)} tracks")
    embed.description = "\n".join(lines)
    embed.set_footer(text=f"{len(user_playlists)}/20 playlists  |  {BOT_CREDIT_TEXT}")
    await interaction.response.send_message(embed=embed, ephemeral=True)


# -- Queue management commands -----------------------------------------------

@bot.tree.command(name="remove", description="Remove a song from the queue by position.")
@app_commands.describe(position="Queue position to remove (1-indexed, use /queue to see positions)")
@app_commands.guild_only()
async def remove_command(interaction: discord.Interaction, position: int):
    if not await guard_cooldown(interaction):
        return

    player = get_player(interaction.guild)
    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return
    items = player.queued_tracks()
    if not items:
        await interaction.response.send_message("The queue is empty.", ephemeral=True)
        return
    if position < 1 or position > len(items):
        await interaction.response.send_message(
            f"❌ Invalid position. Queue has {len(items)} tracks.", ephemeral=True
        )
        return
    removed = items.pop(position - 1)
    player._replace_queue(items)
    await interaction.response.send_message(
        f"🗑️ Removed `#{position}` **{escape(trim(removed.title, 60))}** from the queue.",
        ephemeral=True,
    )


@bot.tree.command(name="move", description="Move a song to a different position in the queue.")
@app_commands.describe(
    from_pos="Current position of the song (1-indexed)",
    to_pos="Target position to move it to (1-indexed)",
)
@app_commands.guild_only()
async def move_command(interaction: discord.Interaction, from_pos: int, to_pos: int):
    if not await guard_cooldown(interaction):
        return

    player = get_player(interaction.guild)
    if player.player and not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return
    items = player.queued_tracks()
    if not items:
        await interaction.response.send_message("The queue is empty.", ephemeral=True)
        return
    n = len(items)
    if from_pos < 1 or from_pos > n or to_pos < 1 or to_pos > n:
        await interaction.response.send_message(
            f"❌ Invalid positions. Queue has {n} tracks.", ephemeral=True
        )
        return
    if from_pos == to_pos:
        await interaction.response.send_message("Positions are the same.", ephemeral=True)
        return
    track = items.pop(from_pos - 1)
    items.insert(to_pos - 1, track)
    player._replace_queue(items)
    await interaction.response.send_message(
        f"Moved **{escape(trim(track.title, 60))}** from position {from_pos} to {to_pos}.",
        ephemeral=True,
    )


@bot.tree.command(name="seek", description="Seek to a position in the current song.")
@app_commands.describe(seconds="Position in seconds to seek to (e.g. 90 for 1:30)")
@app_commands.guild_only()
async def seek_command(interaction: discord.Interaction, seconds: float):
    player = get_player(interaction.guild)
    if not player.is_connected() or not player.current:
        await interaction.response.send_message("Nothing is playing.", ephemeral=True)
        return
    if not player.user_in_same_voice(interaction.user):
        await interaction.response.send_message("Join my voice channel first.", ephemeral=True)
        return
    if seconds < 0:
        await interaction.response.send_message("❌ Seek position cannot be negative.", ephemeral=True)
        return
    dur = player.current.duration
    if dur and seconds > dur:
        await interaction.response.send_message(
            f"❌ Seek position exceeds song duration ({format_duration(dur)}).", ephemeral=True
        )
        return
    await player.seek(seconds)
    await interaction.response.send_message(
        f"⏩ Seeked to **{format_clock(seconds)}**.", ephemeral=True
    )


# Register command groups
bot.tree.add_command(favourite_group)
bot.tree.add_command(playlist_group)
bot.tree.add_command(voice_group)
bot.tree.add_command(phrase_group)


# -- Text commands -----------------------------------------------------------

async def require_same_voice(ctx: commands.Context, player: MusicPlayer) -> bool:
    if player.is_connected() and not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return False
    return True


@bot.command(name="play", aliases=["p"])
@guild_only()
async def play_prefix(ctx: commands.Context, *, query: str = ""):
    file = ctx.message.attachments[0] if ctx.message.attachments else None

    if not query.strip() and not file:
        await safe_reply(
            ctx,
            f"Give me a song name, URL, Spotify link, or attach an audio file. "
            f"Example: `{ctx.prefix}play never gonna give you up`",
        )
        return

    if not await prefix_cooldown(ctx):
        return

    player = get_player(ctx.guild)
    player.set_text_channel(ctx.channel.id)
    player.pause_expired = False

    try:
        await player.connect_member_voice(ctx.guild, ctx.author)
        tracks = await create_tracks(query or None, file, ctx.author)

        if not tracks:
            await safe_reply(ctx, "No tracks found.")
            return

        was_busy = player.busy

        dropped = await player.enqueue_many(tracks)
        player.start()

        if not was_busy and len(tracks) == 1:
            return

        note = f" ({dropped} skipped — cap or duplicate)" if dropped else ""

        if len(tracks) == 1:
            await safe_reply(
                ctx, f"✅ Added to queue: **{escape(trim(tracks[0].title, 100))}**{note}"
            )
        else:
            await safe_reply(
                ctx,
                f"✅ Added **{len(tracks)}** tracks to the queue{note}. "
                f"Playlist cap is **{MAX_PLAYLIST_ITEMS}**.",
            )
    except Exception as exc:
        log.error(
            "Play command failed: %s",
            describe_error(exc),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        await safe_reply(
            ctx,
            trim(str(exc), 200)
            if isinstance(exc, RuntimeError)
            else "Something went wrong while handling this command. Please try again.",
        )


@bot.command(name="join", aliases=["j"])
@guild_only()
async def join_prefix(ctx: commands.Context):
    player = get_player(ctx.guild)
    player.set_text_channel(ctx.channel.id)

    try:
        await player.connect_member_voice(ctx.guild, ctx.author)
        await safe_reply(ctx, "✅ Joined your voice channel.")
    except Exception as exc:
        log.error("Join command failed: %s", describe_error(exc))
        await safe_reply(
            ctx,
            trim(str(exc), 200)
            if isinstance(exc, RuntimeError)
            else "Could not join your voice channel.",
        )


@bot.command(name="leave", aliases=["dc", "disconnect"])
@guild_only()
async def leave_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "I am not in a voice channel.")
        return

    if player.is_connected() and not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first to make me leave.")
        return

    await player.stop()
    await safe_reply(ctx, "Left voice.")


@bot.command(name="stop")
@guild_only()
async def stop_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "Nothing is playing.")
        return

    if player.is_connected() and not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return

    await player.stop()
    await safe_reply(ctx, "Stopped, cleared queue, and left voice.")


@bot.command(name="skip", aliases=["s", "next"])
@guild_only()
async def skip_prefix(ctx: commands.Context):
    if not await prefix_cooldown(ctx):
        return

    player = players.get(ctx.guild.id)

    if player is None or not player.current:
        await safe_reply(ctx, "Nothing is playing.")
        return

    if not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return

    await player.skip()
    await safe_reply(ctx, "Skipped.")


@bot.command(name="pause")
@guild_only()
async def pause_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None or not player.is_playing():
        await safe_reply(ctx, "Nothing is playing.")
        return

    if not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return

    await player.pause()
    if PAUSE_TIMEOUT:
        await safe_reply(ctx, f"Paused. This expires in {format_duration(PAUSE_TIMEOUT)}.")
    else:
        await safe_reply(ctx, "Paused.")


@bot.command(name="resume", aliases=["unpause"])
@guild_only()
async def resume_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None or not player.is_paused():
        await safe_reply(ctx, "Music is not paused.")
        return

    if not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return

    await player.resume()
    await safe_reply(ctx, "Resumed.")


@bot.command(name="clear")
@guild_only()
async def clear_prefix(ctx: commands.Context):
    if not await prefix_cooldown(ctx):
        return

    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "The queue is empty.")
        return

    if not await require_same_voice(ctx, player):
        return

    count = player.clear_queue()
    await safe_reply(ctx, f"Cleared **{count}** queued tracks.")


@bot.command(name="queue", aliases=["q"])
@guild_only()
async def queue_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "The queue is empty.")
        return

    await ctx.send(embed=player.queue_embed())


@bot.command(name="nowplaying", aliases=["np", "current"])
@guild_only()
async def nowplaying_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "Nothing is playing.")
        return

    await ctx.send(
        embed=player.now_embed(),
        view=CompactMusicControls(ctx.guild.id),
    )


@bot.command(name="volume", aliases=["vol"])
@guild_only()
async def volume_prefix(ctx: commands.Context, amount: float):
    player = get_player(ctx.guild)

    if not await require_same_voice(ctx, player):
        return

    player.set_volume(amount)
    await safe_reply(ctx, f"Volume set to {player.volume:.1f}x")


@bot.command(name="autoplay")
@guild_only()
async def autoplay_prefix(ctx: commands.Context, state: Optional[str] = None):
    player = get_player(ctx.guild)

    if not await require_same_voice(ctx, player):
        return

    if state is None:
        player.autoplay = not player.autoplay
    else:
        lowered = state.strip().lower()
        if lowered in {"on", "true", "yes", "1"}:
            player.autoplay = True
        elif lowered in {"off", "false", "no", "0"}:
            player.autoplay = False
        else:
            await safe_reply(ctx, "Use `on` or `off`.")
            return

    await safe_reply(ctx, f"Autoplay is now **{'ON' if player.autoplay else 'OFF'}**.")


@bot.command(name="repeat", aliases=["loop"])
@guild_only()
async def repeat_prefix(ctx: commands.Context, mode: Optional[str] = None):
    player = get_player(ctx.guild)

    if not await require_same_voice(ctx, player):
        return

    try:
        new_mode = player.set_repeat_mode(mode) if mode else player.cycle_repeat_mode()
    except RuntimeError as exc:
        await safe_reply(ctx, str(exc))
        return

    suffix = {
        "off": "Playback will stop after the current song.",
        "track": "The current song will repeat forever.",
        "queue": "The queue will loop when it reaches the end.",
    }[new_mode]
    await safe_reply(ctx, f"Repeat mode: **{new_mode.upper()}**. {suffix}")


@bot.command(name="shuffle", aliases=["mix"])
@guild_only()
async def shuffle_prefix(ctx: commands.Context):
    if not await prefix_cooldown(ctx):
        return

    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "The queue is empty.")
        return

    if not await require_same_voice(ctx, player):
        return

    await player.shuffle_queue()
    await safe_reply(ctx, "Queue shuffled.")


@bot.command(name="reset")
@guild_only()
async def reset_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "Nothing is playing.")
        return

    if not await require_same_voice(ctx, player):
        return

    player.bass_db = 0.0
    player.treble_db = 0.0
    player.bass_boost = 1
    player.speed = 1.0
    player.pitch = 1.0
    player.reverb = False
    player.effect_preset = "Off"
    player.set_repeat_mode("off")
    player.set_volume(1.0)
    player.set_equalizer(0.0, 0.0)
    await safe_reply(ctx, "✅ All audio settings reset.")


@bot.command(name="seek")
@guild_only()
async def seek_prefix(ctx: commands.Context, seconds: float):
    player = players.get(ctx.guild.id)

    if player is None or not player.current:
        await safe_reply(ctx, "Nothing is playing.")
        return

    if not player.user_in_same_voice(ctx.author):
        await safe_reply(ctx, "Join my voice channel first.")
        return

    if seconds < 0:
        await safe_reply(ctx, "Seek position cannot be negative.")
        return

    dur = player.current.duration
    if dur and seconds > dur:
        await safe_reply(ctx, f"Seek position exceeds song duration ({format_duration(dur)}).")
        return

    await player.seek(seconds)
    await safe_reply(ctx, f"⏩ Seeked to **{format_clock(seconds)}**.")


@bot.command(name="remove", aliases=["rm"])
@guild_only()
async def remove_prefix(ctx: commands.Context, position: int):
    if not await prefix_cooldown(ctx):
        return

    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "The queue is empty.")
        return

    if not await require_same_voice(ctx, player):
        return

    items = player.queued_tracks()
    if not items:
        await safe_reply(ctx, "The queue is empty.")
        return
    if position < 1 or position > len(items):
        await safe_reply(ctx, f"Invalid position. Queue has {len(items)} tracks.")
        return

    removed = items.pop(position - 1)
    player._replace_queue(items)
    await safe_reply(
        ctx, f"🗑️ Removed `#{position}` **{escape(trim(removed.title, 60))}** from the queue."
    )


@bot.command(name="move", aliases=["mv"])
@guild_only()
async def move_prefix(ctx: commands.Context, from_pos: int, to_pos: int):
    if not await prefix_cooldown(ctx):
        return

    player = players.get(ctx.guild.id)

    if player is None:
        await safe_reply(ctx, "The queue is empty.")
        return

    if not await require_same_voice(ctx, player):
        return

    items = player.queued_tracks()
    if not items:
        await safe_reply(ctx, "The queue is empty.")
        return

    n = len(items)
    if from_pos < 1 or from_pos > n or to_pos < 1 or to_pos > n:
        await safe_reply(ctx, f"Invalid positions. Queue has {n} tracks.")
        return
    if from_pos == to_pos:
        await safe_reply(ctx, "Positions are the same.")
        return

    track = items.pop(from_pos - 1)
    items.insert(to_pos - 1, track)
    player._replace_queue(items)
    await safe_reply(
        ctx,
        f"Moved **{escape(trim(track.title, 60))}** from position {from_pos} to {to_pos}.",
    )


@bot.command(name="247", aliases=["stay"])
@guild_only()
async def stay_prefix(ctx: commands.Context):
    player = get_player(ctx.guild)
    player.stay_247 = not player.stay_247

    config = _voice_config(ctx.guild.id)
    config["stay_247"] = player.stay_247
    _save_voice_config(ctx.guild.id, config)

    if player.stay_247:
        await safe_reply(
            ctx,
            "🌙 **24/7 mode on.** I will stay in voice through empty channels, "
            "pauses and idle periods.",
        )
    else:
        await safe_reply(ctx, "24/7 mode off. The alone, pause and idle timers apply again.")


@bot.command(name="safety")
@guild_only()
async def safety_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    def onoff(value) -> str:
        return "on" if value else "off"

    lines = [
        f"Leave when alone in channel: **{onoff(EMPTY_VC_LEAVE and not (player and player.stay_247))}**"
        + (f" (grace {EMPTY_VC_GRACE}s)" if EMPTY_VC_LEAVE else ""),
        f"Pause window: **{format_duration(PAUSE_TIMEOUT) if PAUSE_TIMEOUT else 'off'}**",
        f"Idle disconnect: **{format_duration(IDLE_DISCONNECT_SECONDS)}**",
        f"Queue cap: **{MAX_QUEUE_SIZE}** tracks",
        f"Command cooldown: **{USER_COOLDOWN:.0f}s** per user",
        f"24/7 mode: **{'ON' if player and player.stay_247 else 'OFF'}**",
        f"Rejoin after a kick: **{onoff(VOICE_RECOVER_ON_KICK)}**",
        f"Auto-recovery attempts: **{MAX_RECOVERY_FAILURES}**",
        f"Search length window: **{MIN_AUTO_TRACK_SECONDS}-{MAX_AUTO_TRACK_SECONDS}s**",
    ]

    embed = discord.Embed(
        title="Safety settings",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="24/7 mode disables the alone, pause and idle timers.")
    await ctx.send(embed=embed)


@bot.command(name="say", aliases=["tts", "speak"])
@guild_only()
async def say_prefix(ctx: commands.Context, *, text: str):
    if not await prefix_cooldown(ctx):
        return

    player = get_player(ctx.guild)
    player.set_text_channel(ctx.channel.id)

    try:
        await _queue_voice_message(
            player,
            ctx.guild,
            ctx.author,
            ctx.author.id,
            ctx.author.display_name,
            text,
            _user_voice_config(ctx.guild.id, ctx.author.id),
        )
    except (RuntimeError, OSError) as exc:
        log.error("Text-to-speech command failed: %s", describe_error(exc))
        await safe_reply(
            ctx,
            trim(str(exc), 200)
            if isinstance(exc, RuntimeError)
            else "Could not generate that speech.",
        )
        return

    await safe_reply(ctx, "Speech added to the voice queue.")


@bot.command(name="about", aliases=["info"])
async def about_prefix(ctx: commands.Context):
    embed = discord.Embed(
        title=BOT_NAME,
        description=BOT_CREDIT_TEXT,
        color=discord.Color.red(),
    )
    if BOT_CREDIT:
        embed.add_field(name="Credit", value=BOT_CREDIT, inline=True)
    embed.add_field(name="Default source", value=DEFAULT_SEARCH_SOURCE.title(), inline=True)
    embed.add_field(
        name="Prefixes",
        value=", ".join(f"`{p}`" for p in COMMAND_PREFIXES) + " (slash commands work too)",
        inline=False,
    )
    embed.set_footer(
        text=f"{BOT_NAME}  |  Music Bot" + (f"  |  Credit to {BOT_CREDIT}" if BOT_CREDIT else "")
    )
    await ctx.send(embed=embed)


@bot.command(name="help", aliases=["commands", "h"])
async def help_prefix(ctx: commands.Context):
    prefix = ctx.prefix
    embed = discord.Embed(
        title=f"{BOT_NAME} — commands",
        description=(
            f"Every command below works with `{prefix}` or as a slash command. "
            "You must be in a voice channel to start playback."
        ),
        color=discord.Color.red(),
    )
    embed.add_field(
        name="Playback",
        value=(
            f"`{prefix}play <song or link>` · `{prefix}join` · `{prefix}pause` · "
            f"`{prefix}resume` · `{prefix}skip` · `{prefix}stop` · `{prefix}leave`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Queue",
        value=(
            f"`{prefix}queue` · `{prefix}nowplaying` · `{prefix}clear` · "
            f"`{prefix}remove <pos>` · `{prefix}move <from> <to>` · `{prefix}shuffle`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Sound",
        value=(
            f"`{prefix}volume <0-2>` · `{prefix}seek <seconds>` · "
            f"`{prefix}repeat <off|track|queue>` · `{prefix}autoplay` · `{prefix}reset`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Library",
        value=(
            f"`{prefix}favourite <add|remove|list|play>` · "
            f"`{prefix}playlist <save|load|delete|list>` · `{prefix}say <bengali text>`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Server",
        value=f"`{prefix}247` · `{prefix}safety` · `{prefix}about`",
        inline=False,
    )
    embed.set_footer(text=BOT_CREDIT_TEXT)
    await ctx.send(embed=embed)


# -- Text favourites and playlists -------------------------------------------

@bot.group(name="favourite", aliases=["fav", "favorites"], invoke_without_command=True)
@guild_only()
async def favourite_prefix(ctx: commands.Context):
    await favourite_list_prefix(ctx)


@favourite_prefix.command(name="add")
@guild_only()
async def favourite_add_prefix(ctx: commands.Context):
    player = players.get(ctx.guild.id)

    if player is None or not player.current:
        await safe_reply(ctx, "Nothing is playing.")
        return

    track = player.current
    uid = str(ctx.author.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])

    if len(favs) >= 50:
        await safe_reply(ctx, "You have reached the maximum of 50 favourites. Remove some first.")
        return

    entry = track_to_dict(track)
    if any(f.get("query") == entry["query"] for f in favs):
        await safe_reply(ctx, f"**{escape(trim(track.title, 60))}** is already in your favourites.")
        return

    favs.append(entry)
    data[uid] = favs
    _save_json(FAVOURITES_FILE, data)
    await safe_reply(ctx, f"Added **{escape(trim(track.title, 60))}** to your favourites.")


@favourite_prefix.command(name="remove", aliases=["rm"])
@guild_only()
async def favourite_remove_prefix(ctx: commands.Context, index: int):
    uid = str(ctx.author.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])

    if not favs:
        await safe_reply(ctx, "Your favourites list is empty.")
        return
    if index < 1 or index > len(favs):
        await safe_reply(ctx, f"Invalid index. You have {len(favs)} favourites.")
        return

    removed = favs.pop(index - 1)
    data[uid] = favs
    _save_json(FAVOURITES_FILE, data)
    await safe_reply(
        ctx, f"🗑️ Removed **{escape(trim(removed.get('title', 'Unknown'), 60))}** from favourites."
    )


@favourite_prefix.command(name="list")
@guild_only()
async def favourite_list_prefix(ctx: commands.Context):
    uid = str(ctx.author.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])

    if not favs:
        await safe_reply(ctx, "Your favourites list is empty.")
        return

    embed = discord.Embed(
        title=f"{ctx.author.display_name}'s Favourites",
        color=discord.Color.red(),
    )
    lines = []
    for i, f in enumerate(favs[:25], start=1):
        title = escape(trim(f.get("title", "Unknown"), 60))
        lines.append(f"`{i}.` **{title}** `{format_duration(f.get('duration'))}`")
    if len(favs) > 25:
        lines.append(f"...and **{len(favs) - 25}** more.")
    embed.description = "\n".join(lines)
    embed.set_footer(text=f"{len(favs)}/50 favourites  |  {BOT_CREDIT_TEXT}")
    await ctx.send(embed=embed)


@favourite_prefix.command(name="play")
@guild_only()
async def favourite_play_prefix(ctx: commands.Context, index: int):
    uid = str(ctx.author.id)
    data = _load_json(FAVOURITES_FILE)
    favs = data.get(uid, [])

    if not favs:
        await safe_reply(ctx, "Your favourites list is empty.")
        return
    if index < 1 or index > len(favs):
        await safe_reply(ctx, f"Invalid index. You have {len(favs)} favourites.")
        return

    player = get_player(ctx.guild)
    player.set_text_channel(ctx.channel.id)
    player.pause_expired = False

    try:
        await player.connect_member_voice(ctx.guild, ctx.author)
    except Exception as exc:
        await safe_reply(ctx, trim(str(exc), 200))
        return

    track = dict_to_track(favs[index - 1], ctx.author.id, ctx.author.display_name)

    was_busy = player.busy
    await player.enqueue_many([track])
    player.start()

    if not was_busy:
        return

    await safe_reply(ctx, f"Playing favourite: **{escape(trim(track.title, 80))}**")


@bot.group(name="playlist", aliases=["pl"], invoke_without_command=True)
@guild_only()
async def playlist_prefix(ctx: commands.Context):
    await playlist_list_prefix(ctx)


@playlist_prefix.command(name="save")
@guild_only()
async def playlist_save_prefix(ctx: commands.Context, *, name: str):
    if len(name) > 50:
        await safe_reply(ctx, "Playlist name too long (max 50 chars).")
        return

    player = players.get(ctx.guild.id)
    tracks_to_save = []

    if player is not None:
        if player.current:
            tracks_to_save.append(track_to_dict(player.current))
        tracks_to_save.extend(track_to_dict(t) for t in player.queued_tracks())

    if not tracks_to_save:
        await safe_reply(ctx, "Nothing is playing or queued.")
        return

    tracks_to_save = tracks_to_save[:100]
    uid = str(ctx.author.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})

    if name not in user_playlists and len(user_playlists) >= 20:
        await safe_reply(ctx, "You already have 20 saved playlists. Delete one first.")
        return

    user_playlists[name] = tracks_to_save
    data[uid] = user_playlists
    _save_json(PLAYLISTS_FILE, data)
    await safe_reply(
        ctx, f"Saved **{len(tracks_to_save)}** tracks as playlist **{escape(name)}**."
    )


@playlist_prefix.command(name="load")
@guild_only()
async def playlist_load_prefix(ctx: commands.Context, *, name: str):
    uid = str(ctx.author.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})

    if name not in user_playlists:
        await safe_reply(ctx, f"No playlist named **{escape(name)}** found.")
        return

    player = get_player(ctx.guild)
    player.set_text_channel(ctx.channel.id)
    player.pause_expired = False

    try:
        await player.connect_member_voice(ctx.guild, ctx.author)
    except Exception as exc:
        await safe_reply(ctx, trim(str(exc), 200))
        return

    saved = user_playlists[name]
    tracks = [dict_to_track(d, ctx.author.id, ctx.author.display_name) for d in saved]

    was_busy = player.busy
    dropped = await player.enqueue_many(tracks)
    player.start()

    if not was_busy and len(tracks) == 1:
        return

    note = f" ({dropped} skipped — cap or duplicate)" if dropped else ""
    await safe_reply(
        ctx, f"Loaded **{len(tracks)}** tracks from playlist **{escape(name)}**{note}."
    )


@playlist_prefix.command(name="delete", aliases=["rm"])
@guild_only()
async def playlist_delete_prefix(ctx: commands.Context, *, name: str):
    uid = str(ctx.author.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})

    if name not in user_playlists:
        await safe_reply(ctx, f"No playlist named **{escape(name)}** found.")
        return

    del user_playlists[name]
    data[uid] = user_playlists
    _save_json(PLAYLISTS_FILE, data)
    await safe_reply(ctx, f"Deleted playlist **{escape(name)}**.")


@playlist_prefix.command(name="list")
@guild_only()
async def playlist_list_prefix(ctx: commands.Context):
    uid = str(ctx.author.id)
    data = _load_json(PLAYLISTS_FILE)
    user_playlists = data.get(uid, {})

    if not user_playlists:
        await safe_reply(ctx, "You have no saved playlists.")
        return

    embed = discord.Embed(
        title=f"{ctx.author.display_name}'s Playlists",
        color=discord.Color.blurple(),
    )
    lines = [
        f"`{i}.` **{escape(pname)}**  |  {len(ptracks)} tracks"
        for i, (pname, ptracks) in enumerate(user_playlists.items(), start=1)
    ]
    embed.description = "\n".join(lines)
    embed.set_footer(text=f"{len(user_playlists)}/20 playlists  |  {BOT_CREDIT_TEXT}")
    await ctx.send(embed=embed)


if __name__ == "__main__":
    if _env_flag("VOICE_DEBUG"):
        discord.utils.setup_logging(level=logging.DEBUG, root=False)
    bot.run(DISCORD_TOKEN)