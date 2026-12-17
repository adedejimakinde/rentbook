# Atglace

The design system for Atglace Events & Rentals LLC, a party and event rental company serving the Dallas-Fort Worth area. Tagline: "Rent. Celebrate. Make memories." Positioning: "Your one-stop shop for event rentals."

## Voice

Warm, clear and local. We talk like a friendly DFW crew that shows up on time: short sentences, real details (delivery, setup, sandbags and stakes, power outlets), no hype words. Prices and rules are stated plainly. Examples: "We deliver, set up and pick up." "Pick your date and see what's free." "Balance due 7 days before your event."

## Visual foundations

- Ground: `surface-soft` for pages, `surface` for cards. Lots of white; colour is used with intent.
- Colour weight: 60% white and soft surfaces, 30% `brand` and `brand-deep`, 10% `accent` for the one primary action per screen. `accent-bright` and `gold` are decoration only.
- On phones colour is an accent, not a block: chips, buttons, badges and `surface-tint` panels. Feature panels (Party packages, About closing) are `surface-tint` with `ink` text on phones and `brand-deep` from 640px up. Only the footer and the staff header stay full-width purple.
- One primary action per screen in `accent` (Book now, Check availability, Pay). Secondary actions are `brand` outline or text buttons.
- Type: Montserrat only, weights 500, 600 and 700. Display and headings 700, body 500. Numbers use tabular figures. No text is ever under 12px, on any screen.
- Contrast: all text meets WCAG AA against what is really behind it, tints, gradients and photos included: 4.5:1, or 3:1 for 24px text or 18.66px bold.
- Shapes are soft and friendly: pills for buttons, chips and badges; `radius-md` for cards; `radius-lg` for hero media and sections.
- Depth: `shadow-card` for floating cards, `shadow-lift` on hover. No other shadows.
- Never: gradient washes, emoji as icons, underlined links outside body copy, left-border accent cards, gold or hot pink text on white.

## Iconography

Inline stroke icons, 2px stroke, round caps and joins, 20 to 24px, coloured with the text they sit beside. Icons sit in a 34 to 40px `surface-tint` tile (or a status tint) when they lead a row. The brand sparkle (four-point star) is used once per section at most, in `accent-bright`.

## Components (patterns)

- **Button:** pill, 44px tall on phones with a 14px label (15px for the main action); 44 to 52px with 15px labels from 640px up. Primary `accent` with white text; secondary 2px `brand` outline; ghost `brand` text with a chevron.
- **Chip / filter:** pill, 40px drawn on phones with a 48px hit area (44px from 640px up), 13px 700, `border-strong` outline at rest, `brand` fill with white text when active.
- **Badge:** pill, 12px 700, status colour on its tint (success, warning, danger). "Popular" uses `gold` background with `ink` text.
- **Product card:** `surface`, `radius-md`, square image on top, 12px padding with the badge over its top-left corner, name (14 to 15px on phones), one-line description in `ink-muted`, price (14 to 15px bold on phones, "/ day" 12px) and availability dot. Lifts with `shadow-lift` on hover.
- **Category tile:** on phones 4:5, `radius-md`, the photo fills the tile and the name (14px bold, white) and rental count (12px) sit at the bottom on a soft `ink` gradient (90% at the edge, 70% at 30%, clear by 70%) so the text keeps AA on any photo. Without a photo: `surface-tint` with `ink` text. From 640px up: 3:4 with the name at the top and the count and an arrow at the bottom, each on an `ink` fade (85% at the edge, 65% at 30% from the top and 15% from the bottom) so both keep AA on light studio photos.
- **Section header:** eyebrow in `accent` uppercase, h2 in `ink`, optional ghost link on the right.
- **Row list:** 52px minimum rows on phones (60px from 640px up) divided by `border` hairlines, leading icon tile, chevron at the end.
- **Switch:** 50 by 30px pill, `brand` when on, `border-strong` tone when off, real `role="switch"`.
- **Form field:** label above (13px 700, or 12px caps), 44px input on phones (46px from 640px up) with 16px text at every width (so iPhones do not zoom), `radius-sm`, `border-strong` 1.5px, `ink-muted` placeholder, focus ring 3px `brand-bright` at 40%. The quick check stacks its fields on phones.
- **Header:** white, logo left, cart and "Shop rentals" right, a `gold` rule under it. 56px tall on phones including a 2px rule, with a 36px logo and a compact 13px "Shop rentals" pill; 64px plus a 3px rule from 640px up.
- **Footer:** `brand-deep`, white logo, link grid without underlines, service-area cities, social icons, contact. On phones: 48px logo, 13px text, three link columns from 360px (two below).
- **Sticky bar:** white, 8px + 44px action + 8px on phones (60px), growing only by the part of the iPhone home-bar inset beyond 8px. A 44px action cannot fit in 64px including a full 34px home-bar inset, so the inset is added rather than overlapped.
- **Floating WhatsApp:** `whatsapp` circle (52px on phones, 56px from 640px up), bottom right, never overlapping prices or inputs: pages with a sticky bar lift it above the bar.
- **Staff tab bar:** 4px + 48px tabs + 4px plus the home-bar inset, 12px labels.

## Layout and density

Compact and refined, like a modern e-commerce app, never like an oversized template site.
- Fluid, never fixed: layouts use %, fr, minmax and max-width containers. Designs drawn at 390px are a reference, not a fixed width.
- Phones (under 640px) use a compact scale, like a modern shopping app: small bold headings, small clean cards, calm checkout. Tablet and desktop keep the larger scale.
- Type scales with the screen using clamp(). Phones: hero and page titles 24 to 28px, section titles 20 to 22px, block titles 16px, card titles and card prices 14 to 15px, body 14 to 15px, labels and meta 12 to 13px, eyebrows 12px uppercase with 0.14em letter spacing. Form controls 16px. Desktop: hero up to 44px, page titles 22 to 26px (30px on item and catalogue pages), section titles 19 to 22px, body 15px.
- The minimum text size is 12px everywhere (badges, "/ day", caps labels, tab labels and date tiles included).
- Spacing comes only from the spacing tokens. Sections are 32px apart on phone, 40px on tablet and 64px on desktop; on phones cards use 12px padding and 8 to 12px gaps.
- Side padding 16px on phone, 24px on tablet, 32px on desktop; content max-width 1200px.
- Hero media is at most 40% of the phone screen height (`min(40svh, 280px)`; 520px on desktop), so the next section always shows on first load. No section is ever full screen height.
- Shelves: about 1.75 to 1.9 product cards per phone screen, so the next card always peeks in; category tiles about 2.3 per screen.
- Grids: product cards 1 column under 360px, 2 on phones from 360px, 3 on tablets, 4 on desktop.
- Tap targets are at least 44 by 44px; a 40px chip gets its 48px hit area from a pseudo-element.
- Every page works at 320, 360, 375, 390, 412 and 430px phones, 768 and 1024px tablets and 1280px desktop, with no sideways scrolling, overlap or clipped text. Sticky bars respect iPhone safe areas.
- The owner dashboard uses the same compact scale on phones: 22px greeting, tighter stat cards (12px padding, 8px gaps) with 20 to 22px figures, 52px rows and a tighter tab bar.
- Checked automatically: the Chromium audits run every public and staff page at 320, 360, 390, 412 and 430px, and the WebKit audit runs the iPhone SE, 13 and 15 Pro Max profiles, for sideways scroll, tap targets, 12px minimum text and AA contrast (`tests/text_audit.py`); the text checks also run at 768 and 1280px.

## Motion

Motion is quick, light and optional:
- Scroll reveal: elements fade in and rise 16px over 500ms with ease-out, staggered 60ms, once.
- Shelves: CSS scroll-snap rows where the next card peeks in from the edge, with a slim progress line that fills as you swipe and arrow buttons on desktop. No dots.
- Hero: labelled tabs (Birthdays, Weddings, Church and school, Concessions) swap the hero content when tapped. Nothing rotates on its own, so nothing needs a pause button.
- Hover: cards lift 4px with `shadow-lift`, images scale 1.04 inside their frame.
- Marquee strips (cities served, reviews) scroll slowly and pause on hover.
- Everything respects `prefers-reduced-motion`: motion is removed, content stays.
- Budget: no animation libraries; CSS plus a few lines of Alpine or vanilla JS.
