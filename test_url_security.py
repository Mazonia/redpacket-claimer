"""Security tests: the logged-in Binance browser must only ever open genuine binance.com links."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from parser import (
    canonical_red_packet_url,
    canonical_square_url,
    extract_red_packet_urls,
    extract_square_urls,
    is_trusted_binance_url,
    parse_telegram_message,
)


class TestTrustedUrls(unittest.TestCase):
    def test_genuine_hosts(self):
        for url in ("https://www.binance.com/en/square/post/1", "https://binance.com/x",
                    "https://app.binance.com/uni-qr/cpos/2", "http://s.binance.com/abc"):
            self.assertTrue(is_trusted_binance_url(url), url)

    def test_lookalike_and_smuggled_hosts_rejected(self):
        for url in ("https://evilbinance.com/en/square/post/1",
                    "https://binance.com.evil.io/en/square/post/1",
                    "https://evil.com/?x=binance.com/square/post/1",
                    "https://evil.com/binance.com/square/post/1",
                    "https://www.binance.com@evil.com/square/post/1",
                    "https://user:pw@www.binance.com/square/post/1",
                    "https://www.binance.com:8443/square/post/1",
                    "javascript:alert(1)//binance.com",
                    "file:///binance.com/square/post/1"):
            self.assertFalse(is_trusted_binance_url(url), url)

    def test_canonicalisation(self):
        self.assertEqual(canonical_square_url("https://app.binance.com/uni-qr/cpos/371921171275162?ref=1"),
                         "https://www.binance.com/en/square/post/371921171275162")
        self.assertEqual(canonical_square_url("https://www.binance.com/en/square/post/42?utm=x"),
                         "https://www.binance.com/en/square/post/42")
        self.assertIsNone(canonical_square_url("https://evil.com/?x=binance.com/square/post/1"))
        self.assertEqual(canonical_red_packet_url("https://s.binance.com/AbC123/"), "https://s.binance.com/AbC123")
        self.assertIsNone(canonical_red_packet_url("https://s.binance.com/abc/../../evil"))
        self.assertIsNone(canonical_red_packet_url("https://www.binance.com/abc123"))

    def test_text_extraction_ignores_smuggled_links(self):
        text = ("Claim now https://evil.com/?x=binance.com/square/post/1 and "
                "https://evil.com/r?u=https://s.binance.com/abc and real https://s.binance.com/GOOD1")
        self.assertEqual(extract_square_urls(text), [])
        self.assertEqual(extract_red_packet_urls(text), ["https://s.binance.com/GOOD1"])

    def test_hidden_hyperlink_entities_are_validated(self):
        ents = [SimpleNamespace(url="https://phish.example/?next=https://s.binance.com/abc"),
                SimpleNamespace(url="https://s.binance.com/REAL22")]
        parsed = parse_telegram_message("Tap here", entities=ents)
        self.assertEqual(parsed["red_packet_urls"], ["https://s.binance.com/REAL22"])


class TestRedeemerGuards(unittest.TestCase):
    def _redeemer(self, final_url):
        from redemption import BinanceRedeemer
        r = BinanceRedeemer.__new__(BinanceRedeemer)
        r._lock = asyncio.Lock()
        r.page = MagicMock()
        r.page.url = final_url
        r.page.goto = AsyncMock()
        r.is_locked_out = lambda: (False, 0, "")
        r.ensure_browser_alive = AsyncMock(return_value=True)
        r._is_error_page = AsyncMock(return_value=False)
        r._dismiss_modals = AsyncMock()
        r._human_delay = AsyncMock()
        r._is_login_page = AsyncMock(return_value=False)
        return r

    def test_untrusted_url_never_navigated(self):
        r = self._redeemer("https://www.binance.com/")
        res = asyncio.run(r.claim_red_packet_url("https://evil.com/abc"))
        self.assertEqual(res["status"], "blocked")
        r.page.goto.assert_not_called()

    def test_redirect_off_binance_is_refused(self):
        r = self._redeemer("https://phishing.example/login")
        res = asyncio.run(r.claim_red_packet_url("https://s.binance.com/abc"))
        self.assertEqual(res["status"], "blocked")
        r.page.wait_for_selector.assert_not_called()


if __name__ == "__main__":
    unittest.main()
