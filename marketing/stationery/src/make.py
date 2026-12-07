"""iVision Smart Resources stationery: writes one SVG per item (in millimetres, with 3 mm bleed where the design runs to
the edge). render.js turns them into print PDFs and 300 dpi JPEGs.  Run:  python3 make.py  then  node render.js
Contact details are placeholders in [square brackets]: edit them in CorelDRAW (or here) before printing."""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "editable"
GREEN, DEEP, GOLD, GOLD_DK, INK, GREY = "#1F5C4A", "#14302A", "#C9A227", "#9C7C14", "#16221E", "#5E6B66"
PT = 0.3528                                    # 1 point in millimetres

# Placeholders: replace before printing.
CO = "iVision Smart Resources"
ADDR1, ADDR2 = "[Street address]", "[City], [State], Nigeria"
PHONE, EMAIL, WEB, RC = "[+234 000 000 0000]", "[name@i-visionsmart.com]", "i-visionsmart.com", "RC [000000]"
NAME, TITLE = "[Full Name]", "[Job Title]"


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;")


def text(x, y, s, size, weight=400, fill=INK, anchor="start", family="Inter", spacing=0):
    fam = {400: "Inter", 500: "Inter Medium", 600: "Inter SemiBold", 700: "Inter Bold", 800: "Inter ExtraBold"}[weight]
    if family == "Display":
        fam = {700: "Inter Display Bold", 800: "Inter Display ExtraBold"}.get(weight, "Inter Display")
    ls = f' letter-spacing="{spacing * size * PT:.3f}"' if spacing else ""
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-family="{fam}, Inter, Arial, sans-serif" font-weight="{weight}" '
            f'font-size="{size * PT:.3f}" fill="{fill}" text-anchor="{anchor}"{ls}>{esc(s)}</text>')


def mark(x, y, h, light=False):
    """The iVision mark: a lens (gold ring with a bright centre) in a rounded square."""
    c, r = h / 2, h * 0.27
    bg = GREEN if not light else "#FFFFFF"
    inner = "#FFFFFF" if not light else GREEN
    return (f'<g><rect x="{x:.2f}" y="{y:.2f}" width="{h:.2f}" height="{h:.2f}" rx="{h * .22:.2f}" fill="{bg}"/>'
            f'<circle cx="{x + c:.2f}" cy="{y + c:.2f}" r="{r:.2f}" fill="none" stroke="{GOLD}" stroke-width="{h * .075:.2f}"/>'
            f'<circle cx="{x + c:.2f}" cy="{y + c:.2f}" r="{h * .1:.2f}" fill="{inner}"/>'
            f'<circle cx="{x + c + h * .045:.2f}" cy="{y + c - h * .045:.2f}" r="{h * .03:.2f}" fill="{bg}"/></g>')


def logo(x, y, h, dark_bg=False):
    """Mark plus the words iVision / SMART RESOURCES; h is the height of the mark in mm."""
    big = h * 0.6 / PT
    small = h * 0.2 / PT
    word = "#FFFFFF" if dark_bg else DEEP
    sub = GOLD if dark_bg else GOLD_DK
    return (mark(x, y, h, light=False) +
            text(x + h * 1.25, y + h * 0.58, "iVision", big, 800, word, family="Display") +
            text(x + h * 1.27, y + h * 0.93, "SMART RESOURCES", small, 600, sub, spacing=0.2))


def svg(w, h, body, bleed):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}" '
            f'data-bleed="{bleed}">\n<rect width="{w}" height="{h}" fill="#FFFFFF"/>\n{body}\n</svg>\n')


def letterhead():
    b, W, H = 3, 216, 303
    L, R = b + 20, b + 190
    s = logo(L, b + 16, 15)
    for i, line in enumerate([ADDR1, ADDR2, PHONE, EMAIL, WEB]):
        s += text(R, b + 19 + i * 4.4, line, 8, 600 if line == WEB else 400, GREEN if line == WEB else GREY, "end")
    s += f'<rect x="{L}" y="{b + 42}" width="{R - L}" height="0.35" fill="{GOLD}"/>'
    s += f'<rect x="0" y="{b + 278}" width="{W}" height="{H - b - 278}" fill="{GREEN}"/>'
    s += f'<rect x="0" y="{b + 277.2}" width="{W}" height="0.8" fill="{GOLD}"/>'
    s += text(W / 2, b + 285.5, f"{CO}  ·  {RC}  ·  {ADDR1}, {ADDR2}  ·  {PHONE}  ·  {WEB}", 7.2, 500, "#FFFFFF", "middle")
    s += text(W / 2, b + 290.5, "Makers of iVision StaySuite: hotel management software made in Nigeria", 6.8, 500, GOLD, "middle")
    return svg(W, H, s, b)


def card_front():
    b, W, H = 3, 91, 61
    x = b + 6
    s = f'<rect x="{b + 78}" y="0" width="{W - b - 78}" height="{H}" fill="{GREEN}"/>'
    s += f'<rect x="{b + 77.2}" y="0" width="0.8" height="{H}" fill="{GOLD}"/>'
    s += logo(x, b + 5.5, 8)
    s += text(x, b + 27, NAME, 11.5, 700, DEEP)
    s += text(x, b + 31.6, TITLE, 8, 600, GOLD_DK)
    for i, (k, v) in enumerate([("T", PHONE), ("E", EMAIL), ("W", WEB)]):
        y = b + 40.5 + i * 4.2
        s += text(x, y, k, 6.8, 700, GOLD_DK) + text(x + 3.6, y, v, 7, 400, INK)
    return svg(W, H, s, b)


def card_back():
    b, W, H = 3, 91, 61
    s = f'<rect width="{W}" height="{H}" fill="{GREEN}"/>'
    s += f'<rect width="{W}" height="{H}" fill="url(#g)"/>'
    s = '<defs><radialGradient id="g" cx="0.8" cy="0" r="1.1"><stop offset="0" stop-color="#2A7360"/>' \
        f'<stop offset="1" stop-color="{DEEP}"/></radialGradient></defs>' + s
    lw = 12 * 3.8                                   # width of the logo at h = 12 (mark + SMART RESOURCES)
    s += logo(W / 2 - lw / 2, H / 2 - 8.5, 12, dark_bg=True)
    s += f'<rect x="{W / 2 - 6}" y="{H / 2 + 7}" width="12" height="0.6" fill="{GOLD}"/>'
    s += text(W / 2, H / 2 + 13, WEB, 8, 600, "#FFFFFF", "middle")
    return svg(W, H, s, b)


def comp_slip():
    b, W, H = 3, 216, 105
    L, R = b + 20, b + 190
    s = logo(L, b + 12, 13)
    s += text(R, b + 23.5, "With compliments", 22, 700, GREEN, "end", family="Display")
    s += f'<rect x="{L}" y="{b + 33}" width="{R - L}" height="0.35" fill="{GOLD}"/>'
    s += f'<rect x="0" y="{b + 85}" width="{W}" height="{H - b - 85}" fill="{GREEN}"/>'
    s += f'<rect x="0" y="{b + 84.2}" width="{W}" height="0.8" fill="{GOLD}"/>'
    s += text(W / 2, b + 92.2, f"{ADDR1}, {ADDR2}  ·  {PHONE}  ·  {EMAIL}  ·  {WEB}", 7.2, 500, "#FFFFFF", "middle")
    return svg(W, H, s, b)


def envelope():
    W, H = 220, 110                                    # DL, printed on ready-made envelopes: no bleed
    s = logo(12, 11, 11)
    for i, line in enumerate([ADDR1, ADDR2, WEB]):
        s += text(12, 29 + i * 3.9, line, 7.5, 600 if line == WEB else 400, GREEN if line == WEB else GREY)
    s += f'<rect x="12" y="{H - 14}" width="40" height="0.6" fill="{GOLD}"/>'
    s += text(12, H - 9, "Makers of iVision StaySuite", 6.8, 500, GREY)
    return svg(W, H, s, 0)


def id_front():
    b, W, H = 3, 60, 91.6                              # CR80 portrait 54 x 85.6 mm
    s = f'<rect width="{W}" height="{b + 26}" fill="{GREEN}"/>'
    lw = 7 * 3.8
    s += logo(W / 2 - lw / 2, b + 5, 7, dark_bg=True)
    s += f'<rect x="{W / 2 - 12}" y="{b + 18}" width="24" height="30" rx="1.5" fill="#EEF2EF" stroke="#FFFFFF" stroke-width="1"/>'
    s += text(W / 2, b + 34.5, "PHOTO", 7, 600, "#A8B3AE", "middle", spacing=0.15)
    s += text(W / 2, b + 58, NAME, 11, 700, DEEP, "middle")
    s += text(W / 2, b + 63, TITLE, 8, 600, GOLD_DK, "middle")
    s += text(W / 2, b + 71, "Staff No.  [IVS-0000]", 7, 500, GREY, "middle")
    s += f'<rect x="0" y="{b + 78}" width="{W}" height="{H - b - 78}" fill="{GOLD}"/>'
    s += text(W / 2, b + 82.4, "STAFF", 7.5, 800, DEEP, "middle", spacing=0.3)
    return svg(W, H, s, b)


def id_back():
    b, W, H = 3, 60, 91.6
    x = b + 5
    s = text(x, b + 9, "This card is the property of", 7, 400, INK)
    s += text(x, b + 12.6, CO + ".", 7, 700, INK)
    s += text(x, b + 18, "If found, please return to:", 7, 400, INK)
    for i, line in enumerate([ADDR1, ADDR2, PHONE]):
        s += text(x, b + 21.8 + i * 3.6, line, 7, 500, GREY)
    s += f'<rect x="{W / 2 - 11}" y="{b + 35}" width="22" height="22" rx="1" fill="none" stroke="#A8B3AE" stroke-width="0.3" stroke-dasharray="1 0.8"/>'
    s += text(W / 2, b + 46.8, "[QR / barcode]", 6, 500, "#A8B3AE", "middle")
    s += text(x, b + 64, "Valid until  [MM / YYYY]", 7, 500, INK)
    s += f'<rect x="{x}" y="{b + 72}" width="34" height="0.25" fill="{INK}"/>'
    s += text(x, b + 75, "Authorised signature", 6, 400, GREY)
    s += f'<rect x="0" y="{b + 80}" width="{W}" height="{H - b - 80}" fill="{GREEN}"/>'
    s += text(W / 2, b + 84.6, WEB, 7, 600, "#FFFFFF", "middle")
    return svg(W, H, s, b)


ITEMS = {
    "Letterhead-A4": letterhead, "Business-Card-Front": card_front, "Business-Card-Back": card_back,
    "Compliment-Slip-DL": comp_slip, "Envelope-DL": envelope, "Staff-ID-Card-Front": id_front, "Staff-ID-Card-Back": id_back,
}

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in ITEMS.items():
        (OUT / f"iVision-{name}.svg").write_text(fn())
    print("\n".join(sorted(p.name for p in OUT.glob("*.svg"))))
