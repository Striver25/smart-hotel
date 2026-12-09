# StaySuite video adverts

Five short adverts for social media, plus a longer showreel for screens at events, the reception and the office.
They are MP4 (H.264, 30 frames a second), which every platform and TV accepts. Each comes with a `-poster.jpg` to use as the
thumbnail or cover.

| Advert | Length | 9:16 | 1:1 | 16:9 |
|---|---|---|---|---|
| Ad1: One system for the whole hotel | 25 s | ✓ | ✓ | ✓ |
| Ad2: Guest app | 24.5 s | ✓ | ✓ | ✓ |
| Ad3: Booking.com, Expedia and Airbnb | 22 s | ✓ | ✓ | ✓ |
| Ad4: Know your numbers | 21.5 s | ✓ | ✓ | ✓ |
| Ad5: Built for Nigeria | 22.5 s | ✓ | ✓ | ✓ |
| Showreel (onsite screens) | 86 s, loops | | | ✓ |

**Which size where**

| Size | Use it for |
|---|---|
| 9:16 (1080 × 1920) | Instagram and Facebook Reels and Stories, TikTok, WhatsApp Status, YouTube Shorts |
| 1:1 (1080 × 1080) | Instagram, Facebook and LinkedIn feed posts, X, WhatsApp groups |
| 16:9 (1920 × 1080) | YouTube, LinkedIn video, the website, email, and presentations |

**Showreel on a TV or screen:** copy `StaySuite-showreel-16x9.mp4` to a USB stick and play it on repeat. In PowerPoint, use
Insert › Video, then Playback › Loop until stopped and Start automatically.

## Sound

The videos have a silent soundtrack. Social media videos mostly play muted, so all the messages are on screen. To add music,
pick a track from the platform's own music library when you post (Instagram, TikTok and Facebook music is licensed for
use there), or use a royalty-free track in CapCut. Do not add commercial songs you have not licensed.

## Contact on the end card

The end card shows the StaySuite logo, a one-line description and **Book a demo**, with no web address or phone number.
To add one (for example a WhatsApp number or a StaySuite web address), render again with it:

```bash
STAYSUITE_CONTACT="WhatsApp +234 000 000 0000" node src/render.js all all .
```

## Captions to post with them

Swap in your WhatsApp number or contact link where it says [contact].

**Ad1: One system for the whole hotel**
> Front desk, restaurants and bars, guest app, stores, payroll and accounts, all in one system. StaySuite is hotel
> management software made in Nigeria: priced in naira, and it keeps working when the internet drops.
> Book a 30-minute demo with your own room types: [contact]
> #HotelManagement #HotelSoftware #Hospitality #Nigeria #Abuja #Lagos #PMS #StaySuite

**Ad2: Guest app**
> Your guests scan a QR code at check-in, and your hotel is in their pocket: room service straight to the kitchen, spa and
> golf bookings, a live bill, smart room controls and a 24-hour AI concierge. Nothing to download.
> #GuestExperience #HotelTech #SmartHotel #Hospitality #Nigeria #StaySuite

**Ad3: Booking.com, Expedia and Airbnb**
> Sell your rooms on Booking.com, Expedia and Airbnb, and never overbook. StaySuite sends your free rooms and rates to every
> site every minute, and brings the bookings straight into your calendar. Plus your own booking engine, with no commission.
> #ChannelManager #BookingCom #HotelRevenue #Hospitality #Nigeria #StaySuite

**Ad4: Know your numbers**
> Occupancy, ADR, RevPAR, sales by outlet, stock and profit by department, on your phone before breakfast. StaySuite sends
> the day's summary to management on WhatsApp every morning.
> #HotelOwners #HotelManagement #RevPAR #Hospitality #Nigeria #StaySuite

**Ad5: Built for Nigeria**
> Internet down? Your hotel keeps running. StaySuite runs on a server in your hotel, with naira, 7.5% VAT, PAYE and pension
> built in. From demo to go-live with local training and support.
> #MadeInNigeria #HotelSoftware #Hospitality #Abuja #Lagos #StaySuite

## About the pictures

All screens come from the StaySuite demo for made-up hotels ("Palm Grove Hotel" and "Demo Hotel") with sample guests and
prices. No real hotel, guest or client is shown. Do not name a client in a post until they agree in writing.

## Changing or adding adverts

The adverts are built from `src/`: the words and pictures of each one are in `src/ads.js`, the look in `src/index.html`,
and the pictures in `src/img/`. To render again after a change (needs Node.js with Playwright, and ffmpeg):

```bash
node src/render.js all all .
```

```bash
node src/render.js 3-channels v .
```

The first renders every advert in every size. The second renders one advert in one size (v = 9:16, s = 1:1, h = 16:9).
Add `--stills` at the end to save one picture per scene instead of a video, for checking the layout.
