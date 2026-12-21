# Vendored frontend files

Served by the web UI from this folder; never loaded from a CDN at runtime.

| File | Version | Source | SHA-256 |
|------|---------|--------|---------|
| `htmx.min.js` | htmx 2.0.4 | https://unpkg.com/htmx.org@2.0.4/dist/htmx.min.js | `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447` |
| `sse.js` | htmx-ext-sse 2.2.2 | https://unpkg.com/htmx-ext-sse@2.2.2/sse.js | `83eca6fa0611fe2b0bf1700b424b88b5eced38ef448ef9760a2ea08fbc875611` |
| `mermaid.min.js` | mermaid 12.4.1 | https://unpkg.com/mermaid@12.4.1/dist/mermaid.min.js | `9b5293fd4b93ee841010d1089147c585d2a29a7f9605070d2a0d8d3c32f90820` |

To update: download the new versions from the same URLs, update this table (`shasum -a 256 <file>`), and check the UI by hand.
