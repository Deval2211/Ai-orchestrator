---
version: "alpha"
name: AI Orchestrator Control Plane
description: Operator console for a local-first AI resource orchestrator.
colors:
  primary: "#191b1f"
  secondary: "#6b7080"
  tertiary: "#b3341a"
  neutral: "#f4f3ee"
  surface: "#ffffff"
  on-surface: "#191b1f"
  error: "#9c1f1f"
typography:
  headline-display:
    fontFamily: Iowan Old Style
    fontSize: 1.9rem
    fontWeight: 600
    lineHeight: 1.15
  headline-md:
    fontFamily: Iowan Old Style
    fontSize: 1.15rem
    fontWeight: 600
  body-md:
    fontFamily: ui-sans-serif, system-ui
    fontSize: 0.95rem
    fontWeight: 400
    lineHeight: 1.55
  label-md:
    fontFamily: ui-monospace, SFMono-Regular
    fontSize: 0.7rem
    fontWeight: 600
    letterSpacing: 0.06em
rounded:
  sm: 3px
  md: 6px
  lg: 10px
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 40px
components:
  button-primary:
    backgroundColor: "{colors.tertiary}"
    textColor: "#ffffff"
    rounded: "{rounded.md}"
    padding: 7px 14px
  panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.on-surface}"
    rounded: "{rounded.md}"
---

## Overview

A technical workbench for operators, not a marketing page. The tone is editorial
and utilitarian: dense but calm, like a well-set systems journal. Information is
the hero; decoration is absent. Every screen should answer "what is the state of
the system and what can I do next" above the fold.

The dashboard is served by one Python process (FastAPI + inline templates). There
is no Node build, no font CDN and no external JS dependency: interactivity is
vanilla JavaScript embedded in the page.

## Colors

- **Primary (#191b1f):** Ink for headings, body text and table content.
- **Secondary (#6b7080):** Muted metadata, table headers, hints and timestamps.
- **Tertiary (#b3341a):** Signal vermillion. The only interactive accent: primary
  buttons, active nav underline, focus rings and links.
- **Neutral (#f4f3ee):** Warm paper canvas behind panels.
- **Surface (#ffffff):** Panels, tables, dialogs and the sticky header.
- **Error (#9c1f1f):** Failed states and destructive actions only.

Semantic state colors (green success, amber warning, red failure, blue running)
are muted and always paired with a text label, never color alone.

A dark theme mirrors the same roles through CSS custom properties
(`[data-theme="dark"]`), toggled in the header and persisted in localStorage.

## Typography

- **Headlines:** Iowan Old Style / Palatino / Georgia serif, semibold. Page
  titles, panel titles and large stat numbers.
- **Body:** system sans at 15px for prose, forms and long values.
- **Labels:** monospace uppercase with generous tracking for table headers,
  field labels, nav links, badges and timestamps. Monospace is the technical
  voice: IDs, event types, paths and counts.

Three roles, no more. Never load a webfont for this app; local stacks only.

## Layout

Fluid single column capped at 1220px, 24px page padding, 20px vertical rhythm
between panels. Forms use an auto-fit grid with a 220px minimum. Tables scroll
horizontally rather than wrapping IDs. Toolbars sit directly above the content
they filter. Modals (`<dialog>`) hold creation forms so the page itself stays a
readable status board.

## Elevation & Depth

Flat. Depth comes from hairline borders (`1px solid`), tonal surfaces
(paper canvas vs white panel), and spacing. No drop shadows, no glows, no blur
glass. Dialogs use a dimmed backdrop; that is the only overlay.

## Shapes

Consistent small radii: 3px for inputs, badges and code; 6px for panels, buttons
and tables; 10px for dialogs. No pill-shaped badges and no 24px bubbly cards.

## Components

- **Buttons:** solid vermillion for the primary action, bordered surface for
  secondary, outlined red for destructive. Sentence case, concrete verbs
  ("Plan & run", "Save settings", "Run health check").
- **Badges:** rectangular, monospace, uppercase, soft background per state.
- **Tables:** hairline row separators, monospace headers, hover tint; the first
  column is a link to the record.
- **Forms:** mono uppercase labels above the control, hint text below; native
  validation; submit buttons enter a "Working…" state.
- **Event stream:** monospace list, left border colored by severity, newest at
  the bottom with optional auto-scroll, pause and type filter.

## Do's and Don'ts

- Do put the live tool or current state above the fold.
- Do label every action by its exact outcome.
- Do keep one accent color for interaction and reserve red for failure.
- Don't use purple/indigo gradients, gradient text, glow shadows or blur orbs.
- Don't use emoji in headings, buttons or badges.
- Don't use decorative pulsing dots, fake social proof or 01/02/03 filler cards.
- Don't mix radius scales or font families on one screen.
- Don't hide destructive actions behind vague labels; confirm them explicitly.
