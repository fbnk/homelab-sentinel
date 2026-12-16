# Third-party notices

Homelab Sentinel application code is licensed under the MIT License (see LICENSE), except for separately identified third-party material.

## Embedded wordmark outlines

The standalone Scriptable widget contains derived glyph outlines in WORDMARK_GLYPHS and their coordinate scale WORDMARK_UNITS, originating from Orbitron Bold (weight 700). This material remains licensed under the SIL Open Font License 1.1, not MIT. The original copyright and complete OFL text are retained in the widget and in [licenses/OFL-Orbitron.txt](licenses/OFL-Orbitron.txt).

- Upstream: https://github.com/googlefonts/orbitron-vf
- Source path: fonts/ttf/Orbitron-Bold.ttf
- Source Git blob: 8bb4383b73d0d105383ecd1f1a0b42617107c2e7
- Upstream license Git blob: 91ede459e18c22d3f2ba7c27d925b49cc945abe4
- Copyright: The Orbitron Project Authors (2018).
- Transformation: selected identifier glyphs converted to vector drawing commands for the standalone widget. No font file is distributed or downloaded at runtime. The original font name is used only to identify provenance, not as the name of a redistributed modified font.

The rest of the widget's application logic is MIT-licensed. When redistributing the embedded outline data, retain its OFL notice and conditions. See https://openfontlicense.org/ for the OFL and FAQ.

This notice identifies the currently known bundled third-party material; the full provenance/dependency audit is a separate release gate.
