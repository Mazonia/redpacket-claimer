import os
import sys
import asyncio
import json
from playwright.async_api import async_playwright
from rich.console import Console
from rich.panel import Panel

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

console = Console()
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
USER_DATA_DIR = os.path.join(BASE_DIR, "user_data")
STATUS_FILE = os.path.join(BASE_DIR, "worker_status.json")
CRYPTO_BOX_URL = "https://www.binance.com/en/my/wallet/account/payment/cryptobox"


async def is_login_page(page) -> bool:
    if not page:
        return False
    try:
        url = (page.url or "").lower()
        if "accounts.binance.com" in url or "/login" in url or "return_to=" in url:
            return True
        title = (await page.title() or "").lower()
        if "log in" in title or "login | binance" in title:
            return True
        login_el = await page.query_selector(
            'input[name="username"], input[name="email"], button:has-text("Log In"), button:has-text("Continue with Passkey")'
        )
        if login_el and await login_el.is_visible():
            return True
    except Exception:
        pass
    return False


async def main():
    console.print(Panel(
        "[bold cyan]BINANCE AUTO-CLAIMER — INTERACTIVE SESSION LOGIN[/bold cyan]\n\n"
        "[white]A visible browser window will open using your saved profile.\n"
        "Log into your Binance account using Email, QR Code, Passkey, or 2FA.\n"
        "Once logged in, your session cookies are automatically saved for background auto-claiming.[/white]",
        title="[bold yellow]Binance Session Authentication[/bold yellow]",
        border_style="yellow"
    ))

    os.makedirs(USER_DATA_DIR, exist_ok=True)

    console.print("[cyan][+] Launching visible browser...[/cyan]")
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=USER_DATA_DIR,
            headless=False,
            viewport={"width": 1280, "height": 850},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-infobars",
                "--window-size=1280,850"
            ]
        )
        page = context.pages[0] if context.pages else await context.new_page()

        console.print(f"[cyan][+] Opening Crypto Box page ({CRYPTO_BOX_URL})...[/cyan]")
        try:
            await page.goto(CRYPTO_BOX_URL, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            console.print(f"[dim yellow][!] Navigation notice: {e}[/dim yellow]")

        await asyncio.sleep(2.5)

        if not await is_login_page(page):
            console.print(Panel(
                "[bold green]✓ YOU ARE ALREADY LOGGED IN![/bold green]\n\n"
                "[white]Your Binance session is active, valid, and authenticated.\n"
                "No further action is needed — you can run 'run.bat' or check 'status.bat'.[/white]",
                title="[bold green]Session Active[/bold green]",
                border_style="green"
            ))
        else:
            console.print("\n[bold yellow]========================================================================[/bold yellow]")
            console.print("[bold yellow][!] ACTION REQUIRED: Please log into Binance in the opened browser window.[/bold yellow]")
            console.print("[bold yellow][!] Log in with Password, Passkey, Google/Apple, QR code, or 2FA.[/bold yellow]")
            console.print("[bold cyan][*] The script is watching the window and will detect your login automatically...[/bold cyan]")
            console.print("[bold yellow]========================================================================\n[/bold yellow]")

            logged_in = False
            while not logged_in:
                await asyncio.sleep(2.0)
                try:
                    if page.is_closed():
                        console.print("[red][!] Browser window was closed before login could be completed.[/red]")
                        break
                    if not await is_login_page(page):
                        # Give it a moment to stabilize and write all session cookies
                        await asyncio.sleep(3.0)
                        if not await is_login_page(page):
                            logged_in = True
                            break
                except Exception:
                    break

            if logged_in:
                console.print(Panel(
                    "[bold green]🎉 LOGIN DETECTED & VERIFIED SUCCESSFULLY![/bold green]\n\n"
                    "[white]Your Binance session cookies have been saved to ./user_data.\n"
                    "The background worker will now be able to claim Crypto Boxes automatically.[/white]",
                    title="[bold green]Authentication Complete[/bold green]",
                    border_style="green"
                ))

        # Update worker_status.json
        try:
            if os.path.exists(STATUS_FILE):
                with open(STATUS_FILE, "r", encoding="utf-8") as f:
                    sdata = json.load(f)
                sdata["session_valid"] = True
                sdata["login_required"] = False
                if sdata.get("status") == "needs_login":
                    sdata["status"] = "stopped"
                with open(STATUS_FILE, "w", encoding="utf-8") as f:
                    json.dump(sdata, f, indent=2)
        except Exception:
            pass

        console.print("[dim]Closing browser session...[/dim]")
        await asyncio.sleep(2.0)
        await context.close()
        console.print("[bold green][✓] Session finalized. You can now start the claimer![/bold green]\n")


if __name__ == "__main__":
    asyncio.run(main())
