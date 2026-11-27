# Motion recipe review and sources

- **UI UX Pro Max** ([repo](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill),
  [MIT license](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/main/LICENSE)).
  Reviewed the installed motion CSV. Short ease-out reveals and restrained movement
  inform the pop and lower-third timing. Converted those ideas into original Studio
  settings in seconds, rounded to frames at the edit rate. No GSAP snippets, assets,
  or hover and scroll behavior were copied into Studio.
- **Design Motion Principles** ([skill](https://github.com/kylezantos/design-motion-principles/blob/main/skills/design-motion-principles/SKILL.md),
  [MIT license](https://github.com/kylezantos/design-motion-principles/blob/main/LICENSE)).
  Its context-dependent timing approach informs the intake review. Studio warns when
  animations consume a text layer's whole visible window. The check measures whether
  a settled hold exists. It does not set a universal 20-frame limit.
- **Studio originals.** The title slam, incoming whip and one-word-per-beat recipe use
  existing Studio effects and layers. The settings are original combinations. The
  lower third uses a dark backing. The whip is applied to the incoming shot only.

The demo uses procedural picture and synthesized audio. Review it and also test on
your footage, especially the title contrast, motion into the whip, and the rhythm of
word changes against speech.


## Wave 2 stroke-font data (2026-11-18)

`fonts/hershey/{sans,script,serif}.jhf` are unmodified copies of `futural.jhf`,
`scripts.jhf` and `rowmans.jhf` from
https://github.com/kamalmostafa/hershey-fonts/tree/master/hershey-fonts .
These are glyph coordinate data, not that repository's GPL C library or application code.
The parser and compositor in Studio are original code.

The original distribution permits use for any purpose, commercial or otherwise, with
acknowledgements carried alongside the data and a prohibition on conversion into the
U.S. NTIS distribution format. Keep the complete `fonts/hershey/NOTICE.txt` (upstream
`hershey.txt`) and `ORIGIN.txt` (upstream `hershey-fonts.notes`). The acknowledgements credit
Dr. A. V. Hershey at the U.S. National Bureau of Standards and James Hurt / Cognition, Inc.
Do not describe the complete bundle as unrestricted public domain. No Apple fonts are
bundled or needed by the moves2 example. Its other fonts are the existing OFL Studio fonts.
Its sound is synthesized locally by Studio; its footage is the owner's existing source.

Original notices:
https://github.com/kamalmostafa/hershey-fonts/blob/master/hershey-fonts/hershey.txt
https://github.com/kamalmostafa/hershey-fonts/blob/master/hershey-fonts.notes

- `sans.jhf` SHA-256: `4958a1d06ea04709feb530deaab53d1efa1285d0d3e92a4a3edd74d279871ced`

- `script.jhf` SHA-256: `6b391b2ea3a0771cf18caff0ed111db3d05681fa586d423a740cc0b2b155a873`

- `serif.jhf` SHA-256: `8718fb129c0f6bce89c84fe41bc467e39534d215a6f7c3220cc5789a8a7d8618`
