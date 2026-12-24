# Kako look and feel: tokens

The palette, type and shapes of Kako's web app. The values come from the "Kako Look and Feel" preview Claude
built on Nov 24, 2026 from Pim's direction (emerald and teal, gold and amber, orange, charcoal, white type). Every text colour was checked against WCAG AA (4.5:1 or better) on `bg`, `surface` and
`raised` in its own theme. The web app holds them in `web/src/app/globals.css` (the tokens, under the same names)
and `web/src/app/layout.tsx` (the fonts); change them there and here together.

Status (Nov 25, 2026): built into the session screen (Phase 5, task 1). Pim has not yet approved or changed the
direction; a change goes here first, then into the theme. On Dec 24, 2026 the web app was checked against
[Slopstrap](https://slopstrap.mikelacher.com/#components), a joke library of the patterns generated interfaces share,
as Pim asked, and what Kako had of them came out: see [What Kako leaves out](#what-kako-leaves-out).

## Colour tokens

Dark is the default (the video is shot in dark). Light uses the same token names with deeper colours.

| Token | Dark | Light | Use |
| --- | --- | --- | --- |
| `bg` | `#0A0F0D` | `#F5F7F4` | Page ground. Charcoal with a slight green lean |
| `surface` | `#111916` | `#FFFFFF` | Cards, panels |
| `raised` | `#17221E` | `#EEF3EF` | User chat bubbles, secondary buttons, active tab |
| `line` | `#22302B` | `#DCE5E0` | Borders, table rules |
| `line-strong` | `#2E3F39` | `#C6D3CC` | Stronger borders, button outlines |
| `fg` | `#F2F6F3` (17.7:1) | `#0D1613` (17.1:1) | Body text. Never pure white |
| `muted` | `#9DAEA6` (8.3:1) | `#52625B` (6.0:1) | Secondary text, labels, timestamps |
| `emerald` | `#34D399` (10.1:1) | `#047857` (5.1:1) | Brand. Current, approved, on track. Main button |
| `teal` | `#2DD4BF` (10.4:1) | `#0F766E` (5.1:1) | Links, focus rings, tool names in agents' steps |
| `gold` | `#FCD34D` (13.4:1) | `#8A5A00` (5.5:1) | Waiting for the household's yes: approval cards, dreaming's proposals, "to revisit" |
| `orange` | `#FB923C` (8.5:1) | `#C2410C` (4.8:1) | Changed: life events, lines in "what changed". Use sparingly |
| `rose` | `#FB7185` (7.2:1) | `#BE123C` (5.8:1) | Off track, rejected options, failed what-ifs, retracted facts, errors |
| `meko` | `#B9A4FF` (9.0:1) | `#6D3FD6` (5.9:1) | Only on things that came from Meko (memories, knowledge, traces) |
| `on-accent` | `#04221A` | `#FFFFFF` | Text on the main button and on an open bookmark |

Soft fills for chips (the background behind the coloured text; a chip has no border):

| Token | Dark | Light |
| --- | --- | --- |
| `emerald-soft` | `rgba(52,211,153,.12)` | `#E1F3EA` |
| `gold-soft` | `rgba(252,211,77,.12)` | `#FBF0CF` |
| `orange-soft` | `rgba(251,146,60,.13)` | `#FDE9DC` |
| `rose-soft` | `rgba(251,113,133,.12)` | `#FCE7EB` |
| `meko-soft` | `rgba(185,164,255,.13)` | `#EEE8FD` |

The page ground is `bg`, flat, in both themes. Buttons are flat too: the main one is `emerald` with
`on-accent` text.

## One meaning per colour

| State | Colour | Examples |
| --- | --- | --- |
| Current | emerald | A fact true now, an approved decision, a figure on track |
| Waiting for your yes | gold | A proposal from an agent or dreaming. Nothing gold is household knowledge yet |
| Changed | orange | A life event, a row in "what changed" |
| Replaced | muted, struck through | The old value, kept, never deleted (e.g. ~~₱52,000~~ replaced) |
| Rejected | rose | An option turned down, a failed what-if, a retracted mistake |
| From Meko | meko violet | A memory, a knowledge entry, a trace, a `context_search` call |

Orange and rose are kept apart on purpose, so a pay raise never looks like a warning.

Comparing an option with today's plan (Pim, Nov 25) uses two of these for the change: emerald when
the option is better for the household (paid off sooner, less interest, a target reached), rose when
it is worse (later, more, never reached), and muted when nothing changes. The change is written in
words ("38 months sooner", "never reached"), so the colour never stands alone. What is left
unplanned gets no colour: it is the household's to plan, neither better nor worse.

## Charts

The money screen's donut (where each peso of the pay goes) has a palette of its own, so a part of the
pay never borrows a state colour above. Each colour means one part, nothing else, always in this
order clockwise from twelve o'clock. Checked with a colour-vision-deficiency validator against each
theme's panel: dark passes every check; light passes with a contrast warning, so the legend beside
the ring always carries each part's name, amount and share in words.

| Token | Part | Dark | Light |
| --- | --- | --- | --- |
| `chart-needs` | Needs | `#338CED` | `#257DE0` |
| `chart-wants` | Wants | `#E76624` | `#F47230` |
| `chart-debt` | Debt | `#00A888` | `#00B894` |
| `chart-savings` | Savings | `#D28E05` | `#F2A600` |
| `chart-unplanned` | Not planned yet (neutral) | `#5D6E67` | `#A7B5AE` |

Segments are separated by a 2px gap in the panel's colour. Hovering a segment or its legend row
names it in the middle of the ring; text stays in the text colours, never the part's colour.

The date screen's road uses the same tokens for the same things: `chart-debt` for what is owed,
`chart-savings` for what is saved, `chart-unplanned` for what the first plan had. What has happened is a
2px line with a dot for each statement; what the plan expects is the same colour at 60%. Lines have a
legend, a crosshair that names every value of its month, and the same months as a table. A date that
moved is a dot on a line of months: neutral for an earlier answer, emerald for today's, gold for the one
that waits for a yes, with the family's own day as a dashed line through every row.

Every plan tried is a dot by what it costs and how often it comes up short: emerald for today's plan,
the text colour for the few the screen names, `chart-unplanned` for the rest, larger where more plans come
out the same. A month that could go wrong is a square: rose with a cross where the savings run out, emerald
and empty where they hold, so the cross says it without the colour.

## Type

| Role | Family | Weights | Where |
| --- | --- | --- | --- |
| Display | Unbounded | 500, 700 | Wordmark (700, lowercase "kako", letter-spacing -0.02em), page titles, panel titles (500), one big figure per screen |
| Text | Plus Jakarta Sans | 400, 500, 600, 700 | Everything else. Tabular figures (`font-variant-numeric: tabular-nums`) wherever pesos appear |
| Working | Geist Mono | 400, 500 | Tool calls, formulas, ids, the agents' steps |

All three carry the peso sign ₱ (checked against the Google Fonts files). Sora, Outfit and JetBrains Mono do not, so
avoid them. Fallbacks: `system-ui, sans-serif` and `ui-monospace, Menlo, Consolas, monospace`. In Next.js, load
them with `next/font/google`.

Sizes used in the preview: body 15px / line-height 1.55; chat bubble 14.5px; panel title 17px Unbounded 500
(letter-spacing -0.015em); section title 22 to 28px Unbounded 500 (-0.02em); page title 28 to 44px Unbounded 500
(-0.025em); hero figure 30px Unbounded 500 (-0.02em); a small title over a list or a table 13.5px, 600, muted, in sentence
case (`small-title`); chips 12.5px 600; meta text 12.5 to 13.5px; mono 12.5 to 13px.

## Shape and state

- Radii: buttons and the composer's controls 10px; panels and cards 12px; state chips 6px; the view chips at the top
  of a screen and the starter questions are round.
- Panels: `surface` fill, 1px `line` border, padding 18px, inner gap 14px. No blur, no shadow. A panel never sits in a
  panel: inside one, use a rule, a heading or a table.
- **A card's border says its state, and only that.** It is the state colour at 60% mixed into `line`, the same on all
  four sides: gold waiting, emerald approved, orange changed, rose refused or failed. Nothing glows and nothing sweeps.
- A chip is a state in one or two words ("To revisit", "Coming", "Proposed"), on a card or a row. A date, a count, a
  source or a note is plain text. A row never repeats the state its heading already gives.
- Shadow only on what floats over the page: a detail sheet, a menu, a chart's tooltip, and the books.
- Focus: 2px `teal` outline, offset 2px.

## Style rules

1. Dark first, light just as finished.
2. Flat surfaces on charcoal; a border's colour means state.
3. Text is one colour. No gradient, highlight or odd italic word in a heading.
4. The swirl art (Pim's title card) only on big moments: the video's first frame, empty states, the first screen.
5. Violet means Meko, nowhere else.
6. Pesos line up: tabular figures, two decimals in tables, whole pesos in sentences, ₱ before the number.
7. The money, plan, timeline, decisions and metrics screens and the system check keep the line "Synthetic data.
   Not financial advice." at their foot. The chat screens (a new session, a session) leave it out, so nothing sits
   under the composer (Pim, Nov 25).

## What Kako leaves out

Each is a pattern that makes an interface look generated, whatever it says. `web/src/lib/look.test.ts` fails when the
ones marked * come back.

| Left out | Instead |
| --- | --- |
| Gradient text*, gradient buttons, glows, sweeps and shimmers | One text colour, flat buttons, a border in the state's colour |
| Blurred glass*, halos, dust and grids behind the page | `bg`, flat; `surface` for panels |
| Small capitals over a title*, pills and badges for what is not a state | `small-title` in sentence case, plain text |
| A thick coloured line down a card's left side* | The whole border, only when the card has a state |
| Blinking dots | One dot, and only while a turn is really running |
| Icons in tinted squares; cards inside cards | The icon alone; rules and headings |
| Three or four equal cards in a row; big numbers in tiles | A list with rules, or one strip of figures the engine worked out |
| Sparkles and emoji* | A Lucide icon that names the thing, or none |
| Lines that only sound good ("not just X, it's Y") and long dashes | What the thing does, in one plain sentence |

Kept, because each is Pim's choice and stands for something: the swirl art on the empty new-session screen, the mark and
Unbounded for titles, the view chips, the decisions as books with their covers and ribbons, and the donut's palette. The
grey 2px line beside a person's own words (`quote`) stays too: it marks a quotation and has no colour.

## Open

- Pim's approval of this direction (no changes requested yet).

## Decided

- Layout: like ChatGPT, Claude and Gemini (Pim, Nov 25): the sessions down the left, the conversation in the
  middle, the composer at the bottom. See [architecture.md](architecture.md#the-session-screen).
- Screens (Pim, Nov 25): a screen's title large at the top left (Unbounded 500, 28px on a phone,
  34px wide), with its views as chips under it; a list first, one line per item (a grid of cards until
  Dec 24), and an item's details in a sheet (from the right, or from the bottom on a phone). Built on
  the timeline first (`PageHeader`, `ViewChips`, `DetailSheet`).
- Decisions as books (Pim, Nov 25): each decision a book on a shelf, opened at three bookmarks on one
  row. A book's cover is a coloured object, the same in both themes, its colour and pattern standing
  for the session it was made in: the one place colour is decoration, so covers keep to deep teal,
  green and brown and never use a state colour. The gold ribbon on a cover means "to revisit", as
  gold does everywhere. The open bookmark takes its own colour (emerald the decision, gold to
  revisit, teal the facts); an option turned down is greyed, with no colour.
- The swirl art (Pim's title card, `web/public/swirl.jpg`, 1400 x 724) sits on the empty new-session screen.
- The mark (Pim, Nov 25): three rising bars, emerald, gold and orange, over an orange swoosh
  (`web/public/kako-mark.png`, 256 x 256, transparent, so it sits on both themes). It goes to the left of the
  wordmark (26px beside the sidebar's 22px "kako", 22px on a phone's top bar) and alone at the top of the
  collapsed sidebar. It is a picture beside the word, never in place of it.
- The sidebar collapses (Pim, Nov 25), as ChatGPT's does: the panel icon at the header's right, after the theme
  switch, folds it to a 60px rail of icons; on the rail the mark turns into the panel icon under the pointer or
  the keyboard's focus and opens it again.
- The fonts load with `next/font/google` and the `latin-ext` subset as well as `latin`: the peso sign (U+20B1) is
  only in `latin-ext`.
- The theme is kept per device (`kako-theme` in local storage) and set before the first paint, so it never flashes.
