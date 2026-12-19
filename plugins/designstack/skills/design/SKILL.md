---
name: design
description: designstack's entry point. Routes a design task to the right designstack skill (logo, app-icons) or does it directly, keeping every asset exported from the one SVG master in the repo. Use for any design work on an app or site (logo, icons, favicons, brand assets), or when the user says /designstack:design.
---

# Design

## Route

| The task | Use |
|---|---|
| A logo, brand mark or wordmark, new or changed | `designstack:logo` |
| App icons, favicons, Top Shelf images, or an Xcode or App Store Connect icon error | `designstack:app-icons` |
| Anything else | do it directly, exporting from `design/logo.svg` when the asset uses the mark |

A task can need more than one, e.g. a new logo and then its icons: run them in that order.
