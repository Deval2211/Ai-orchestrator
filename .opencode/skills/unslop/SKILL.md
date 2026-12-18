---
name: unslop
description: Strip generic AI slop from writing, UI and diffs before shipping. Imported from unslopskill.com; visual source of truth is DESIGN.md.
---

# Unslop Skill

Run a two-pass audit before returning final output: (1) name the slop patterns
you found, (2) rewrite cleanly while preserving every fact and requirement.

## 1. Writing guardrails

- Banned cliché words: delve, tapestry, testament, game-changer, unlock the power,
  effortless, seamless, revolutionize, supercharge, elevate, leverage, empower,
  pivotal, paramount, realm, multifaceted, vibrant, embark on a journey.
- Banned structural tropes: "It's not just X, it's Y", "Whether you're a ... or a ...",
  "In today's fast-paced digital world", "Let's dive in", "What nobody tells you",
  "In conclusion".
- Delete throat-clearing: "It is worth noting that", "Needless to say",
  "At the end of the day", sentence-leading filler adverbs ("Crucially,", "Undoubtedly,").
- Keep em-dashes to at most one per 200 words. Vary sentence length.
- Replace hedges ("essentially", "ultimately", "arguably", "robust", "cutting-edge")
  with concrete numbers, verbs or direct claims.

## 2. Frontend and UI guardrails

- Read `DESIGN.md` at the repository root before changing any UI. It defines the
  palette, type roles, radii and component rules.
- No default AI palettes: no purple/indigo/violet gradients, no gradient headline
  text, no neon glow shadows, no ambient blur blobs.
- No decorative glass or motion: opaque surfaces with 1px hairline borders; no
  blanket backdrop-blur; never animate decorative status dots.
- Intentional typography: no default Inter/Roboto. This project pairs a serif
  display face, system sans body and monospace for technical metadata.
- No template filler: no meaningless 01/02/03 cards, symmetric emoji feature
  grids, or "Trusted by 10,000+ teams" banners.
- Actionable copy: label buttons by exact outcome ("Scan text", "Save settings")
  instead of "Get Started" or "Learn More".
- Interactive, not decorative: prefer real controls (filters, live refresh,
  dialogs, copy buttons, stream controls) over hero padding and ornament.
- Before finalizing a page, inspect layout density at 1440px and 390px and remove
  at least one unnecessary decorative element.

## 3. Code and diff guardrails

- No redundant comments that narrate obvious lines. Comment only non-obvious
  invariants or edge cases.
- No speculative abstractions: no factories, wrappers or unused config flags for
  single-use code.
- Precise diffs: touch only files and functions the task requires; do not
  reformat unrelated code.
- Escape untrusted values in HTML; never persist raw credentials.

## Verification checklist

- [ ] Zero banned clichés or decorative emoji in headings and CTAs.
- [ ] Every claim is concrete and traceable to the code or the user's facts.
- [ ] UI matches DESIGN.md tokens and stays usable at 1440px and 390px.
- [ ] Output matches the requested voice and scope without filler.
