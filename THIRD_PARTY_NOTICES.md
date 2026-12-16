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

## Application provenance and external dependencies

The maintainer confirms that the original private Sentinel scripts and the application code in this repository were developed by the maintainer with AI assistance, apart from the separately identified Orbitron material. This is a maintainer declaration and source/dependency review, not independent proof of originality.

The tracked source uses Python standard-library modules, repository-local modules, standard Web APIs, Cloudflare platform bindings, and Scriptable APIs. Tests use Python and Node.js standard libraries. No third-party pip or npm package is bundled or required by the application at runtime. Optional integrations require separately installed or hosted software: systemd, Linux utilities (including ip and dig), Sysstat, Docker, Prometheus/cAdvisor, Cloudflare Workers/KV/Durable Objects, Pushover and Scriptable. OpenSSL is used for the local HTTPS integration test; Wrangler is an optional deployment tool. These external products retain their own licenses and terms.

CI invokes actions/checkout@v4, actions/setup-python@v5 and actions/setup-node@v4. Their upstream LICENSE files at those refs were reviewed and are MIT; the actions are invoked externally, not redistributed in this repository. Their transitive dependencies and hosted runner images are not independently audited here. Major-version tags are movable; immutable action SHA pinning is a future supply-chain hardening improvement.

Orbitron outlines remain the identified bundled third-party material. No additional bundled third-party code was identified within this review's scope.
