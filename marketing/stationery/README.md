# iVision Smart Resources stationery

For the printing press. Every item comes in three forms:

| Folder | What it is | Use it for |
|---|---|---|
| `editable/` (SVG) | Vector artwork with live, editable text | **Open in CorelDRAW** (File › Import, or File › Open), fill in the placeholders, then print or save as .cdr |
| `print-pdf/` (PDF) | Vector, exact size including bleed, fonts embedded | Sending to the press once the details are filled in. CorelDRAW also opens these |
| `jpeg-300dpi/` (JPEG) | 300 dpi pictures at full size including bleed | Proofs, WhatsApp previews, and presses that print from pictures |
| `fonts/` | Inter, the typeface used (free, SIL Open Font License) | **Install on the computer running CorelDRAW before opening the SVGs**, or the text changes font |

CorelDRAW's own `.cdr` format can only be saved from CorelDRAW. Open the SVG, check it, and use File › Save As › CDR.

## Fill in the placeholders first

Everything in **[square brackets]** is a placeholder: `[Street address]`, `[City], [State]`, `[+234 000 000 0000]`,
`[name@i-visionsmart.com]`, `RC [000000]`, and on cards `[Full Name]`, `[Job Title]`, `Staff No. [IVS-0000]`,
`[MM / YYYY]`, `[QR / barcode]`. Edit them in CorelDRAW, and make one business card and one ID card per person.
Then convert the text to curves (Ctrl+Q) before sending to the press, so the fonts cannot change.

**Logo.** The iVision mark and wordmark in these files were drawn for this set, because the company's existing logo was
not available here. If iVision Smart Resources already has an official logo, replace it in each file, or send it and the
whole set will be redone with it.

## Sizes and printing

Items marked with bleed have 3 mm extra on every side; the press trims it off. Keep text at least 4 mm inside the trim.

| Item | Trimmed size | File size (with bleed) | Suggested stock | Sides |
|---|---|---|---|---|
| Letterhead | A4, 210 × 297 mm | 216 × 303 mm | 100 gsm bond or 120 gsm uncoated | 1 |
| Business card | 85 × 55 mm | 91 × 61 mm | 350 gsm, matt lamination both sides | 2 (front and back) |
| Compliment slip | 210 × 99 mm (⅓ A4) | 216 × 105 mm | 100 gsm bond | 1 |
| DL envelope | 220 × 110 mm | no bleed: printed on ready-made envelopes | 100 gsm white, peel and seal | 1 |
| Staff ID card | CR80, 54 × 85.6 mm, portrait | 60 × 91.6 mm | PVC card, gloss; lanyard slot at the top | 2 (front and back) |

## Colours

| Colour | Screen (HEX) | Print (CMYK, approximate) |
|---|---|---|
| iVision green | #1F5C4A | C80 M35 Y70 K35 |
| Deep green | #14302A | C85 M50 Y75 K60 |
| Gold | #C9A227 | C20 M30 Y95 K5 |
| Dark gold (text on white) | #9C7C14 | C30 M40 Y100 K20 |

The CMYK values are a starting point. **Ask the press for a printed proof** of the business card and check the green and
gold before the full run, because they print differently on different papers.

## Changing the designs

The artwork is generated from `src/make.py` (the layout and placeholders) and `src/render.js` (the PDFs and JPEGs):

```bash
python3 src/make.py
```

```bash
node src/render.js
```
