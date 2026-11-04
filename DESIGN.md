---
name: clipper
description: Vysílací pult. A dark broadcast-studio control panel for two automated faceless YouTube channels.
colors:
  studio-black: "#0f1013"
  control-room: "#13151a"
  graphite-panel: "#171a20"
  raised-graphite: "#1d2128"
  hairline: "#2a2f38"
  hairline-soft: "#22262e"
  hairline-hover: "#3a404b"
  monitor-white: "#eef0f3"
  console-grey: "#c3c8d1"
  muted-slate: "#8f97a4"
  ident-ink: "#111111"
  on-air-red: "#ff453a"
  standby-amber: "#f2a93b"
  fault-red: "#ff6b61"
  clear-green: "#47c98b"
  distilled-yellow: "#ffd400"
  marble-gold: "#e8c27a"
  unassigned-ident: "#9aa1ad"
typography:
  display:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 750
    lineHeight: 1.5
    letterSpacing: "-0.015em"
  headline:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: "-0.01em"
  title:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 700
    lineHeight: 1.5
    letterSpacing: "-0.005em"
  body:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 450
    lineHeight: 1.5
  body-sm:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 550
    lineHeight: 1.5
  label:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 650
    lineHeight: 1.5
  ident:
    fontFamily: "Montserrat, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 750
    lineHeight: 1.35
    letterSpacing: "0.01em"
  mono:
    fontFamily: "ui-monospace, SF Mono, Menlo, monospace"
    fontSize: "0.9em"
rounded:
  chip: "4px"
  sm: "6px"
  md: "8px"
  badge: "10px"
  full: "999px"
spacing:
  hair: "2px"
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
  gutter: "28px"
components:
  channel-ident:
    backgroundColor: "{colors.distilled-yellow}"
    textColor: "{colors.ident-ink}"
    typography: "{typography.ident}"
    rounded: "{rounded.chip}"
    padding: "3px 9px"
  channel-ident-sm:
    backgroundColor: "{colors.distilled-yellow}"
    textColor: "{colors.ident-ink}"
    rounded: "{rounded.chip}"
    padding: "2px 7px"
  button-channel:
    backgroundColor: "{colors.distilled-yellow}"
    textColor: "{colors.ident-ink}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "9px 14px"
  button-quiet:
    backgroundColor: "{colors.raised-graphite}"
    textColor: "{colors.monitor-white}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "9px 14px"
  button-quiet-hover:
    backgroundColor: "#252a33"
  button-xs:
    rounded: "{rounded.sm}"
    padding: "6px 10px"
  button-icon:
    rounded: "{rounded.sm}"
    size: "36px"
  input:
    backgroundColor: "{colors.control-room}"
    textColor: "{colors.monitor-white}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "8px 10px"
  nav-tab:
    textColor: "{colors.console-grey}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "8px 12px"
  nav-tab-hover:
    backgroundColor: "{colors.graphite-panel}"
    textColor: "{colors.monitor-white}"
  nav-tab-active:
    backgroundColor: "{colors.raised-graphite}"
    textColor: "{colors.monitor-white}"
  day-switch-active:
    backgroundColor: "{colors.raised-graphite}"
    textColor: "{colors.monitor-white}"
    rounded: "{rounded.sm}"
    padding: "6px 12px"
  filter-chip:
    textColor: "{colors.console-grey}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.full}"
    padding: "6px 12px"
  filter-chip-active:
    backgroundColor: "{colors.distilled-yellow}"
    textColor: "{colors.ident-ink}"
  count-badge:
    backgroundColor: "{colors.standby-amber}"
    typography: "{typography.label}"
    rounded: "{rounded.badge}"
    padding: "0 6px"
    height: "18px"
  panel:
    backgroundColor: "{colors.graphite-panel}"
    rounded: "{rounded.md}"
    padding: "16px 18px"
  rundown-cell:
    backgroundColor: "{colors.control-room}"
    typography: "{typography.body-sm}"
    padding: "10px 12px 12px"
    height: "108px"
  rundown-cell-aired:
    backgroundColor: "{colors.raised-graphite}"
  rundown-cell-scheduled:
    backgroundColor: "{colors.graphite-panel}"
  rundown-cell-off:
    backgroundColor: "{colors.studio-black}"
  alert:
    backgroundColor: "{colors.raised-graphite}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "10px 12px"
  clip-card:
    backgroundColor: "{colors.graphite-panel}"
    rounded: "{rounded.md}"
    padding: "14px"
---

# Design System: clipper

## Overview

**Creative North Star: "The Playout Desk"**

clipper is a broadcast control room rendered as a web page. The ground is near-black studio dark, panels are graphite, and the only saturated colour that is not a state signal is a channel's own station ident: Distilled Ideas yellow and Marble Mind gold, carried wherever that channel appears. The organising object is a playout rundown (channels as rows, the day's slots as columns, a red "now" line) rather than a grid of metric cards; tables, cards and panels around it use the same graphite ladder and hairlines.

Density is operator-grade: compact type (15px body, 13px controls, 12px labels), tight hairline grids, everything readable at a glance on a desk monitor and still usable on a phone with a horizontally scrolling rundown whose channel column stays pinned. The mood is calm and technical; the panel only gets loud when something is wrong (a stopped worker, a failed upload, a blown budget), and then it uses the state colours, never the channel colours.

One variable Montserrat carries everything; hierarchy comes from weight (450 to 750) and a short size ramp, and every time, count and amount sets in tabular figures. Icons are one custom stroke family. Motion is small and functional: a breathing on-air lamp, a rising upload arrow, a settle-in when a decision replaces a card.

**Key Characteristics:**
- Near-black studio ground with a four-step graphite tonal ladder; no drop shadows on surfaces.
- Channel colour is an ident, scoped per row or card through a single `--ch` variable, with dark ink on top.
- State colours (on-air red, standby amber, fault red, clear green) carry meaning only.
- Montserrat variable for all UI text; tabular figures for all numbers; Prague time first, New York time beneath.
- Hairline borders (1px) and soft rectangles (4/6/8px); dashed outline reserved for "empty, needs filling".

## Colors

A dark, desaturated graphite studio lit by two station idents and four meaning-bearing signal colours.

### Primary
- **Distilled Yellow** (#ffd400): the Distilled Ideas station ident (ident chips, the "Vyšlo" aired label, the approve button and active filter on that channel's rows and cards). It doubles as the house accent outside any channel context: the 2px focus ring, the text-selection tint (38% mix), the 2px underline under the active top-bar tab, and the income form's submit button.
- **Marble Gold** (#e8c27a): the Marble Mind station ident, used in exactly the same roles as Distilled Yellow whenever a Marble Mind row, card or chip is shown.
- **Unassigned Ident** (#9aa1ad): the fallback ident for a channel with no configured colour. Neutral on purpose; it never reads as a brand.

### Secondary
- **On-Air Red** (#ff453a): live signals only. The breathing worker lamp (radial gradient around this red), the 2px "now" line through the rundown and its "teď" tag.
- **Standby Amber** (#f2a93b): waiting for the operator. The approval count badge, "N ke schválení" links, the "čeká na schválení" link in an empty slot, intermediate source statuses, warning alerts, the budget meter's sub-optimum band.
- **Fault Red** (#ff6b61): failure. Failed upload cells, failure alerts, source error lines, negative profit, the stopped-worker label and its hollow lamp ring, the budget meter when exceeded.
- **Clear Green** (#47c98b): all-clear. Calm empty states ("Vše v pořádku"), done statuses, positive profit, the approved-decision check, the budget meter's healthy band.

### Neutral
- **Studio Black** (#0f1013): page ground; also the recessed fill of rundown cells where publishing is off or nothing exists.
- **Control Room** (#13151a): ground of the rundown and data tables, inputs, the sticky channel column on mobile, the top bar (at 92% with blur).
- **Graphite Panel** (#171a20): panels, clip cards, the day switcher track, scheduled cells, nav-tab hover.
- **Raised Graphite** (#1d2128): the top rung. Active nav tab and day tab, quiet buttons, alerts, aired cells, inline code, pills.
- **Hairline** (#2a2f38): control borders (inputs, quiet buttons, filter chips, table footer rule, big empty-state dashes).
- **Hairline Soft** (#22262e): structural borders (panel and table edges, rundown grid lines, top bar bottom rule).
- **Hairline Hover** (#3a404b): border on hover for controls and chips, and the dashed frame of an empty slot.
- **Monitor White** (#eef0f3): primary text and links.
- **Console Grey** (#c3c8d1): secondary text, inactive tabs, filter chips, alert body copy.
- **Muted Slate** (#8f97a4): tertiary text (slot NY times, meta lines, table heads, footnotes); 6.1:1 on Studio Black.
- **Ident Ink** (#111111): text on every ident-coloured fill (chips, aired label, channel button, active filter).

### Named Rules
**The Station Ident Rule.** A channel's colour appears only where that channel is shown, and it always arrives through the per-row or per-card `--ch` variable: as a solid chip fill with Ident Ink, as the channel's approve button, as a 45% inset outline on scheduled cells, or as a 30% tint on pills. A channel never borrows another channel's colour.

**The Meaning-Only Signal Rule.** Red, amber and green mean on-air or failed, waiting, and fine. They are never decoration. On surfaces they appear as 6-10% tints mixed into graphite; solid only on small marks (lamp, now line, count badge, text, icons).

## Typography

**Display Font:** Montserrat variable (100-900, self-hosted), with system-ui, sans-serif
**Body Font:** Montserrat variable, with system-ui, sans-serif
**Label/Mono Font:** ui-monospace, SF Mono, Menlo, monospace (inline code only)

**Character:** A single geometric sans, shared with the Distilled Ideas brand, run at in-between variable weights (450, 550, 650, 750) so the hierarchy reads through weight rather than size jumps.

### Hierarchy
- **Display** (750, 1.5rem, -0.015em): page titles and the large budget figures on Náklady.
- **Headline** (700, 1.25rem, 1.3, -0.01em, balanced wrap): clip titles on approval cards.
- **Title** (700, 1.0625rem): section headings, the brand wordmark (750), slot times in the rundown head, the top-bar clock (650).
- **Body** (450, 0.9375rem, 1.5): default text; hook quotes and long text capped at 65-70ch, footnotes at 90ch.
- **Body Small** (550-650, 0.8125rem): nav tabs, buttons, filter chips, rundown cells, tables, alerts.
- **Label** (600-650, 0.75rem): cell state lines, table heads, meta lines, figure captions, NY times, count badges. Sentence case, no tracking.
- **Ident** (750, 0.8125rem or 0.75rem small, +0.01em, 1.35): channel names on their station colour.

### Named Rules
**The Tabular Clock Rule.** Every time, count, duration, score and amount sets in tabular figures; prose stays proportional (the body default switches tnum off).

**The Two Clocks Rule.** A slot shows Prague time large (Title, 700) with New York time beneath as a Label in Muted Slate; a Prague day abbreviation is appended when the slot falls on the next day.

## Layout

A centred column up to 1480px wide with a 28px gutter (18px top, 16px sides on phones) under a 60px sticky top bar. The top bar is one row: wordmark, tabs, the on-air indicator, then the Prague clock flush right. Page heads are a wrapping flex row (title, filters or controls, actions) with 22px below.

The rundown is a fixed-layout table inside a bordered scroller: a 210px channel column, then equal slot columns, cells 108px tall with 10-12px padding, 1px Hairline Soft grid lines, and a stronger 1px rule (#4a515e) where Prague midnight falls. Below it, a two-column band (1.25fr / 1fr, 20px gap) of panels; it collapses to one column at 1100px with alerts moved first.

Approval cards flow in an auto-fill grid (minimum 520px, 16px gap), each a 200px 9:16 video beside the text column, with actions pinned to the bottom.

At 760px and below: tabs drop to their own full-width row and scroll horizontally, the rundown keeps a 1080px minimum width and scrolls under a sticky 132px channel column, day tabs switch to short labels, and clip cards stack (video up to 320px, centred).

Spacing follows a 2/4/8/12/16/20/28px rhythm, with 6, 10, 14 and 18px used inside controls and panels.

## Elevation & Depth

Flat by construction. Depth comes from a four-step tonal ladder (Studio Black, Control Room, Graphite Panel, Raised Graphite) and 1px hairlines, not shadows. Recessed states (publishing off, no data) step down to Studio Black; emphasised states (aired, active tab, alerts) step up to Raised Graphite. The only blur is the top bar's frosted strip (92% Control Room, saturate 140%, blur 10px).

### Shadow Vocabulary
- **Selected-tab lift** (`box-shadow: 0 1px 2px rgb(0 0 0 / 0.35)`): the active day in the day switcher; the only true drop shadow.
- **Ident outline** (`box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--ch) 45%, transparent)`): scheduled rundown cells.
- **Sticky edge** (`box-shadow: 1px 0 0 var(--line-soft)`): the pinned channel column on mobile.

### Named Rules
**The Tonal Ladder Rule.** To raise something, move it one rung up the graphite ladder; to sink it, move it down. Panels and cards never get drop shadows.

## Shapes

Soft rectangles throughout. Containers (panels, cards, the rundown and table frames, the day switcher) take 8px; controls (buttons, inputs, tabs, alerts, queue rows, the empty-slot frame) take 6px; small marks (ident chips, the aired label, tags, inline code, the focus ring, the budget meter) take 4px. Fully round is reserved for counts and pills (10px), channel filter chips (999px) and the on-air lamp. Thumbnails and videos use 5-6px. Borders are always 1px.

**The Dashed Hole Rule.** A dashed outline means "a gap that should be filled": the empty broadcast slot (1px dashed, inset 6px) and the big "nothing waiting" empty state. It is never used as decoration.

## Components

### Buttons
Compact and tactile: 13px weight 650 labels with a leading 16px icon, 9px 14px padding, 6px corners, a 1px press-down on active.
- **Shape:** gently rounded (6px).
- **Channel (primary):** fill is the current channel's ident colour, Ident Ink text. Outside a channel context it takes the house yellow. Hover brightens it 8%.
- **Quiet (secondary):** Raised Graphite with a Hairline border and Monitor White text; hover deepens to #252a33 with a Hairline Hover border. Used for discard, retry, bulk approve.
- **Sizes:** extra-small (6px 10px, 12px text) for in-row retries; square 36px icon buttons for approve/discard in the overview queue, always with an accessible label.
- **Busy / disabled:** 55% opacity with a progress cursor while the htmx request is in flight.
- **Focus:** the global 2px Distilled Yellow ring, offset 2px.

### Chips
- **Channel ident:** the signature chip. Channel name on its station colour, Ident Ink, 750 weight, 4px corners; a small variant sits in cards, queue rows and table cells.
- **Channel filters:** fully round outline chips (Hairline border, Console Grey). The active channel fills with its ident colour; the active "all channels" chip fills Raised Graphite instead.
- **Tags:** 4px outline tags in Console Grey for clip kind ("dlouhé video").
- **Count badge:** amber round badge with dark ink beside the approvals tab.
- **Status pills:** round Raised Graphite pills tinted 25-30% toward the channel, amber or fault colour by clip state.

### Cards / Containers
- **Corner Style:** 8px.
- **Background:** Graphite Panel on the Studio Black page; tables and the rundown sit on Control Room.
- **Shadow Strategy:** none (see Elevation & Depth).
- **Border:** 1px Hairline Soft.
- **Internal Padding:** 16px 18px for panels, 14px for clip cards, 18px 20px for the budget block.
- **Decided state:** after approve or discard, the card is replaced in place by a short status card that settles in (260ms, 4px rise); discarded cards drop to 70% opacity.

### Inputs / Fields
- **Style:** Control Room fill, 1px Hairline border, 6px corners, 8px 10px padding, 13px text; placeholder #7a8290.
- **Labels:** stacked above the field as 12px weight 600 Muted Slate.
- **Hover:** border shifts to Hairline Hover. **Focus:** the global yellow ring.

### Navigation
- **Top bar tabs:** 13px weight 550 Console Grey text, 6px corners. Hover fills Graphite Panel; the current page fills Raised Graphite in Monitor White and carries a 2px Distilled Yellow underline that sits on the bar's bottom edge.
- **On-air indicator:** a 10px lamp plus label. Live: a red radial-gradient lamp that breathes (2.4s). Off: a hollow Fault Red ring and Fault Red label. On phones the live label hides and only the lamp remains.
- **Day switcher:** a segmented control on a Graphite Panel track; the selected day lifts to Raised Graphite with the selected-tab shadow.
- **Mobile:** tabs move to a full-width, horizontally scrolling second row.

### Rundown Grid (signature)
Channels as rows, slots as columns on one shared timeline. Each cell shows a 12px state line with a 14px icon, then the clip title clamped to three lines.
- **Aired:** Raised Graphite cell; the state is a solid ident-colour "Vyšlo" label with a check, plus a YouTube link.
- **Scheduled:** Graphite Panel cell with a 45% ident-colour inset outline; state text tinted toward the ident.
- **Uploading:** Graphite Panel cell; the upload arrow rises on a 1.2s loop.
- **Failed:** Fault Red tinted (10%) cell, Fault Red state, an extra-small quiet retry button.
- **Empty:** the dashed frame; an amber link to waiting approvals when there are any.
- **Off / past / none:** recessed Studio Black or Muted Slate text.
- **Now:** a 2px On-Air Red line on the left edge of the next slot, with a red "teď" tag in its header on desktop.

### Alerts
Three-column rows (icon, title over text, optional link) on Raised Graphite with 6px corners; failure and warning levels tint the fill 9% / 8% toward Fault Red or Standby Amber and colour the icon and title.

## Do's and Don'ts

### Do:
- **Do** set `--ch` on the row, card or chip that represents a channel and let ident chips, channel buttons, aired labels and scheduled outlines read from it.
- **Do** put Ident Ink (#111111) on every ident-coloured fill.
- **Do** keep the four signal colours for state, as 6-10% tints on surfaces and solid only on small marks.
- **Do** set every time, count and amount in tabular figures, with Prague time first and New York time beneath for slots.
- **Do** raise or sink surfaces by one rung of the graphite ladder instead of adding shadows.
- **Do** use the custom 24×24 stroke icon set (1.75 stroke, round caps and joins) at 13, 14, 16, 18 or 20px.
- **Do** keep motion within the existing vocabulary (160-180ms state transitions on the shared ease-out curve, the lamp, the upload rise, the settle-in) and honour reduced motion by switching it all off.

### Don't:
- **Don't** mark a channel with a coloured side stripe thicker than 1px on rows or cards; the ident is a filled chip.
- **Don't** use a channel's ident colour to signal state, or a state colour to identify a channel.
- **Don't** add new hues for categories; a new channel brings its own ident colour from config or falls back to Unassigned Ident (#9aa1ad).
- **Don't** put light text on Distilled Yellow or Marble Gold.
- **Don't** use dashed outlines except for empty slots and empty states.
- **Don't** give panels, cards or tables drop shadows.
- **Don't** introduce a second text family for UI copy; monospace is for inline code only.
