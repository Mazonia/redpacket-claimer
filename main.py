import os
import sys
import re
import json
import time
import asyncio
import logging
import logging.handlers
import argparse
from datetime import datetime, timezone
from typing import Set, Dict, Any, List, Optional
from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.network.connection import ConnectionTcpIntermediate
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from parser import parse_telegram_message
from redemption import BinanceRedeemer

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW("RedPacket-Auto-Claimer")
    except Exception:
        pass

load_dotenv()

console = Console()
LOG_FILE = os.path.abspath("./claimer.log")
STATUS_FILE = os.path.abspath("./worker_status.json")

# A single size-capped, rotating log file (claimer.log, claimer.log.1 ... .3) shared by
# the claimer and Telethon. One handler instance avoids Windows rename/lock clashes.
LOG_MAX_BYTES = max(1, int(os.getenv("LOG_MAX_MB", "5") or 5)) * 1024 * 1024
_log_handler = logging.handlers.RotatingFileHandler(
    LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=3, encoding="utf-8", delay=True
)
_log_handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))

file_logger = logging.getLogger("claimer")
file_logger.setLevel(logging.INFO)
file_logger.propagate = False
if not file_logger.handlers:
    file_logger.addHandler(_log_handler)

# Telethon: route warnings & network errors into the same rotating file
telethon_logger = logging.getLogger("telethon")
telethon_logger.setLevel(logging.WARNING)
if not telethon_logger.handlers:
    telethon_logger.addHandler(_log_handler)
telethon_logger.propagate = False


def log_print(msg: Any, end: str = "\n"):
    """Prints to Rich console and appends clean timestamped text to claimer.log (supports strings, Panels, and renderables)."""
    clean_text = ""
    try:
        if isinstance(msg, str):
            clean_text = re.sub(r'\[/?[a-zA-Z0-9_# =,-]+\]', '', msg)
        else:
            # Handle Rich renderables (Panel, Table, Text) and generic objects
            clean_title = ""
            if hasattr(msg, "title") and msg.title:
                clean_title = re.sub(r'\[/?[a-zA-Z0-9_# =,-]+\]', '', str(msg.title)).strip()

            inner = getattr(msg, "renderable", str(msg))
            clean_inner = re.sub(r'\[/?[a-zA-Z0-9_# =,-]+\]', '', str(inner)).strip()

            if clean_title and clean_inner:
                clean_text = f"--- {clean_title} ---\n{clean_inner}"
            elif clean_title:
                clean_text = f"--- {clean_title} ---"
            else:
                clean_text = clean_inner
    except Exception:
        clean_text = str(msg)

    try:
        clean_text = clean_text.strip("\n")
        if clean_text:
            file_logger.info(clean_text)
    except Exception:
        pass
    console.print(msg, end=end)


def parse_cli_args():
    parser = argparse.ArgumentParser(description="Binance Red Packet & Feed Auto-Claimer")
    parser.add_argument("--status", action="store_true", help="Display background worker health, last redeemed code, and channel status")
    parser.add_argument("--catchup", type=int, default=35, help="Number of recent channel drops to sweep and claim on startup (default: 35)")
    parser.add_argument("--clear-lockout", action="store_true", help="Clear saved Binance lockout state immediately")
    parser.add_argument("--clear-cache", action="store_true", help="Clear claimed codes cache")
    parser.add_argument("--headless", action="store_true", help="Force headless browser mode")
    parser.add_argument("--headful", action="store_true", help="Force visible browser mode")
    parser.add_argument("--enable-square", action="store_true", help="Enable Binance Square Comment-to-Earn quiz claims")
    parser.add_argument("--disable-square", action="store_true", help="Disable Binance Square Comment-to-Earn quiz claims (focus purely on Red Packets)")
    args, _ = parser.parse_known_args()
    return args


def ensure_single_claimer_instance():
    """
    Terminates any older/orphaned instance of this claimer process running
    from this exact directory to prevent session and browser lock conflicts.
    Also terminates the older instance's parent supervisor (cmd.exe / run.bat)
    so it does not auto-restart in a competing loop.
    """
    try:
        import psutil
        cur_pid = os.getpid()
        cur_dir = os.path.abspath(os.path.dirname(__file__)).lower()

        for p in psutil.process_iter(['pid', 'name', 'cmdline', 'exe']):
            try:
                if p.pid == cur_pid:
                    continue
                cmdline = p.info.get('cmdline') or []
                cmd_str = " ".join(cmdline).lower()
                p_name = p.info.get('name', '').lower()
                exe_path = (p.info.get('exe') or '').lower()

                is_in_our_dir = (cur_dir in exe_path) or (cur_dir in cmd_str)
                is_our_claimer = is_in_our_dir and (
                    "redpacket-claimer" in p_name
                    or ("main.py" in cmd_str and ("python" in p_name or "redpacket-claimer" in p_name))
                )

                if is_our_claimer:
                    log_print(f"[dim yellow][!] Terminating previous claimer instance (PID {p.pid})...[/dim yellow]")
                    # 1. Terminate parent supervisor (e.g. run.bat) first so it cannot resurrect this process
                    try:
                        parent = p.parent() if callable(getattr(p, "parent", None)) else None
                        if parent and getattr(parent, "pid", None) != cur_pid:
                            p_parent_name = str(parent.name() if callable(getattr(parent, "name", None)) else getattr(parent, "name", "")).lower()
                            cmd_list = parent.cmdline() if callable(getattr(parent, "cmdline", None)) else getattr(parent, "cmdline", [])
                            p_parent_cmd = " ".join([str(c) for c in (cmd_list or [])]).lower()
                            if ("cmd" in p_parent_name and "run.bat" in p_parent_cmd) or (cur_dir in p_parent_cmd):
                                parent.terminate()
                                try:
                                    parent.wait(timeout=1.0)
                                except Exception:
                                    parent.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                        pass

                    # 2. Terminate any lingering child processes (e.g. browser instances)
                    try:
                        children = p.children(recursive=True) if callable(getattr(p, "children", None)) else []
                        if isinstance(children, (list, tuple)):
                            for child in children:
                                try:
                                    child.terminate()
                                except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                                    pass
                    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                        pass

                    # 3. Terminate the older claimer process
                    try:
                        p.terminate()
                        try:
                            p.wait(timeout=2.0)
                        except Exception:
                            p.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                        pass
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                pass
    except Exception:
        pass


API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")
PHONE = os.getenv("TELEGRAM_PHONE", "").strip()
TARGET_CHANNEL_RAW = os.getenv("TARGET_CHANNEL", "").strip()
HEADLESS_MODE = os.getenv("HEADLESS", "false").lower() == "true"
ENABLE_SQUARE_CLAIMS = os.getenv("ENABLE_SQUARE_CLAIMS", "false").strip().lower() in ("true", "1", "yes")

TARGET_CHANNELS = [c.strip() for c in TARGET_CHANNEL_RAW.split(",") if c.strip()]

if not API_ID or not API_HASH or not TARGET_CHANNELS:
    log_print("[bold red][!] ERROR: TELEGRAM_API_ID, TELEGRAM_API_HASH, and TARGET_CHANNEL must be set in your .env file.[/bold red]")
    log_print("[yellow]    Copy .env.example to .env and fill in your values (see README > Quick start).[/yellow]")
    if sys.stdin and sys.stdin.isatty():
        input("\nPress Enter to exit...")
    sys.exit(1)

CACHE_FILE = os.path.abspath("./claimed_cache.json")
HELD_DROPS_FILE = os.path.abspath("./held_drops.json")
MAX_FRESH_CODE_AGE_SECONDS = 180  # Codes older than 3 minutes are dead in public channels
# Drops older than this are pruned from claimed_cache.json on load. Anything older than
# 24h is never claimed anyway, so a short retention keeps the file small and fast to save.
CACHE_RETENTION_DAYS = max(2, int(os.getenv("CACHE_RETENTION_DAYS", "14") or 14))

# Optional Telegram alerts sent to your own "Saved Messages" chat (wins, lockouts, expired login)
NOTIFY_TELEGRAM = os.getenv("NOTIFY_TELEGRAM", "false").strip().lower() in ("true", "1", "yes")

# Stepped reconnection backoff schedule for internet disconnections / Telegram unreachability
# Ladder: 5s -> 10s -> 20s -> 30s -> 1m -> 3m -> 5m -> 10m -> 20m -> 30m
RETRY_DELAYS = [5, 10, 20, 30, 60, 180, 300, 600, 1200, 1800]


def get_backoff_delay(attempt: int) -> int:
    """Returns backoff delay in seconds for the given failed retry attempt (0-indexed)."""
    if attempt < len(RETRY_DELAYS):
        return RETRY_DELAYS[attempt]
    return RETRY_DELAYS[-1]


def format_delay_text(seconds: int) -> str:
    """Formats delay in seconds into a human-friendly string (e.g. '30s', '1 min', '3 min')."""
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    rem = seconds % 60
    if rem == 0:
        return f"{minutes} min"
    return f"{minutes} min {rem}s"


# Dictionary holding rich metadata for cached items: identifier -> dict
claimed_details: Dict[str, Dict[str, Any]] = {}


def load_claimed_cache() -> Set[str]:
    """
    Loads claimed codes cache from disk.
    Backwards-compatible with:
    - Legacy list of strings: ["CODE1", "CODE2", ...]
    - Detailed list of dicts: [{"identifier": "...", "claimed_at": "...", "channel": "..."}, ...]
    - Dict mapping: {"identifier": {...}}
    """
    global claimed_details
    claimed_set: Set[str] = set()
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, str):
                            code = item.strip()
                            if code:
                                claimed_set.add(code)
                                claimed_details[code] = {
                                    "identifier": code,
                                    "type": "code",
                                    "claimed_at": "Pre-existing cache",
                                    "timestamp": time.time(),
                                    "channel": "Pre-existing",
                                    "status": "claimed",
                                    "message": ""
                                }
                        elif isinstance(item, dict):
                            ident = (item.get("identifier") or item.get("code") or "").strip()
                            if ident:
                                if not item.get("timestamp"):
                                    item["timestamp"] = time.time()
                                claimed_set.add(ident)
                                claimed_details[ident] = item
                elif isinstance(data, dict):
                    items = data.get("items") or data
                    for k, v in items.items():
                        ident = str(k).strip()
                        if ident:
                            claimed_set.add(ident)
                            if isinstance(v, dict):
                                claimed_details[ident] = v
                            else:
                                claimed_details[ident] = {
                                    "identifier": ident,
                                    "type": "code",
                                    "claimed_at": str(v),
                                    "timestamp": time.time(),
                                    "channel": "Historical Cache",
                                    "status": "claimed"
                                }
        except Exception as e:
            log_print(f"[dim yellow][!] Warning loading cache: {e}[/dim yellow]")

    # Prune stale entries so the cache (rewritten on every claim) stays small
    cutoff = time.time() - CACHE_RETENTION_DAYS * 86400
    stale = []
    for k, v in claimed_details.items():
        try:
            ts = float(v.get("timestamp") or 0) if isinstance(v, dict) else 0.0
        except (TypeError, ValueError):
            ts = 0.0
        if 0 < ts < cutoff:
            stale.append(k)
    for k in stale:
        claimed_set.discard(k)
        claimed_details.pop(k, None)
    if stale:
        log_print(f"[dim][i] Pruned {len(stale)} cached drop(s) older than {CACHE_RETENTION_DAYS} days.[/dim]")
    return claimed_set


def save_claimed_cache(cache: Set[str]):
    """
    Persists claimed cache to disk with timestamps, source channels, and statuses.
    Preserves all existing metadata while gracefully supporting legacy entries.
    """
    try:
        records = []
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for ident in cache:
            if ident in claimed_details:
                records.append(claimed_details[ident])
            else:
                record = {
                    "identifier": ident,
                    "type": "code",
                    "claimed_at": now_str,
                    "timestamp": time.time(),
                    "channel": "History Sweep",
                    "status": "claimed",
                    "message": ""
                }
                claimed_details[ident] = record
                records.append(record)

        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)
    except Exception as e:
        log_print(f"[dim yellow][!] Warning: Could not save cache: {e}[/dim yellow]")


def update_worker_status(last_claim: Optional[Dict[str, Any]] = None):
    """
    Persists real-time health, process heartbeat, active channels, and last redeemed code
    to worker_status.json so status.bat and background monitors can inspect worker state anytime.
    """
    try:
        now_ts = time.time()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status_data: Dict[str, Any] = {}
        if os.path.exists(STATUS_FILE):
            try:
                with open(STATUS_FILE, "r", encoding="utf-8") as f:
                    status_data = json.load(f)
            except Exception:
                status_data = {}

        recent = status_data.get("recent_history", [])
        if last_claim:
            # Prepend last_claim if not already top
            if not recent or recent[0].get("identifier") != last_claim.get("identifier"):
                recent.insert(0, last_claim)
                recent = recent[:20]

        is_locked, rem_s, rem_str = (False, 0, "")
        try:
            if "redeemer" in globals() and redeemer:
                is_locked, rem_s, rem_str = redeemer.is_locked_out()
        except Exception:
            pass

        proc_exe = sys.executable or "redpacket-claimer.exe"
        proc_name = "redpacket-claimer.exe" if "redpacket" in proc_exe.lower() else os.path.basename(proc_exe)

        is_tg_connected = False
        try:
            if "client" in globals() and client:
                is_tg_connected = bool(client.is_connected())
        except Exception:
            pass

        is_session_expired = globals().get("SESSION_EXPIRED", False)
        worker_state = "needs_login" if is_session_expired else "running"

        status_data.update({
            "status": worker_state,
            "session_valid": not is_session_expired,
            "login_required": is_session_expired,
            "pid": os.getpid(),
            "process_name": proc_name,
            "executable": proc_exe,
            "started_at": status_data.get("started_at", now_str),
            "last_heartbeat": now_str,
            "last_heartbeat_timestamp": now_ts,
            "headless": HEADLESS_MODE,
            "channels": TARGET_CHANNELS,
            "telegram_connected": is_tg_connected,
            "total_cached_items": len(claimed_items) if "claimed_items" in globals() else 0,
            "queued_held_drops": len(held_drops) if "held_drops" in globals() else 0,
            "lockout_active": is_locked,
            "lockout_remaining_str": rem_str,
            "lockout_remaining_seconds": rem_s,
            "last_code_claimed": last_claim or status_data.get("last_code_claimed"),
            "recent_history": recent
        })

        with open(STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(status_data, f, indent=2)
    except Exception:
        pass


def record_claimed_item(
    item_type: str,
    identifier: str,
    channel: str = "Telegram Drop",
    status: str = "claimed",
    message: str = "",
    reward: str = "",
    timestamp: Optional[float] = None
):
    """
    Records an item as claimed with precise timestamp, source channel, and status.
    Updates in-memory set, claimed_cache.json, and worker_status.json.
    """
    now_ts = timestamp if timestamp is not None else time.time()
    claimed_at_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    entry = {
        "identifier": identifier,
        "type": item_type,
        "claimed_at": claimed_at_str,
        "timestamp": now_ts,
        "channel": channel or "Telegram Drop",
        "status": status,
        "message": message or "",
        "reward": reward or ""
    }
    claimed_items.add(identifier)
    claimed_details[identifier] = entry
    save_claimed_cache(claimed_items)
    update_worker_status(last_claim=entry)


async def notify(text: str):
    """Sends a short alert to your Telegram 'Saved Messages' when NOTIFY_TELEGRAM=true. Never raises."""
    if not NOTIFY_TELEGRAM:
        return
    try:
        if client.is_connected():
            await client.send_message("me", text, link_preview=False)
    except Exception as e:
        file_logger.warning(f"Telegram notification failed: {e}")


def load_held_drops() -> List[Dict[str, Any]]:
    if os.path.exists(HELD_DROPS_FILE):
        try:
            with open(HELD_DROPS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception:
            return []
    return []


def save_held_drops():
    try:
        with open(HELD_DROPS_FILE, "w", encoding="utf-8") as f:
            json.dump(held_drops, f, indent=2)
    except Exception as e:
        log_print(f"[dim yellow][!] Warning: Could not save held drops cache: {e}[/dim yellow]")


held_drops: List[Dict[str, Any]] = load_held_drops()


def enqueue_held_drop(item_type: str, identifier: str, extra: str = "", timestamp: Optional[float] = None, channel: str = ""):
    if identifier in claimed_items:
        return
    if any(item.get("identifier") == identifier for item in held_drops):
        return

    ts = timestamp if timestamp is not None else time.time()
    drop = {
        "type": item_type,
        "identifier": identifier,
        "extra": extra,
        "timestamp": ts,
        "channel": channel
    }
    held_drops.append(drop)
    save_held_drops()
    log_print(f"[bold yellow]📥 Held drop queued for auto-redemption post-lockout: {item_type.upper()} '{identifier}' (Channel: {channel or 'Unknown'})[/bold yellow]")


def format_phone_number(phone_input: str) -> str:
    phone_input = phone_input.strip().replace(" ", "").replace("-", "")
    if not phone_input.startswith("+"):
        console.print(f"[bold yellow][!] Notice: Telegram requires your phone number in international format (e.g. +1234567890).[/bold yellow]")
        if phone_input.startswith("0"):
            country_code = console.input("[bold cyan]Enter your Country Code (e.g. 1 for USA, 44 for UK, 233 for Ghana, 234 for Nigeria): [/bold cyan]").strip().lstrip("+")
            formatted = f"+{country_code}{phone_input[1:]}"
            console.print(f"[bold green][✓] Formatted phone number to: {formatted}[/bold green]")
            return formatted
        else:
            return f"+{phone_input}"
    return phone_input


def phone_callback():
    if PHONE:
        return format_phone_number(PHONE)
    raw_phone = console.input("[bold cyan]Enter your Telegram phone number (with country code, e.g. +1234567890): [/bold cyan]")
    return format_phone_number(raw_phone)


client = TelegramClient(
    'binance_session',
    int(API_ID),
    API_HASH,
    connection=ConnectionTcpIntermediate,
    connection_retries=5,
    retry_delay=2,
    timeout=20,
    auto_reconnect=True
)
redeemer = BinanceRedeemer(headless=HEADLESS_MODE)
claimed_items: Set[str] = load_claimed_cache()
SESSION_EXPIRED: bool = False


async def handle_session_expired(item_type: str, identifier: str, extra: str, ts: float, channel: str):
    """Marks the Binance session as expired, holds the drop, and alerts the user once."""
    global SESSION_EXPIRED
    already_expired = SESSION_EXPIRED
    SESSION_EXPIRED = True
    log_print(Panel(
        f"[bold red]🚫 BINANCE SESSION EXPIRED / LOGIN REQUIRED[/bold red]\n"
        f"[bold white]Cannot claim '{identifier}' because your Binance login session has ended.[/bold white]\n"
        f"[bold yellow]Code held in queue. Please run 'login.bat' to open a browser window and log into Binance.[/bold yellow]",
        title="[bold red]Authentication Required[/bold red]",
        border_style="red"
    ))
    enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
    update_worker_status()
    if not already_expired:
        await notify("⚠️ Red Packet Claimer: your Binance login has expired. Drops are being held. Run login.bat on the PC to sign in again.")


async def process_single_item(
    item_type: str,
    identifier: str,
    extra: str = "",
    timestamp: Optional[float] = None,
    channel: str = "Telegram Drop"
):
    try:
        now_ts = time.time()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if identifier in claimed_items:
            log_print(f"[dim][{now_str}] ↷ Skipping already cached {item_type}: {identifier}[/dim]")
            return

        # Check if account is on active Binance cooldown
        is_locked, remaining_s, remaining_str = redeemer.is_locked_out()
        if is_locked:
            log_print(f"[bold red][{now_str}] ⏳ Account on Binance Lockout ({remaining_str} remaining). Cannot claim '{identifier}' now — holding in queue (Channel: {channel}).[/bold red]")
            enqueue_held_drop(item_type, identifier, extra, timestamp=timestamp, channel=channel)
            return

        # Check if Binance session has expired
        global SESSION_EXPIRED
        if SESSION_EXPIRED:
            log_print(f"[bold red][{now_str}] ⚠️ Binance Session Expired! Holding {item_type} '{identifier}' in queue until login is restored (Channel: {channel}). Run 'login.bat' to log in.[/bold red]")
            enqueue_held_drop(item_type, identifier, extra, timestamp=timestamp, channel=channel)
            return

        ts = timestamp if timestamp is not None else now_ts

        if item_type == "code":
            log_print(f"[bold gold1][{now_str}] ⚡ Claiming Crypto Box Code: [bold white]{identifier}[/bold white] (from [bold cyan]{channel}[/bold cyan])[/bold gold1]")
            res = await redeemer.claim_crypto_box_code(identifier)
            status = res.get("status", "")
            msg = res.get("message", "")
            reward = res.get("reward", "")

            claim_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if status == "success":
                reward_info = f" | Reward: {reward}" if reward else ""
                log_print(f"[bold green][{claim_time_str}] 🎉 [SUCCESS] Claimed Crypto Box code '{identifier}' at {claim_time_str}! (Channel: {channel}){reward_info}[/bold green]")
                record_claimed_item(item_type, identifier, channel=channel, status="success", message=msg, reward=reward, timestamp=time.time())
                redeemer.clear_lockout()
                await notify(f"🎉 Claimed Crypto Box {identifier} from {channel}{reward_info}")
            elif status in ["expired", "already_claimed", "invalid"]:
                status_icon = "❌" if status == "expired" else ("↷" if status == "already_claimed" else "⚠️")
                log_print(f"[yellow][{claim_time_str}] {status_icon} Code '{identifier}' is {status.upper()} (Claim time: {claim_time_str}, Channel: {channel})[/yellow]")
                record_claimed_item(item_type, identifier, channel=channel, status=status, message=msg, timestamp=time.time())
                redeemer.clear_lockout()
            elif status == "rate_limited":
                rem_str = redeemer.get_lockout_remaining_str()
                log_print(Panel(
                    f"[bold red]🚫 BINANCE RATE LIMIT / LOCKOUT ACTIVATED[/bold red]\n"
                    f"[bold white]Code '[bold yellow]{identifier}[/bold yellow]' from [bold cyan]{channel}[/bold cyan] was queued for auto-redemption when lockout expires.[/bold white]\n"
                    f"[bold yellow]Bot is pausing claims for {rem_str} to protect your account.[/bold yellow]",
                    title="[bold red]Rate Limit Alert[/bold red]",
                    border_style="red"
                ))
                enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
                await notify(f"⏳ Binance rate limit hit. Claims paused for {rem_str}; held drops will be retried automatically.")
            elif status == "session_expired":
                await handle_session_expired(item_type, identifier, extra, ts, channel)
            elif status in ["server_error", "network_timeout"]:
                log_print(f"[bold yellow][{claim_time_str}] [!] Code '{identifier}' hit {status} ({msg}). Not cached.[/bold yellow]")
                if (time.time() - ts) < MAX_FRESH_CODE_AGE_SECONDS:
                    log_print(f"[bold cyan][{claim_time_str}] 📥 Code '{identifier}' is fresh (< 3m old). Enqueued in held drops to retry when internet stabilizes.[/bold cyan]")
                    enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
            else:
                log_print(f"[bold yellow][{claim_time_str}] [!] Code '{identifier}' returned status '{status}' ({msg}). Not cached.[/bold yellow]")

        elif item_type == "square":
            log_print(f"[bold gold1][{now_str}] ⚡ Claiming Binance Square Post: [bold white]{identifier}[/bold white] (Answer: [bold yellow]{extra}[/bold yellow], Channel: [bold cyan]{channel}[/bold cyan])[/bold gold1]")
            res = await redeemer.claim_binance_square_red_packet(identifier, extra)
            status = res.get("status", "")
            msg = res.get("message", "")

            claim_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if status in ["success", "submitted", "opened", "expired", "already_claimed", "invalid", "blocked"]:
                log_print(f"[bold green][{claim_time_str}] [✓] Square post '{identifier}' processed ({status}) at {claim_time_str}! (Channel: {channel})[/bold green]")
                record_claimed_item(item_type, identifier, channel=channel, status=status, message=msg, timestamp=time.time())
                redeemer.clear_lockout()
            elif status == "rate_limited":
                rem_str = redeemer.get_lockout_remaining_str()
                log_print(f"[bold red][{claim_time_str}] 🚫 Lockout active ({rem_str} remaining). Square post '{identifier}' held in queue.[/bold red]")
                enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
            elif status == "session_expired":
                await handle_session_expired(item_type, identifier, extra, ts, channel)
            elif status in ["server_error", "network_timeout"]:
                log_print(f"[bold yellow][{claim_time_str}] [!] Square post '{identifier}' hit {status}. Not cached.[/bold yellow]")
                if (time.time() - ts) < MAX_FRESH_CODE_AGE_SECONDS:
                    log_print(f"[bold cyan][{claim_time_str}] 📥 Square post '{identifier}' is fresh. Enqueued in held drops to retry when internet stabilizes.[/bold cyan]")
                    enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
            else:
                log_print(f"[bold yellow][{claim_time_str}] [!] Square post '{identifier}' returned '{status}'. Not cached.[/bold yellow]")

        elif item_type == "url":
            log_print(f"[bold gold1][{now_str}] ⚡ Opening Red Packet Link: [bold white]{identifier}[/bold white] (Channel: [bold cyan]{channel}[/bold cyan])[/bold gold1]")
            res = await redeemer.claim_red_packet_url(identifier)
            status = res.get("status", "")
            msg = res.get("message", "")

            claim_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if status in ["success", "opened", "expired", "already_claimed", "invalid", "blocked"]:
                log_print(f"[bold green][{claim_time_str}] [✓] Red Packet URL '{identifier}' processed ({status}) at {claim_time_str}! (Channel: {channel})[/bold green]")
                record_claimed_item(item_type, identifier, channel=channel, status=status, message=msg, timestamp=time.time())
                redeemer.clear_lockout()
            elif status == "rate_limited":
                rem_str = redeemer.get_lockout_remaining_str()
                log_print(f"[bold red][{claim_time_str}] 🚫 Lockout active ({rem_str} remaining). Link '{identifier}' held in queue.[/bold red]")
                enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
            elif status == "session_expired":
                await handle_session_expired(item_type, identifier, extra, ts, channel)
            elif status in ["server_error", "network_timeout"]:
                log_print(f"[bold yellow][{claim_time_str}] [!] Link '{identifier}' hit {status}. Not cached.[/bold yellow]")
                if (time.time() - ts) < MAX_FRESH_CODE_AGE_SECONDS:
                    log_print(f"[bold cyan][{claim_time_str}] 📥 Link '{identifier}' is fresh. Enqueued in held drops to retry when internet stabilizes.[/bold cyan]")
                    enqueue_held_drop(item_type, identifier, extra, timestamp=ts, channel=channel)
            else:
                log_print(f"[bold yellow][{claim_time_str}] [!] Link '{identifier}' returned '{status}'. Not cached.[/bold yellow]")
    except Exception as e:
        log_print(f"[bold red][!] Error while processing {item_type} '{identifier}': {e}[/bold red]")
        try:
            await redeemer.ensure_browser_alive()
        except Exception:
            pass


async def scan_and_claim_history(channel_entities: List[Any], catchup_limit: int = 35):
    console.print(Panel(
        "[bold cyan]🔍 Starting Intelligent Channel History Sweep...[/bold cyan]\n"
        f"[bold white]• Catch-Up Target:[/bold white] Up to {catchup_limit} recent drops from channel history.\n"
        "[bold white]• Circuit Breaker:[/bold white] Safe pauses between dead drops to protect account from Binance lockouts.",
        title="[bold yellow]Catch-Up & History Sweep Mode[/bold yellow]"
    ))

    now = datetime.now(timezone.utc)
    pending_items: List[Dict[str, Any]] = []
    ancient_codes_indexed = 0

    for entity in channel_entities:
        chat_name = str(entity)
        try:
            chat = await client.get_entity(entity)
            chat_name = getattr(chat, 'title', getattr(chat, 'username', str(entity)))
        except Exception:
            pass

        console.print(f"[cyan][+] Scanning recent messages from '[bold white]{chat_name}[/bold white]'...[/cyan]")

        try:
            channel_items = []
            async for msg in client.iter_messages(entity, limit=80):
                if not msg.raw_text or not msg.date:
                    continue

                msg_age_seconds = (now - msg.date).total_seconds()
                parsed = parse_telegram_message(msg)

                for c in parsed.get("codes", []):
                    if c in claimed_items:
                        continue
                    if msg_age_seconds > 86400:  # Older than 24 hours
                        claimed_items.add(c)
                        ancient_codes_indexed += 1
                    else:
                        channel_items.append({
                            "type": "code",
                            "identifier": c,
                            "extra": "",
                            "date": msg.date,
                            "age_s": int(msg_age_seconds),
                            "channel": chat_name
                        })

                for rp_url in parsed.get("red_packet_urls", []):
                    if rp_url in claimed_items:
                        continue
                    if msg_age_seconds > 86400:
                        claimed_items.add(rp_url)
                        ancient_codes_indexed += 1
                    else:
                        channel_items.append({
                            "type": "url",
                            "identifier": rp_url,
                            "extra": "",
                            "date": msg.date,
                            "age_s": int(msg_age_seconds),
                            "channel": chat_name
                        })

                if ENABLE_SQUARE_CLAIMS:
                    sq_urls = parsed.get("square_urls", [])
                    answers = parsed.get("answers", [])
                    if sq_urls and answers:
                        url = sq_urls[0]
                        ans = answers[0]
                        if url not in claimed_items:
                            if msg_age_seconds > 86400:
                                claimed_items.add(url)
                                ancient_codes_indexed += 1
                            else:
                                channel_items.append({
                                    "type": "square",
                                    "identifier": url,
                                    "extra": ans,
                                    "date": msg.date,
                                    "age_s": int(msg_age_seconds),
                                    "channel": chat_name
                                })

            # Sort channel drops chronologically (oldest in the recent window first)
            channel_items.sort(key=lambda x: x["date"])
            # Take up to catchup_limit for this channel
            pending_items.extend(channel_items[-catchup_limit:] if len(channel_items) > catchup_limit else channel_items)

        except Exception as e:
            console.print(f"[yellow][!] Notice while scanning history from {chat_name}: {e}[/yellow]")

    if ancient_codes_indexed > 0:
        save_claimed_cache(claimed_items)
        console.print(f"[dim green][✓] Pre-cached {ancient_codes_indexed} ancient (>24h) drops.[/dim green]")

    history_table = Table(title=f"📋 History Sweep Summary ({len(pending_items)} Recent Drops Found)", show_header=True, header_style="bold magenta")
    history_table.add_column("#", style="dim", width=4)
    history_table.add_column("Type", style="cyan", width=12)
    history_table.add_column("Item / Code / URL", style="bold white")
    history_table.add_column("Age", style="bold yellow")
    history_table.add_column("Status", style="bold")

    idx = 1
    for item in pending_items:
        age_str = f"{item['age_s'] // 60}m ago" if item['age_s'] >= 60 else f"{item['age_s']}s ago"
        history_table.add_row(str(idx), item["type"].capitalize(), item["identifier"], age_str, "[bold green]Ready To Claim[/bold green]")
        idx += 1

    if not pending_items:
        history_table.add_row("-", "All Clear", "No unhandled recent drops in channel history", "-", "[dim]Up to date[/dim]")

    console.print(history_table)

    # Process catch-up items
    if pending_items:
        log_print(f"\n[bold cyan]▶ Attempting to redeem {len(pending_items)} missed / recent drops...[/bold cyan]")
        for item in pending_items:
            is_locked, _, _ = redeemer.is_locked_out()
            ch_name = item.get("channel", "History Sweep")
            if is_locked:
                log_print("[bold red]⏳ Cooldown encountered during catch-up sweep. Remaining items placed in held queue.[/bold red]")
                enqueue_held_drop(item["type"], item["identifier"], item["extra"], timestamp=item["date"].timestamp(), channel=ch_name)
                continue
            await process_single_item(item["type"], item["identifier"], item["extra"], timestamp=item["date"].timestamp(), channel=ch_name)

    log_print("\n[bold green][✓] Channel history sweep completed smoothly![/bold green]\n")


@client.on(events.NewMessage(chats=TARGET_CHANNELS))
async def live_message_handler(event):
    try:
        try:
            chat = await event.get_chat()
            chat_name = getattr(chat, 'title', getattr(chat, 'username', 'Channel'))
        except Exception:
            chat_name = "Channel"

        message_text = event.raw_text or ""
        log_print(Panel(message_text, title=f"[bold green]📩 New Drop from {chat_name}[/bold green]", border_style="green"))

        msg_timestamp = time.time()
        if event.message and event.message.date:
            msg_timestamp = event.message.date.timestamp()

        parsed = parse_telegram_message(event.message if event.message else message_text)
        codes = parsed.get("codes", [])
        square_urls = parsed.get("square_urls", [])
        red_packet_urls = parsed.get("red_packet_urls", [])
        answers = parsed.get("answers", [])

        if not codes and not square_urls and not red_packet_urls:
            log_print("[dim][i] Post received, but no red packet codes or reward links found.[/dim]\n")
            return

        # Handle Square Posts
        if square_urls:
            if ENABLE_SQUARE_CLAIMS:
                for sq_url in square_urls:
                    ans = answers[0] if answers else ""
                    await process_single_item("square", sq_url, ans, timestamp=msg_timestamp, channel=chat_name)
            else:
                log_print(f"[dim]ℹ️ Binance Square drop detected ({len(square_urls)} post{'s' if len(square_urls)>1 else ''}), but Square claims are disabled (focused on Red Packets). Set ENABLE_SQUARE_CLAIMS=true in .env to enable.[/dim]\n")

        for code in codes:
            await process_single_item("code", code, timestamp=msg_timestamp, channel=chat_name)

        for rp_url in red_packet_urls:
            await process_single_item("url", rp_url, timestamp=msg_timestamp, channel=chat_name)

    except Exception as e:
        log_print(f"[bold red][!] Error handling live drop: {e}[/bold red]\n")


async def keepalive_watchdog():
    """
    Periodically checks MTProto connectivity to Telegram servers.
    Detects if the socket connection was severed (e.g. WinError 64) or pings time out.
    If disconnected or failing pings consecutively, cleanly forces client disconnect
    to kick off the supervisor reconnection ladder.
    Also updates worker_status.json heartbeat so background health can be verified.
    """
    from telethon.tl.functions import PingRequest
    consecutive_timeouts = 0
    consecutive_disconnected = 0

    while True:
        try:
            await asyncio.sleep(20)
            update_worker_status()

            if not client.is_connected():
                consecutive_disconnected += 1
                log_print(f"[dim yellow][!] Telegram client connection lost ({consecutive_disconnected}/2)...[/dim yellow]")
                if consecutive_disconnected >= 2:
                    log_print("[bold yellow][!] Telegram connection severed. Triggering reconnection ladder...[/bold yellow]")
                    consecutive_disconnected = 0
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                continue

            consecutive_disconnected = 0
            try:
                await asyncio.wait_for(client(PingRequest(ping_id=0)), timeout=12.0)
                consecutive_timeouts = 0
            except (asyncio.TimeoutError, ConnectionError, OSError, Exception) as e:
                consecutive_timeouts += 1
                log_print(f"[dim yellow][!] Telegram keepalive ping notice ({consecutive_timeouts}/3): {e}[/dim yellow]")
                if consecutive_timeouts >= 3:
                    log_print("[bold yellow][!] 3 consecutive Telegram keepalive pings timed out. Triggering reconnection ladder...[/bold yellow]")
                    consecutive_timeouts = 0
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def connect_and_listen(catchup_limit: int = 35):
    """
    Manages Telegram client connection and live listening with the stepped backoff
    ladder in RETRY_DELAYS (5s -> 10s -> ... -> 30m).
    """
    attempt = 0
    resolved_entities = []

    while True:
        try:
            if not client.is_connected():
                log_print(f"\n[bold cyan][+] Connecting to Telegram...[/bold cyan]")
                if not os.path.exists("binance_session.session"):
                    await client.start(phone=phone_callback)
                else:
                    try:
                        await client.connect()
                        if not await client.is_user_authorized():
                            await client.start(phone=phone_callback)
                    except Exception:
                        await client.start(phone=phone_callback)

            try:
                me = await client.get_me()
                user_display = getattr(me, 'first_name', 'Authorized User') if me else 'Telegram User'
            except Exception:
                user_display = 'Telegram User'

            if attempt > 0:
                log_print(f"[bold green]🌐 [✓] Internet Restored! Reconnected to Telegram as [bold white]{user_display}[/bold white]![/bold green]\n")
            else:
                log_print(f"[bold green][✓] Telegram connected successfully as [bold white]{user_display}[/bold white]![/bold green]\n")

            # Reset backoff attempt counter on successful connection
            attempt = 0

            # Resolve target channels
            resolved_entities = []
            for ch in TARGET_CHANNELS:
                try:
                    entity = await client.get_entity(ch)
                    resolved_entities.append(entity)
                except Exception as e:
                    log_print(f"[yellow][!] Notice: Could not resolve channel '{ch}' directly, using raw handle: {e}[/yellow]")
                    resolved_entities.append(ch)

            # Catch-up history sweep for fresh drops received during downtime/start
            await scan_and_claim_history(resolved_entities, catchup_limit=catchup_limit)

            log_print(f"[bold gold1]📡 Bot is actively listening for live drops on: {', '.join(TARGET_CHANNELS)}... (Press Ctrl+C to stop)[/bold gold1]\n")

            # Start keepalive watchdog task alongside run_until_disconnected
            watchdog_task = asyncio.create_task(keepalive_watchdog())
            try:
                await client.run_until_disconnected()
            finally:
                watchdog_task.cancel()
                try:
                    await watchdog_task
                except (asyncio.CancelledError, Exception):
                    pass

            log_print("[bold yellow][!] Telegram connection disconnected.[/bold yellow]")

        except asyncio.CancelledError:
            log_print("[dim yellow][!] Telegram listener interrupted across sleep/power transition. Auto-reconnecting in 3s...[/dim yellow]")
            await asyncio.sleep(3)
            continue
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log_print(f"[bold red][!] Telegram connection error: {e}[/bold red]")

        # Cleanly disconnect any stale socket handles before backoff
        try:
            if client.is_connected():
                await client.disconnect()
        except Exception:
            pass

        # Disconnection occurred - enter backoff ladder
        delay = get_backoff_delay(attempt)
        delay_formatted = format_delay_text(delay)
        attempt_num = attempt + 1
        ladder_summary = "5s → 10s → 20s → 30s → 1m → 3m → 5m → 10m → 20m → 30m"

        log_print(Panel(
            f"[bold red]🔌 TELEGRAM DISCONNECTED / UNREACHABLE[/bold red]\n"
            f"[bold white]Internet is disconnected or Telegram servers cannot be reached.[/bold white]\n"
            f"[bold yellow]Retrying in [bold cyan]{delay_formatted}[/bold cyan] (Attempt #{attempt_num}).[/bold yellow]\n"
            f"[dim]Backoff Sequence: {ladder_summary}[/dim]",
            title="[bold red]Network Reconnection Manager[/bold red]",
            border_style="red"
        ))

        # Perform interactive live countdown wait
        try:
            with console.status(f"[bold yellow]⏳ Reconnecting to Telegram in {delay_formatted} (Attempt #{attempt_num})...[/bold yellow]", spinner="dots") as status:
                for remaining in range(delay, 0, -1):
                    if remaining % 60 == 0 or remaining in [45, 30, 15, 10, 5, 4, 3, 2, 1]:
                        status.update(f"[bold yellow]⏳ Telegram offline. Reconnecting in {format_delay_text(remaining)} (Attempt #{attempt_num})...[/bold yellow]")
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            log_print("[dim yellow][!] Sleep/resume event detected during countdown. Re-initiating connection immediately...[/dim yellow]")
            continue
        except KeyboardInterrupt:
            raise

        attempt += 1


async def lockout_queue_monitor():
    """
    Background worker that continuously monitors Binance lockout status.
    Once lockout expires, automatically processes all queued held drops that are still fresh.
    """
    while True:
        try:
            await asyncio.sleep(2)
            if not held_drops:
                continue

            # If session was marked expired, check if login was restored by external login.py
            global SESSION_EXPIRED
            if SESSION_EXPIRED:
                if os.path.exists(STATUS_FILE):
                    try:
                        with open(STATUS_FILE, "r", encoding="utf-8") as f:
                            sdata = json.load(f)
                        if sdata.get("session_valid") is True and not sdata.get("login_required"):
                            SESSION_EXPIRED = False
                            log_print("[bold green]✓ Binance login session restoration detected! Resuming auto-claimer processing.[/bold green]")
                    except Exception:
                        pass
                if SESSION_EXPIRED:
                    continue

            is_locked, remaining_s, remaining_str = redeemer.is_locked_out()
            if is_locked:
                continue

            # Ensure browser session is initialized before claiming held drops
            if not redeemer.context or not redeemer.page:
                await asyncio.sleep(1)
                continue

            # Lockout cleared and we have held drops!
            drops_to_process = list(held_drops)
            console.print(Panel(
                f"[bold green]🔓 BINANCE LOCKOUT EXPIRED / CLEARED![/bold green]\n"
                f"[bold white]Auto-entering {len(drops_to_process)} held drop(s) queued during lockout...[/bold white]",
                title="[bold green]Auto-Redeeming Held Drops[/bold green]",
                border_style="green"
            ))

            now_ts = time.time()
            for item in drops_to_process:
                # Remove from held_drops list and save state
                if item in held_drops:
                    held_drops.remove(item)
                    save_held_drops()

                item_type = item.get("type", "code")
                identifier = item.get("identifier", "")
                extra = item.get("extra", "")
                ts = item.get("timestamp", now_ts)

                if identifier in claimed_items:
                    continue

                if item_type == "square" and not ENABLE_SQUARE_CLAIMS:
                    console.print(f"[dim]↷ Skipping held Square drop '{identifier}' (Square claims currently disabled).[/dim]")
                    continue

                age = now_ts - ts
                if age > 86400:  # Older than 24 hours
                    console.print(f"[dim yellow]↷ Skipping held {item_type} '{identifier}' ({int(age)}s old) — ancient drop to protect account.[/dim yellow]")
                    claimed_items.add(identifier)
                    save_claimed_cache(claimed_items)
                    continue

                log_print(f"[bold cyan]⚡ Auto-entering held drop ({int(age)}s old): [bold white]{identifier}[/bold white] (Channel: {item.get('channel', 'Held Drop')})[/bold cyan]")
                await process_single_item(item_type, identifier, extra, timestamp=ts, channel=item.get("channel", "Held Drop"))

                # If processing this drop triggered lockout again, pause remaining
                is_locked_now, _, rem_str_now = redeemer.is_locked_out()
                if is_locked_now:
                    log_print(f"[bold red]⏳ Re-entered Binance lockout ({rem_str_now} remaining). Remaining held drops will stay queued.[/bold red]")
                    break

        except asyncio.CancelledError:
            break
        except Exception as e:
            log_print(f"[dim yellow][!] Notice in lockout queue monitor: {e}[/dim yellow]")
            await asyncio.sleep(5)


async def main():
    cli_args = parse_cli_args()

    if getattr(cli_args, "status", False):
        try:
            from check_worker import show_worker_dashboard
            show_worker_dashboard()
            return
        except Exception as e:
            console.print(f"[bold red]Error running status check: {e}[/bold red]")
            return

    global HEADLESS_MODE, ENABLE_SQUARE_CLAIMS, SESSION_EXPIRED
    if cli_args.headless:
        HEADLESS_MODE = True
        redeemer.headless = True
    elif cli_args.headful:
        HEADLESS_MODE = False
        redeemer.headless = False

    if cli_args.enable_square:
        ENABLE_SQUARE_CLAIMS = True
    elif cli_args.disable_square:
        ENABLE_SQUARE_CLAIMS = False

    if cli_args.clear_lockout:
        redeemer.clear_lockout()
        log_print("[bold green][✓] Manually cleared Binance lockout state on startup.[/bold green]")

    if cli_args.clear_cache:
        claimed_items.clear()
        save_claimed_cache(claimed_items)
        log_print("[bold green][✓] Cleared claimed codes cache.[/bold green]")

    # Publish startup health to worker_status.json
    update_worker_status()

    is_locked, remaining_s, remaining_str = redeemer.is_locked_out()
    lockout_status = f"[bold red]Active ({remaining_str} remaining)[/bold red]" if is_locked else "[bold green]Clear (Ready to Claim)[/bold green]"
    square_status = "[bold green]Enabled[/bold green]" if ENABLE_SQUARE_CLAIMS else "[dim yellow]Disabled (100% Focused on Red Packets)[/dim yellow]"

    table = Table(title="🚀 Binance Red Packet & Feed Auto-Claimer", show_header=True, header_style="bold magenta")
    table.add_column("Setting", style="dim", width=25)
    table.add_column("Value", style="bold green")
    table.add_row("Target Channels", ", ".join(TARGET_CHANNELS))
    table.add_row("Square / Feed Claims", square_status)
    table.add_row("Browser Mode", "Headless" if HEADLESS_MODE else "Visible (Headful)")
    table.add_row("Redemption URL", "https://www.binance.com/en/my/wallet/account/payment/cryptobox")
    table.add_row("Session Directory", "./user_data")
    table.add_row("Cached Items", str(len(claimed_items)))
    table.add_row("Queued Held Drops", f"{len(held_drops)} item(s)")
    table.add_row("Lockout Status", lockout_status)
    table.add_row("Catch-Up Sweep Limit", f"{cli_args.catchup} recent drops")
    table.add_row("Telegram Alerts", "Saved Messages" if NOTIFY_TELEGRAM else "[dim]Off (set NOTIFY_TELEGRAM=true)[/dim]")
    table.add_row("Auto-Reconnect Ladder", "5s → 10s → 20s → 30s → 1m → 3m → 5m → 10m → 20m → 30m")
    console.print(table)

    if is_locked:
        log_print(Panel(
            f"[bold red]⚠️ ACTIVE BINANCE RATE LIMIT DETECTED[/bold red]\n"
            f"[bold white]Your Binance account is on cooldown ({remaining_str} remaining).[/bold white]\n"
            f"[bold yellow]The bot is running in stealth listener mode. Drops will be queued and auto-redeemed once lockout expires.[/bold yellow]\n"
            f"[dim cyan]Tip: If you tested a code manually and it worked, pass --clear-lockout flag to reset this timer.[/dim cyan]",
            title="[bold yellow]Protection Mode Active[/bold yellow]",
            border_style="yellow"
        ))

    try:
        await redeemer.initialize()
        is_logged_in = await redeemer.check_login_status()
        SESSION_EXPIRED = not is_logged_in
        update_worker_status()
        if SESSION_EXPIRED:
            log_print("[bold red][!] Binance is not logged in. Drops will be held until you run login.bat.[/bold red]")
    except Exception as e:
        log_print(f"[bold red][!] Initial browser startup notice: {e}[/bold red]")

    lockout_task = asyncio.create_task(lockout_queue_monitor())

    try:
        while True:
            try:
                await redeemer.ensure_browser_alive()
                await connect_and_listen(catchup_limit=cli_args.catchup)
            except KeyboardInterrupt:
                raise
            except Exception as e:
                log_print(f"\n[bold red][!] Main listener encountered error: {e}[/bold red]")
                log_print("[bold yellow]🔄 Restarting listener in 5s...[/bold yellow]")
                await asyncio.sleep(5)
    finally:
        lockout_task.cancel()
        try:
            await lockout_task
        except (asyncio.CancelledError, Exception):
            pass
        try:
            if client.is_connected():
                await client.disconnect()
        except Exception:
            pass
        try:
            await redeemer.close()
        except Exception:
            pass
        try:
            if os.path.exists(STATUS_FILE):
                with open(STATUS_FILE, "r", encoding="utf-8") as f:
                    sdata = json.load(f)
                sdata["status"] = "stopped"
                with open(STATUS_FILE, "w", encoding="utf-8") as f:
                    json.dump(sdata, f, indent=2)
        except Exception:
            pass


if __name__ == "__main__":
    ensure_single_claimer_instance()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log_print("\n[bold yellow][!] Bot stopped by user.[/bold yellow]")
        sys.exit(0)
    except Exception as e:
        log_print(f"\n[bold red][!] Unhandled Error: {e}[/bold red]")
        import traceback
        traceback.print_exc()
        if sys.stdin and hasattr(sys.stdin, "isatty") and sys.stdin.isatty():
            input("\nPress Enter to exit...")
        else:
            time.sleep(5)
        sys.exit(1)
