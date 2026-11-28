import re
from typing import List, Dict, Any, Optional
from urllib.parse import urlparse

# Standalone 8-character code pattern
RED_PACKET_PATTERNS = [
    r'[🎁\U0001f381]\s*([A-Za-z0-9]{8})\b',  # Emoji followed by 8-char code: 🎁 I8C23DTN
    r'\b(BP[A-Za-z0-9]{6,8})\b',             # Binance Pay prefix code: BP...
    r'\b([A-Za-z0-9]{8})\b',                 # Generic 8-character code
]

# Binance Square Post URLs (e.g. https://app.binance.com/uni-qr/cpos/371921171275162 or https://www.binance.com/en/square/post/371921171275162)
BINANCE_SQUARE_URL_PATTERN = r'https?://[^\s\)\>]*binance\.com/(?:[^\s\)\>]*/)?(?:square/post|uni-qr/cpos)/[^\s\)\>]+'

# Direct Red Packet shortlinks (e.g. https://s.binance.com/abcdef)
BINANCE_RED_PACKET_URL_PATTERN = r'https?://s\.binance\.com/[a-zA-Z0-9]+'

# Generic URL pattern for stripping
ANY_URL_PATTERN = r'https?://\S+'

IGNORED_WORDS = {
    "BINANCE", "FEBRUARY", "DECEMBER", "NOVEMBER", "REWARDS", "TELEGRAM",
    "FEEDBACK", "REGISTER", "DOWNLOAD", "QUESTION", "SOLUTIONS", "ACTIVITY"
}

def extract_red_packet_codes(text: str) -> List[str]:
    """
    Extract 8-character Binance Crypto Box / Red Packet codes.
    Strips URLs first to prevent URL parameters (like ?r=YNGX16JK) from being treated as codes.
    """
    # 1. First check explicit gift emoji codes
    emoji_matches = re.findall(r'[🎁\U0001f381]\s*([A-Za-z0-9]{8})\b', text)
    if emoji_matches:
        return [m.strip().upper() for m in emoji_matches]

    # 2. Strip URLs to avoid false positives from URL query parameters
    cleaned_text = re.sub(ANY_URL_PATTERN, '', text)

    codes = set()
    for pattern in RED_PACKET_PATTERNS:
        matches = re.findall(pattern, cleaned_text)
        for match in matches:
            if isinstance(match, tuple):
                match = match[0]
            code = match.upper().strip()
            if code in IGNORED_WORDS:
                continue
            # Ensure code has letters/digits mix or starts with BP
            if (any(c.isdigit() for c in code) and any(c.isalpha() for c in code)) or code.startswith("BP"):
                codes.add(code)

    return list(codes)

# ── Strict URL validation ────────────────────────────────────────────────
# The browser that opens these links is LOGGED IN to Binance, so a link is only
# ever followed if its real hostname is binance.com or a genuine subdomain.
# (The old regexes matched e.g. "https://evil.com/?x=binance.com/square/post/1"
# and the bot would then open https://evil.com/ in the authenticated browser.)

TRUSTED_ROOT_DOMAIN = "binance.com"


def is_trusted_binance_host(hostname: Optional[str]) -> bool:
    host = (hostname or "").lower().rstrip(".")
    return host == TRUSTED_ROOT_DOMAIN or host.endswith("." + TRUSTED_ROOT_DOMAIN)


def _parse_trusted(url: str):
    try:
        parsed = urlparse(str(url).strip())
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port not in (None, 80, 443):
        return None
    if not is_trusted_binance_host(parsed.hostname):
        return None
    return parsed


def is_trusted_binance_url(url: str) -> bool:
    return _parse_trusted(url) is not None


def canonical_square_url(url: str) -> Optional[str]:
    """Return https://www.binance.com/en/square/post/<id> for a genuine Square link, else None."""
    parsed = _parse_trusted(url)
    if not parsed:
        return None
    m = re.search(r"/(?:square/post|uni-qr/cpos)/(\d+)(?:[/?#]|$)", parsed.path + "/")
    if not m:
        return None
    return f"https://www.binance.com/en/square/post/{m.group(1)}"


def canonical_red_packet_url(url: str) -> Optional[str]:
    """Return https://s.binance.com/<code> for a genuine shortlink, else None."""
    parsed = _parse_trusted(url)
    if not parsed or (parsed.hostname or "").lower() != "s.binance.com":
        return None
    m = re.fullmatch(r"/([A-Za-z0-9]+)/?", parsed.path or "")
    if not m:
        return None
    return f"https://s.binance.com/{m.group(1)}"


def extract_urls_from_entities(text: str = "", entities: Any = None) -> List[str]:
    """
    Extract URLs embedded in Telegram message entities (such as hidden hyperlinks behind anchor text).
    """
    urls = []
    if not entities:
        return urls

    for ent in entities:
        # 1. Telethon MessageEntityTextUrl (hidden hyperlink behind anchor text)
        url = getattr(ent, 'url', None)
        if url and isinstance(url, str):
            urls.append(url.strip())
            continue

        # 2. Dict format if serialized JSON
        if isinstance(ent, dict):
            dict_url = ent.get('url')
            if dict_url and isinstance(dict_url, str):
                urls.append(dict_url.strip())
                continue

        # 3. MessageEntityUrl (plaintext URL offset/length in text)
        if hasattr(ent, 'offset') and hasattr(ent, 'length') and text:
            type_name = type(ent).__name__
            if 'Url' in type_name and not getattr(ent, 'url', None):
                try:
                    raw_sub = text[ent.offset:ent.offset + ent.length].strip()
                    if raw_sub.startswith("http://") or raw_sub.startswith("https://"):
                        urls.append(raw_sub)
                except Exception:
                    pass

    return urls

def _candidate_urls(text: str, entities: Any = None) -> List[str]:
    urls = [u.rstrip(").,>]!'\"") for u in re.findall(ANY_URL_PATTERN, text or "")]
    if entities:
        urls.extend(extract_urls_from_entities(text, entities))
    return urls


def extract_square_urls(text: str, entities: Any = None) -> List[str]:
    """Extract genuine Binance Square post links (canonical form) from text and message entities."""
    found = [canonical_square_url(u) for u in _candidate_urls(text, entities)]
    return list(dict.fromkeys(u for u in found if u))


def extract_red_packet_urls(text: str, entities: Any = None) -> List[str]:
    """Extract genuine s.binance.com red packet shortlinks from text and message entities."""
    found = [canonical_red_packet_url(u) for u in _candidate_urls(text, entities)]
    return list(dict.fromkeys(u for u in found if u))


def extract_quiz_answers(text: str) -> List[str]:
    """
    Extract answers wrapped in exclamation marks (e.g. ❕20.8k❕ or !20.8k!)
    or following 'Answer:' prefixes.
    """
    answers = []
    
    # 1. Match answer inside ❕...❕ or !...!
    exclamation_matches = re.findall(r'[❕!]\s*([^❕!\n\r]+?)\s*[❕!]', text)
    for match in exclamation_matches:
        ans = match.strip()
        if ans and ans not in answers:
            answers.append(ans)

    # 2. Match Answer : <value>
    prefix_matches = re.findall(r'(?:ans|answer|solution|option)\s*[:=\-]\s*([^\n\r]+)', text, re.IGNORECASE)
    for match in prefix_matches:
        ans = re.sub(r'[❕!]', '', match).strip()
        if ans and ans not in answers:
            answers.append(ans)

    return answers

def parse_telegram_message(message_or_text: Any, entities: Any = None) -> Dict[str, Any]:
    """
    Parse a full Telegram message and extract all actionable reward items.
    Accepts raw text, a Telethon Message object, or (text, entities).
    """
    if hasattr(message_or_text, 'raw_text'):
        text = message_or_text.raw_text or ""
        if entities is None and hasattr(message_or_text, 'entities'):
            entities = message_or_text.entities
    else:
        text = str(message_or_text or "")

    codes = extract_red_packet_codes(text)
    square_urls = extract_square_urls(text, entities=entities)
    red_packet_urls = extract_red_packet_urls(text, entities=entities)
    answers = extract_quiz_answers(text)

    # Square URLs are already canonical (https://www.binance.com/en/square/post/<id>)
    formatted_square_urls = square_urls

    return {
        "codes": list(dict.fromkeys(codes)),
        "square_urls": list(dict.fromkeys(formatted_square_urls)),
        "red_packet_urls": list(dict.fromkeys(red_packet_urls)),
        "answers": answers,
        "raw_text": text
    }
