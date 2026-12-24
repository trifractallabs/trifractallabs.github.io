# OIRIA OS logo and boot storyboard

Final logo: **Variant B v2** (bold, watch-sized). Boot animation: **v3 fade-only** dev preview (the watch drives the same sequence in code, no GIF on device).

![OIRIA OS boot storyboard](./oiria-boot-storyboard-v3-fade.png)

## Files in this folder

- [`oiria-logo-b-v2.svg`](./oiria-logo-b-v2.svg) — final logo, vector (transparent background)
- [`oiria-logo-b-v2.png`](./oiria-logo-b-v2.png) — final logo, PNG (transparent background)
- [`oiria-boot-v3-fade.gif`](./oiria-boot-v3-fade.gif) — boot animation preview, 640x260, 33.33 fps
- [`oiria-boot-storyboard-v3-fade.png`](./oiria-boot-storyboard-v3-fade.png) — 6-phase storyboard
- [`boot-v3-timeline.json`](./boot-v3-timeline.json) — per-frame state for all 143 frames

## Logo

![OIRIA OS logo, Variant B v2](./oiria-logo-b-v2.png)

## Boot animation preview

![OIRIA OS boot animation](./oiria-boot-v3-fade.gif)

## Timing spec

Dev preview: `oiria-boot-v3-fade.gif` (640x260, Variant B v2 geometry). On the watch this is driven in code, not played as a GIF.

Display: 33.33 fps, 30 ms per frame (GIF delay = 3 cs). 143 frames total = 4.29 s, then loops.

Rules: no scaling, growing, popping or bounce anywhere. Every element stays at its final size. Reveals are linear alpha only; the slide is horizontal position only; the rails are a linear wipe at constant stroke width.

| Phase | Frames | Count | Time | What happens | Formula (f = frame index within phase) |
|---|---|---|---|---|---|
| 1 Fade in | 0–10 | 11 | 0.33 s | Trifractal logo centered, fades in | alpha = f/10 (0.0 → 1.0) |
| 2 Hold | 11–22 | 12 | 0.36 s | Centered logo at 100% | — |
| 3 Slide left | 23–34 | 12 | 0.36 s | Logo slides from center into the O slot | j = f+1; x = Cx_center + (Cx_O − Cx_center)·(1 − (1 − j/12)³) |
| 4 Rails wipe | 35–46 | 12 | 0.36 s | 3 left traces + top/bottom rails extend out from O | j = f+1; progress = j/12 (linear clip reveal) |
| 5 I R I A | 47–69 | 23 | 0.69 s | Letters fade in left to right, stagger 4 | letter k starts at 47 + 4k (k=0..3); alpha = (n+1)/11 for its n-th frame, 0..10 |
| 6 V# / OS | 70–80 | 11 | 0.33 s | V, small # and red OS fade in together | alpha = (f+1)/11 |
| 7 Hold | 81–125 | 45 | 1.35 s | Full OIRIA OS V# held | — |
| 8 Fade out | 126–136 | 11 | 0.33 s | Whole logo fades to #08080c | alpha = 1 − (f+1)/11 (ends at 0) |
| 8b Black gap | 137–142 | 6 | 0.18 s | Black before loop | — |

Phase 5 detail (11-frame fades, stagger 4):

| Letter | Frames | Alpha per frame |
|---|---|---|
| I (first) | 47–57 | 1/11, 2/11, … 11/11 |
| R | 51–61 | same |
| I (second) | 55–65 | same |
| A | 59–69 | same |

Integer-friendly version for firmware: store alpha as 0–255. Fade over 11 steps: alpha8 = round(255·step/11). Slide: precompute the 12 x positions once (or use a small lookup table).
