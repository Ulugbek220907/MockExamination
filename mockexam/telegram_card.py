"""
Picture cards for the Telegram channel: the daily post sends a small description of the card ({"label", "blocks"})
and the site draws it as a PNG in TestDay's look (ink header with the mark, a paper sheet with the example, marked
words in the exam's highlight yellow). Telegram fetches the picture from GET /api/telegram/card/<id>.png.

  label    the strip at the top right, e.g. "Reading · True / False / Not Given" (up to 60 characters)
  blocks   1 to 6 of {"type", "text"}; marked words go in [[double brackets]]:
             heading   a bold title, e.g. the title of a reading passage
             passage   an exam text in a white panel, like the left side of the test screen (up to 700 characters)
             question  a numbered question line, e.g. "14  The company was founded in 1998."
             options   {"type": "options", "items": ["TRUE", "FALSE", "NOT GIVEN"]} answer boxes in one row
             wrong     a red panel headed "Wrong"     right   a green panel headed "Right"
             text      a plain line                   note    a small grey line

The cards are kept in memory (CARDS_KEPT); Telegram copies the picture to its own servers when the post is sent.
"""

import collections
import hashlib
import io
import os
import re
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = os.path.join(ROOT, "public", "fonts", "schibsted-grotesk-latin.woff2")
LOGO = os.path.join(ROOT, "public", "img", "logo-192.png")

CARDS_KEPT = 60
MAX_BLOCKS = 6
MAX_BLOCK_TEXT = 420
MAX_PASSAGE_TEXT = 700
MAX_TOTAL_TEXT = 1000
MAX_HEIGHT = 1500

W = 1280
PAD = 56
INK, INK_SOFT, GOLD = (15, 26, 48), (174, 184, 203), (224, 169, 59)
GROUND, PAPER, WHITE = (233, 232, 226), (244, 243, 239), (255, 255, 255)
MUTED, RULE = (74, 86, 107), (199, 198, 190)
MARK = (253, 230, 138)
BAD, BAD_SOFT, OK, OK_SOFT = (176, 46, 37), (242, 221, 216), (26, 107, 58), (220, 233, 221)
TYPES = ("heading", "passage", "question", "options", "wrong", "right", "text", "note")

_cards = collections.OrderedDict()
_lock = threading.Lock()
_fonts = {}


class CardError(ValueError):
    pass


def available():
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return os.path.exists(FONT)


def check(card):
    """The card as sent, checked and trimmed: {"label", "blocks": [{"type", "text" | "items"}]} or CardError."""
    if not isinstance(card, dict):
        raise CardError("card must be an object: {\"label\", \"blocks\"}.")
    label = str(card.get("label") or "").strip()
    if len(label) > 60:
        raise CardError("card.label is too long (60 characters at most).")
    blocks = card.get("blocks")
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= MAX_BLOCKS:
        raise CardError(f"card.blocks needs 1 to {MAX_BLOCKS} blocks.")
    out, total = [], 0
    for i, b in enumerate(blocks):
        if not isinstance(b, dict) or b.get("type") not in TYPES:
            raise CardError(f"card.blocks[{i}].type must be one of: {', '.join(TYPES)}.")
        if b["type"] == "options":
            items = [str(x).strip() for x in (b.get("items") or []) if str(x).strip()]
            if not 2 <= len(items) <= 5 or any(len(x) > 28 for x in items):
                raise CardError(f"card.blocks[{i}]: options need 2 to 5 items of up to 28 characters.")
            out.append({"type": "options", "items": items})
            total += sum(map(len, items))
            continue
        text = re.sub(r"[ \t]+", " ", str(b.get("text") or "")).strip()
        most = MAX_PASSAGE_TEXT if b["type"] == "passage" else MAX_BLOCK_TEXT
        if not text or len(text) > most:
            raise CardError(f"card.blocks[{i}].text needs 1 to {most} characters.")
        if text.count("[[") != text.count("]]"):
            raise CardError(f"card.blocks[{i}].text: every [[ needs a ]].")
        out.append({"type": b["type"], "text": text})
        total += len(text)
    if total > MAX_TOTAL_TEXT:
        raise CardError(f"The card has {total} characters of text; {MAX_TOTAL_TEXT} at most, or it is too small to read.")
    return {"label": label, "blocks": out}


def _font(size, weight="Regular"):
    key = (size, weight)
    if key not in _fonts:
        from PIL import ImageFont
        f = ImageFont.truetype(FONT, size)
        try:
            f.set_variation_by_name(weight)
        except (OSError, ValueError):
            pass
        _fonts[key] = f
    return _fonts[key]


def _words(text):
    """Words of a text with [[marked]] parts, each a list of (piece, marked) so that punctuation next to a marked
    part stays attached ("[[Overall]]," is one word); a newline is None."""
    out, word, marked = [], [], False
    for piece in re.split(r"(\[\[|\]\]|\n| )", text):
        if piece in ("[[", "]]"):
            marked = piece == "[["
        elif piece in (" ", "\n"):
            if word:
                out.append(word)
                word = []
            if piece == "\n":
                out.append(None)
        elif piece:
            word.append((piece, marked))
    if word:
        out.append(word)
    return out


def _layout(draw, text, font, width):
    """Lines of [(piece, marked, x)] that fit `width`."""
    space = draw.textlength(" ", font=font)
    lines, line, x = [], [], 0
    for word in _words(text):
        if word is None:
            lines.append(line)
            line, x = [], 0
            continue
        w = sum(draw.textlength(p, font=font) for p, _ in word)
        if line and x + w > width:
            lines.append(line)
            line, x = [], 0
        for piece, marked in word:
            line.append((piece, marked, x))
            x += draw.textlength(piece, font=font)
        x += space
    if line:
        lines.append(line)
    return lines


def _paragraph(draw, text, font, x0, y0, width, lead, color, paint=True):
    """Draws (or only measures) a paragraph with marked words; returns its height."""
    lines = _layout(draw, text, font, width)
    if paint:
        asc, desc = font.getmetrics()
        for n, line in enumerate(lines):
            y = y0 + n * lead
            spans = []
            for i, (piece, marked, x) in enumerate(line):
                end = x + draw.textlength(piece, font=font)
                if marked and spans and spans[-1][2] == i - 1:
                    spans[-1] = (spans[-1][0], end, i)
                elif marked:
                    spans.append((x, end, i))
            # a marked phrase split by spaces is one span: join spans whose gap is just a space
            joined = []
            space = draw.textlength(" ", font=font)
            for a, b, _ in spans:
                if joined and a - joined[-1][1] <= space + 1:
                    joined[-1] = (joined[-1][0], b)
                else:
                    joined.append((a, b))
            for a, b in joined:
                draw.rounded_rectangle((x0 + a - 6, y + 2, x0 + b + 6, y + asc + desc - 2), 6, fill=MARK)
            for piece, marked, x in line:
                draw.text((x0 + x, y), piece, font=font, fill=INK if marked else color)
    return max(1, len(lines)) * lead


def _block(draw, b, y, paint):
    """Draws one block at y (or only measures it); returns its height."""
    inner = W - 2 * PAD
    if b["type"] == "options":
        f = _font(30, "SemiBold")
        gap, x = 16, PAD
        for item in b["items"]:
            w = draw.textlength(item, font=f) + 56
            if paint:
                draw.rounded_rectangle((x, y, x + w, y + 64), 8, fill=WHITE, outline=RULE, width=2)
                draw.text((x + 28, y + 14), item, font=f, fill=INK)
            x += w + gap
        return 64
    if b["type"] == "passage":
        f, lead = _font(38), 56         # larger than the rest: it is read on a phone, inside a chat bubble
        h = _paragraph(draw, b["text"], f, PAD + 40, y + 30, inner - 72, lead, INK, False) + 60
        if paint:
            draw.rounded_rectangle((PAD, y, W - PAD, y + h), 8, fill=WHITE, outline=RULE, width=2)
            draw.rectangle((PAD, y + 8, PAD + 6, y + h - 8), fill=INK)
            _paragraph(draw, b["text"], f, PAD + 40, y + 30, inner - 72, lead, INK)
        return h
    if b["type"] == "heading":
        return _paragraph(draw, b["text"], _font(46, "Bold"), PAD, y, inner, 60, INK, paint)
    if b["type"] in ("wrong", "right"):
        f, head = _font(32), _font(24, "Bold")
        fg, bg = (BAD, BAD_SOFT) if b["type"] == "wrong" else (OK, OK_SOFT)
        h = 30 + 34 + _paragraph(draw, b["text"], f, PAD + 32, 0, inner - 64, 46, INK, False) + 26
        if paint:
            draw.rounded_rectangle((PAD, y, W - PAD, y + h), 8, fill=bg)
            draw.text((PAD + 32, y + 24), "WRONG" if b["type"] == "wrong" else "RIGHT", font=head, fill=fg)
            _paragraph(draw, b["text"], f, PAD + 32, y + 64, inner - 64, 46, INK)
        return h
    if b["type"] == "question":
        f = _font(32, "SemiBold")
        return _paragraph(draw, b["text"], f, PAD, y, inner, 46, INK, paint)
    if b["type"] == "note":
        return _paragraph(draw, b["text"], _font(26), PAD, y, inner, 38, MUTED, paint)
    return _paragraph(draw, b["text"], _font(32), PAD, y, inner, 46, INK, paint)


def render(card):
    """PNG bytes of a checked card."""
    from PIL import Image, ImageDraw
    head, gap, foot = 96, 30, 84
    probe = ImageDraw.Draw(Image.new("RGB", (W, 10)))
    heights = [_block(probe, b, 0, False) for b in card["blocks"]]
    height = head + 48 + sum(heights) + gap * (len(heights) - 1) + 48 + foot
    if height > MAX_HEIGHT:
        raise CardError("The card's text does not fit one picture: make it shorter.")
    height = max(height, 560)
    img = Image.new("RGB", (W, height), GROUND)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, W, head), fill=INK)
    try:
        logo = Image.open(LOGO).convert("RGBA").resize((56, 56), Image.LANCZOS)
        img.paste(logo, (PAD - 8, 20), logo)
    except OSError:
        pass
    draw.text((PAD + 62, 26), "TestDay", font=_font(36, "Bold"), fill=PAPER)
    if card["label"]:
        f = _font(28, "Medium")
        draw.text((W - PAD - draw.textlength(card["label"], font=f), 32), card["label"], font=f, fill=INK_SOFT)
    y = head + 48
    for b, h in zip(card["blocks"], heights):
        _block(draw, b, y, True)
        y += h + gap
    draw.line((PAD, height - foot, W - PAD, height - foot), fill=RULE, width=2)
    f = _font(26, "Medium")
    draw.text((PAD, height - foot + 24), "Free IELTS practice tests, no sign-up", font=f, fill=MUTED)
    site = "testday.uz"
    draw.text((W - PAD - draw.textlength(site, font=_font(28, "Bold")), height - foot + 22), site,
              font=_font(28, "Bold"), fill=INK)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def make(card):
    """Checks and draws a card, keeps it, and returns its id (the same card always gets the same id)."""
    card = check(card)
    key = hashlib.sha256(repr(card).encode("utf-8")).hexdigest()[:20]
    with _lock:
        if key in _cards:
            _cards.move_to_end(key)
            return key
    png = render(card)
    with _lock:
        _cards[key] = png
        while len(_cards) > CARDS_KEPT:
            _cards.popitem(last=False)
    return key


def get(key):
    with _lock:
        return _cards.get(key)


def url(key):
    base = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    return f"{base if base.startswith('https://') else 'https://www.testday.uz'}/api/telegram/card/{key}.png"
