"""Minimal ESC/POS encoder for 58 mm and 80 mm thermal receipt printers (Epson TM series,
Xprinter, Rongta, Bixolon and other ESC/POS-compatible models).

Builds the printer bytes and, in parallel, a plain-text preview of the same receipt so staff
and tests can see exactly what will come out of the printer.
"""
from __future__ import annotations

import unicodedata

ESC, GS = b"\x1b", b"\x1d"
INIT = ESC + b"@"
ALIGN = {"left": ESC + b"a\x00", "center": ESC + b"a\x01", "right": ESC + b"a\x02"}
BOLD_ON, BOLD_OFF = ESC + b"E\x01", ESC + b"E\x00"
SIZE_NORMAL, SIZE_DOUBLE, SIZE_TALL = GS + b"!\x00", GS + b"!\x11", GS + b"!\x01"
CUT = GS + b"V\x42\x00"                     # feed and partial cut
DRAWER_KICK = ESC + b"p\x00\x19\xfa"        # pulse pin 2: opens a cash drawer wired to the printer


def _ascii(text: str) -> str:
    """Thermal printer code pages lack the naira sign and many accents: print NGN, strip accents."""
    text = text.replace("₦", "NGN ").replace("–", "-").replace("—", "-").replace("×", "x")
    text = text.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"').replace("·", "-")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def naira_plain(kobo: int) -> str:
    sign = "-" if kobo < 0 else ""
    kobo = abs(kobo)
    return f"{sign}{kobo // 100:,}.{kobo % 100:02d}"


class Receipt:
    def __init__(self, width: int = 48):
        if width not in (32, 42, 48):
            raise ValueError("width must be 32 (58 mm), 42 or 48 (80 mm) characters")
        self.width = width
        self.buf = bytearray(INIT)
        self.lines: list[str] = []
        self._align = "left"

    # --- low level ------------------------------------------------------
    def _emit(self, text: str, preview: str | None = None):
        self.buf += _ascii(text).encode("ascii") + b"\n"
        self.lines.append(preview if preview is not None else _ascii(text))

    def align(self, how: str) -> "Receipt":
        self.buf += ALIGN[how]
        self._align = how
        return self

    def _shape(self, text: str, width: int) -> str:
        t = _ascii(text)[:width]
        if self._align == "center":
            return t.center(width).rstrip()
        if self._align == "right":
            return t.rjust(width)
        return t

    # --- content --------------------------------------------------------
    def title(self, text: str) -> "Receipt":
        """Double width and height: half as many characters fit on a line."""
        self.align("center")
        self.buf += SIZE_DOUBLE + BOLD_ON
        for chunk in self._wrap(text, self.width // 2):
            self.buf += _ascii(chunk).encode("ascii") + b"\n"
            self.lines.append(_ascii(chunk).upper().center(self.width).rstrip())
        self.buf += SIZE_NORMAL + BOLD_OFF
        return self.align("left")

    def text(self, text: str = "", bold: bool = False) -> "Receipt":
        if bold:
            self.buf += BOLD_ON
        for chunk in self._wrap(text, self.width) or [""]:
            self.buf += _ascii(chunk).encode("ascii") + b"\n"
            self.lines.append(self._shape(chunk, self.width))
        if bold:
            self.buf += BOLD_OFF
        return self

    def center(self, text: str, bold: bool = False) -> "Receipt":
        self.align("center")
        self.text(text, bold)
        return self.align("left")

    def pair(self, left: str, right: str, bold: bool = False) -> "Receipt":
        """Left text and right-aligned amount on one line; long left text wraps above."""
        left, right = _ascii(left), _ascii(right)
        room = self.width - len(right) - 1
        chunks = self._wrap(left, room) or [""]
        for c in chunks[:-1]:
            self.text(c, bold)
        line = chunks[-1].ljust(room) + " " + right
        if bold:
            self.buf += BOLD_ON
        self._emit(line)
        if bold:
            self.buf += BOLD_OFF
        return self

    def rule(self, ch: str = "-") -> "Receipt":
        self._emit(ch * self.width)
        return self

    def feed(self, n: int = 1) -> "Receipt":
        for _ in range(n):
            self._emit("")
        return self

    def qr(self, data: str, size: int = 6) -> "Receipt":
        """Native QR code (GS ( k): the printer draws it, so it stays sharp on any model that supports it."""
        payload = data.encode("ascii")
        n = len(payload) + 3
        self.align("center")
        self.buf += GS + b"(k\x04\x001A2\x00"                       # model 2
        self.buf += GS + b"(k\x03\x001C" + bytes([max(1, min(size, 16))])   # module size
        self.buf += GS + b"(k\x03\x001E1"                           # error correction M
        self.buf += GS + b"(k" + bytes([n % 256, n // 256]) + b"1P0" + payload   # store
        self.buf += GS + b"(k\x03\x001Q0"                           # print
        self.buf += b"\n"
        self.lines.append("[QR] " + data)
        return self.align("left")

    def open_drawer(self) -> "Receipt":
        self.buf += DRAWER_KICK
        self.lines.append("[cash drawer opens]")
        return self

    def cut(self) -> "Receipt":
        self.buf += b"\n\n\n" + CUT
        self.lines.append("[cut]")
        return self

    # --- output ---------------------------------------------------------
    def bytes(self) -> bytes:
        return bytes(self.buf)

    def preview(self) -> str:
        return "\n".join(self.lines)

    @staticmethod
    def _wrap(text: str, width: int) -> list[str]:
        words, out, line = _ascii(text).split(), [], ""
        for w in words:
            while len(w) > width:                      # very long token: hard split
                if line:
                    out.append(line)
                    line = ""
                out.append(w[:width])
                w = w[width:]
            if not line:
                line = w
            elif len(line) + 1 + len(w) <= width:
                line += " " + w
            else:
                out.append(line)
                line = w
        if line:
            out.append(line)
        return out
