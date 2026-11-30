# 🎁 Binance Red Packet & Binance Square Auto-Claimer

[![Tests](https://github.com/Mazonia/redpacket-claimer/actions/workflows/tests.yml/badge.svg)](https://github.com/Mazonia/redpacket-claimer/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows-0078D6?logo=windows&logoColor=white)

A high-performance, automated Python application that monitors Telegram channels for Binance Red Packet (Crypto Box) codes and Binance Square Comment-to-Earn reward drops, automatically redeeming them on Binance in real-time.

---

## ✨ Features

- **⚡ Direct Red Packet / Crypto Box Claiming**:
  - Automatically captures dropped codes (e.g. `🎁  I8C23DTN`, `BP...`) and claims them on the official Binance Crypto Box page (`https://www.binance.com/en/my/wallet/account/payment/cryptobox`).
  - Auto-clicks **Claim Now** and the **Open** modal to credit rewards directly to your Binance Funding Wallet.

- **💬 Binance Square Comment-to-Earn Automation**:
  - Detects Binance Feed / Square posts (e.g. `app.binance.com/uni-qr/cpos/...` or `binance.com/en/square/post/...`).
  - Extracts answers enclosed in `❕...❕` (e.g. `𝑨𝒏𝒔𝒘𝒆𝒓 :❕20.8k❕`).
  - Automatically opens the post, fills the answer into the answer/comment box, submits, and claims the reward!

- **🛡️ Intelligent Anti-Ban & Rate Limit Protection**:
  - **Live Lockout Detection & Time Parsing**: Automatically extracts exact Binance cooldown durations (e.g., *"Please try again in 04 hour(s) and 19 minute(s)"*), pauses claims, and persists lockout timestamps to prevent ban extensions.
  - **Circuit Breaker System**: Automatically halts claims for 75 seconds if multiple consecutive dead/invalid codes are encountered, avoiding anti-bruteforce account lockouts.
  - **Smart Historical Freshness Gating**: Only attempts to claim drops younger than 3 minutes; older historical codes are automatically pre-cached without submitting dead codes to Binance.

- **📶 Unstable & Low-Bandwidth Internet Resilience**:
  - **In-Page Session Recycling**: Reuses the active Crypto Box page and input field without re-downloading megabytes of Binance single-page-app bundles for every code, slashing bandwidth by 95% and eliminating reload errors.
  - **In-Flight Response Awaiting**: Actively polls for up to 12s and detects button loading spinners to wait for slow backend responses over high-latency cellular/Wi-Fi without premature timeouts.
  - **Page Chrome & Locale Noise Filtering**: Filters out site-wide navbar headers, footers, and currency/language dialogs, eliminating false-positive unknown statuses (e.g. *"English English USD-$"*).
  - **Automated Transient Retries**: Automatically retries codes up to 3 times with session recovery on server errors (500/502/503/504) or network latency timeouts instead of dropping them.
  - **Comprehensive Offline & Network Error Recovery**: Detects both Binance HTTP server errors and Chromium network disconnection screens (`ERR_INTERNET_DISCONNECTED`, `ERR_NAME_NOT_RESOLVED`, `ERR_CONNECTION_RESET`, `ERR_TIMED_OUT`) with progressive backoff navigation.
  - **Fast-Recovery Reconnect Ladder**: Rapid reconnection schedule starting at 5s (`5s` ➔ `10s` ➔ `20s` ➔ `30s` ➔ `1 min` ➔ `3 min` ➔ `5 min` ➔ `10 min` ➔ `20 min` ➔ `30 min`), ensuring brief connection drops are recovered within seconds.
  - **Held Drops Queue Recovery**: Automatically queues fresh drops received during network outages and claims them the moment connection is restored.

- **💾 Local Cache & Duplicate Prevention**:
  - Keeps a local `claimed_cache.json` to prevent re-submitting previously processed codes.
  - Entries older than `CACHE_RETENTION_DAYS` (default 14) are pruned automatically, so the cache stays small and fast.

- **🔔 Phone Alerts via Telegram (optional)**:
  - Set `NOTIFY_TELEGRAM=true` and the bot messages your own **Saved Messages** chat when it claims a box, hits a Binance rate limit, or your Binance login expires. Useful when it runs hidden in the background.

- **🧾 Size-Capped Logs**:
  - `claimer.log` rotates at `LOG_MAX_MB` (default 5 MB) and keeps 3 old files, instead of growing forever.

- **🛡️ Strict Process Isolation & Non-Interference**:
  - Browser lock cleanup strictly targets processes explicitly bound to this bot's local `./user_data/` directory.
  - Never touches or terminates external Chrome/Edge browsers, user trading bots, or other Playwright sessions running on the machine.

- **🔐 100% Private & Persistent Session**:
  - **Telegram Session**: Telethon runs locally on your machine. No tokens or messages are shared externally.
  - **Binance Session**: Uses Playwright's persistent Chromium browser context (`./user_data/`). Log into Binance **once** manually with 2FA; your session is preserved across runs.

- **🎨 Modern Rich Terminal UI**:
  - Colored tables, live drop panels, lockout countdown status, reconnection spinners, and humanized stealth delays.

---

## 📁 Project Architecture

```
binance-auto-claimer/
├── main.py            # Orchestrator: Freshness filtering, Telegram listener, watchdog & dispatcher
├── parser.py          # Regex parser: Isolates 8-char codes, Binance Square links & answers
├── redemption.py      # Playwright engine: In-flight awaiter, noise filter, error recovery & claiming
├── test_claimer.py    # Test suite: Comprehensive unit tests for parser, redemption & reconnect
├── requirements.txt   # Python dependencies
├── run.bat            # Windows launcher (runs as dedicated redpacket-claimer.exe)
├── .env.example       # Template configuration file
├── .gitignore         # Protects credentials, session files, and browser cookies
└── README.md          # Project documentation
```

---

## 🚀 Getting Started

### 1. Prerequisites
- Windows 10/11 (the helper `.bat` / autostart scripts are Windows-only; `main.py` itself is cross-platform)
- Python 3.10+
- A Binance account
- A Telegram account with API credentials from [my.telegram.org](https://my.telegram.org)

### 2. Installation

Clone the repository and install dependencies:
```bash
git clone https://github.com/Mazonia/redpacket-claimer.git
cd redpacket-claimer

pip install -r requirements.txt
python -m playwright install chromium
```

### 3. Configuration

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Open `.env` and fill in your details:
   ```env
   # Telegram API Credentials (from https://my.telegram.org)
   TELEGRAM_API_ID=your_api_id_here
   TELEGRAM_API_HASH=your_api_hash_here

   # Your Telegram phone number in international format (+...)
   TELEGRAM_PHONE=+1234567890

   # Target Channels to monitor
   TARGET_CHANNEL=@channel_one, @channel_two

   # Playwright Configuration
   HEADLESS=false
   USER_DATA_DIR=./user_data

   # Feature Toggle: Binance Square / Feed Comment-to-Earn Quiz Claims
   # false (default): 100% focused on high-speed Red Packet / Crypto Box codes
   # true: also opens Binance Square posts to submit answers and claim rewards
   ENABLE_SQUARE_CLAIMS=false
   ```

### Optional settings

| Variable | Default | What it does |
| :--- | :--- | :--- |
| `NOTIFY_TELEGRAM` | `false` | Send claim / rate-limit / login-expired alerts to your Telegram *Saved Messages* |
| `LOG_MAX_MB` | `5` | Size at which `claimer.log` rotates (3 backups kept) |
| `CACHE_RETENTION_DAYS` | `14` | How long claimed codes are remembered (minimum 2) |

---

## 🏃 Running the Auto-Claimer

Start the application:
```bash
python main.py
```

### CLI Command Options:
| Flag | Description | Example |
| :--- | :--- | :--- |
| `--status` | Check live worker state, last code redeemed & channel, autostart health | `python main.py --status` |
| `--catchup <N>` | Sweep and claim up to `N` recent missed drops from channels (default: `35`) | `python main.py --catchup 35` |
| `--clear-lockout` | Instantly reset/clear any saved Binance lockout state | `python main.py --clear-lockout` |
| `--clear-cache` | Clear the claimed codes history cache | `python main.py --clear-cache` |
| `--headless` | Force headless Chromium browser execution | `python main.py --headless` |
| `--headful` | Force visible Chromium browser execution | `python main.py --headful` |
| `--enable-square` | Enable Binance Square Comment-to-Earn quiz claims for this run | `python main.py --enable-square` |
| `--disable-square` | Disable Binance Square claims (focus 100% on Red Packets) | `python main.py --disable-square` |

### First-Time Run Flow:
1. **Telegram Authorization**: Telethon will connect using your phone number and prompt for the 5-digit code sent to your Telegram app. This generates your local `binance_session.session`.
2. **Binance Session**: Run `login.bat` (or `python login.py`) once. A visible Chromium window opens on the Crypto Box page; log in manually (solve 2FA). Your session is saved to `./user_data/`. If Binance ever logs you out, the worker holds incoming drops and (with `NOTIFY_TELEGRAM=true`) pings you; run `login.bat` again and they are claimed on restart.
3. **Catch-Up & Live Monitoring**:
   - The bot performs an intelligent sweep of channel history for recent unredeemed drops and auto-claims them.
   - It then remains running in the background, claiming new drops with stealth delays and circuit breaker protection!

---

## ⚡ 24/7 Autostart & Health Dashboard

The bot includes an enterprise-grade Windows autostart system that keeps the claimer running permanently in the background:
- **Direct Background Service**: Runs `redpacket-claimer.exe` in headless mode directly under Task Scheduler with battery exemption (`-AllowStartIfOnBatteries`) and failure restart (`RestartOnFailure`).
- **Network Startup Delay (15s)**: Delays startup slightly on boot to ensure Wi-Fi/Ethernet and DNS are online before attempting to connect.
- **Sleep & Wake Auto-Recovery**: Triggers on `Microsoft-Windows-Power-Troubleshooter` Event 1 to instantly re-check channels when your PC wakes up.
- **Timestamped Logs**: All claimed drops and worker events are logged with timestamps in the rotating `claimer.log` and stored with metadata in `claimed_cache.json`.

### 🔍 Check Worker Status & Last Code Redeemed
Want to know if the background worker is running and claiming codes?
- **Quick Check**: Double-click `status.bat` (or run `python main.py --status`).
- **Dashboard Displays**:
  - **Worker Status**: Process ID, RAM usage, uptime, and last heartbeat.
  - **Autostart Status**: Task Scheduler state, last run time, and last exit code.
  - **Last Code Redeemed Hero Card**: Displays the exact last code claimed, source Telegram channel, timestamp + relative time (e.g., *3m ago*), outcome, and reward amount.
  - **Recent Claims Table**: Summarizes the last 10 codes processed across all channels.
  - **Interactive Testing**: Press `[1]` to test-claim a custom code live, `[2]` to stream live logs, or `[3]` to restart the worker.

### Background Execution & Management:
- **Check Status / Last Code**: Double-click `status.bat` (or `check_status.bat`).
- **Run Hidden in Background**: Double-click `start_hidden.vbs` (runs silently in headless mode).
- **Run in Foreground Console**: Double-click `run.bat`.
- **Stop Background Claimer**: Double-click `stop.bat` (stops Task Scheduler task and terminates any running instances cleanly).
- **Enable 24/7 Autostart**: Double-click `setup_autostart.bat` (accept UAC prompt).
- **Disable 24/7 Autostart**: Double-click `remove_autostart.bat`.

---

## 🛡️ Security & Anti-Detection Best Practices

- **Never commit `.env` or `*.session` files**: They contain your sensitive credentials. The repository includes a preconfigured `.gitignore` to prevent leaks.
- **Stealth & Rate Limits**: Incorporates randomized delays (`_human_delay`), adaptive typing speed, and intelligent circuit breakers to emulate human user interaction.

---

## 🧪 Running Tests

Run the unit test suite (parser, URL allow-list, redemption helpers, lockout handling, cache and logging):
```bash
python -m pytest -q
```
The same suite runs on every push via GitHub Actions.

---

## ❓ Frequently Asked Questions (FAQ)

### What does the Binance Auto-Claimer bot do?
The application monitors Telegram channels in real-time for Binance Crypto Box (Red Packet) codes and Binance Square Comment-to-Earn posts, automatically redeeming codes and submitting answers using Playwright browser automation.

### How does the bot protect against Binance account lockouts and rate limits?
The bot parses exact cooldown and lockout messages directly from Binance popups, pauses submissions until the cooldown expires, halts execution if multiple dead codes fail in sequence (circuit breaker), and ignores historical dropped codes older than 3 minutes.

### Does the bot require my Binance API key or secret?
No. The bot does not require Binance API keys. It uses a persistent local Chromium browser profile (`./user_data/`) where you log into Binance directly through standard login and 2FA.

---

### Is this allowed by Binance?
Automating your own account may conflict with Binance's Terms of Use, and Binance can rate-limit or restrict accounts that submit many codes. The bot is built to be conservative (lockout parsing, circuit breaker, freshness gating), but **you use it at your own risk**. Only use it on your own account.

---

## 📜 License

MIT License. For educational and personal automation purposes.

