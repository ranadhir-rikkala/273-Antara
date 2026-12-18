# Drill-down architecture diagram tools: D2, Mermaid, draw.io, Excalidraw, tldraw

Research date: 2026-11-17. Use case: a student team shows a small distributed system (k3s on a Mac via Colima, Temporal workers, Postgres + pgvector, Ollama, SigNoz; about 25 components, 3 nesting levels) to beginners in a class demo. A viewer should be able to click a box and "go inside" it. The demo must work offline, and the source should live in git.

Version and license data below was pulled live from the GitHub API on 2026-11-17 (`gh api repos/<repo>/releases`).

| Tool | Latest version (date) | License |
| --- | --- | --- |
| D2 | v0.9.0 (2026-09-07); v0.8.2 (2026-08-28); v0.7.1 (2025-08-19) | MPL-2.0 |
| Mermaid | mermaid@12.3.0 (2026-11-03); mermaid-cli 12.2.0 (2026-11-02) | MIT |
| draw.io desktop | v32.7.4 (2026-11-17); v32.6.10 (2026-11-04) | GPL-3.0 (app) |
| Excalidraw | v0.18.1 (2026-04-21); v0.18.0 (2025-03-11) | MIT |
| tldraw SDK | v5.6.1 (2026-11-16); v5.6.0 (2026-10-28) | Proprietary "tldraw license" (source available) |

Sources for the table: [d2 releases](https://github.com/terrastruct/d2/releases), [mermaid releases](https://github.com/mermaid-js/mermaid/releases), [mermaid-cli releases](https://github.com/mermaid-js/mermaid-cli/releases), [drawio-desktop releases](https://github.com/jgraph/drawio-desktop/releases), [excalidraw releases](https://github.com/excalidraw/excalidraw/releases), [tldraw releases](https://github.com/tldraw/tldraw/releases). All five repos had commits within the last ~5 weeks: d2 last pushed 2026-10-11, the others 2026-11-16 to 2026-11-18.

## How is drill-down achieved in each tool, and how smooth is it for a viewer?

### Takeaway
Only **D2** (layers plus `link: layers.x`, with an auto-generated clickable breadcrumb) and **draw.io** (multiple pages plus "Edit Link" to a page) have first-class "click a box, go inside, click back" navigation. **Mermaid** has no native drill-down. Its `click` directive opens a URL or calls JS, but only with `securityLevel: 'loose'`. Its new `@{ view: collapsed }` subgraph metadata is static, not clickable. **Excalidraw** has element-to-element links within one canvas, which pan or zoom to the target. **tldraw** has only programmatic deep links in its SDK.

### Cited Findings

**D2 (Terrastruct)**
- D2 has three composition keywords that each declare a new "board": `layers` (does not inherit, each is a new base), `scenarios` (inherits from the base layer), `steps` (inherits from the previous step). — [D2 Composition](https://d2lang.com/tour/composition)
- A Layer represents "a layer of abstraction" and "starts off as a blank board, since you're representing different objects at every level of abstraction". This maps directly to "inside this box". — [D2 Layers](https://d2lang.com/tour/layers)
- Internal links: `link` can "jump to other boards". Example syntax from the docs source: `a.link: layers."2012.06"` with `layers: { "2012.06": { hello } }` (quote names that contain a `.`; the plain form is `x.link: layers.x`). — [D2 Linking between boards (docs source)](https://github.com/terrastruct/d2-docs/blob/master/docs/tour/linking.md)
- In `link` values, `_` refers to the *parent board*, not the parent container, so a child layer can link back up. — [D2 Linking](https://d2lang.com/tour/linking)
- Backlinks: "the navigation bar at the top is clickable. You can easily return to the root or any ancestor page by clicking on the text." This is an auto-generated breadcrumb. — [D2 Linking](https://d2lang.com/tour/linking)
- The official docs demonstrate layers by embedding a generated **PDF** that the reader clicks through ("Try clicking on the objects"). — [D2 Layers docs source](https://github.com/terrastruct/d2-docs/blob/master/docs/tour/layers.md)
- v0.7.0 (2025-05-02) added `suspend`/`unsuspend` and fixed spread-imported scenarios and steps inheriting correctly. v0.7.1 (2025-08-19) added primary-value labels on scenario and step boards. v0.6.9 (2025-02-05) purged links that point to a board's own scope. — [D2 releases](https://github.com/terrastruct/d2/releases)

**draw.io / diagrams.net**
- Page links: right-click a shape, choose **Edit Link**, select the target page from the list, then click **Apply**. Renaming a page updates the link names. — [draw.io blog: multiple page diagrams](https://www.drawio.com/blog/multiple-page-diagrams.html)
- Raw link format for a page is `data:page/id,<pageId>` (example `data:page/id,ttOyNaaBSf6ha2BtVIuw`). Custom actions use `data:action/json,{...}` with an "open" entry. The page ID is the first entry in Edit Data on the canvas (right-click the canvas, choose Edit Data). — [draw.io custom link actions blog](https://www.drawio.com/blog/custom-link-actions/); [supported URL parameters](https://www.drawio.com/docs/reference/supported-url-parameters/)
- Custom links: Edit Link (right-click, or Alt+Shift+L), then the **Action** radio button, then **Insert**. "Edit Text" exposes the raw JSON. Cell IDs come from Edit Data (Ctrl/Cmd+M). — [draw.io custom links FAQ](https://www.drawio.com/doc/faq/custom-links)
- Custom links work "in the editor, presentation mode, and the lightbox viewer". — [draw.io multiple page diagrams](https://www.drawio.com/blog/multiple-page-diagrams.html)
- draw.io also has **interactive layers** (viewers can toggle layers on or off in the viewer), an alternative to separate pages. — [draw.io blog: interactive diagram layers](https://www.drawio.com/blog/interactive-diagram-layers.html)
- One user reports that `data:page/id` links do not work inside *tooltips*. — [drawio Google Group](https://groups.google.com/g/drawio/c/xJWPPfWSdBc)

**Mermaid**
- `click nodeId callback`, `click nodeId call callback()`, `click nodeId href "url" _blank|_self|_parent|_top`, and optional tooltip text. "This functionality is disabled when using `securityLevel='strict'` and enabled when using `securityLevel='loose'`." — [Mermaid flowchart docs](https://mermaid.js.org/syntax/flowchart.html)
- The default `securityLevel` is `strict`, which "disables click functionality". — [Mermaid securityLevel schema](https://mermaid.js.org/config/schema-docs/config-properties-securitylevel.html)
- Subgraphs: `subgraph id [Title] ... end`, with `direction TB` inside. Direction is ignored if any node inside is linked to the outside. — [Mermaid flowchart docs](https://mermaid.js.org/syntax/flowchart.html)
- **Collapsible subgraphs (v11.17.0+)**: `one@{ view: collapsed }` draws the subgraph as one node. Edges crossing the boundary are redirected to it, internal edges are dropped, and nested collapses resolve to the outermost collapsed ancestor. This is a *render-time* setting in the source, not a click toggle. — [Mermaid flowchart.md source](https://github.com/mermaid-js/mermaid/blob/develop/packages/mermaid/src/docs/syntax/flowchart.md)
- Click-to-expand or collapse is still a feature request (issue #5508). PR #7700, "add @mermaid-js/mermaid-interactive diagrams package", was **closed without merging** (checked via the GitHub API on 2026-11-17). — [mermaid issue #5508 mirror](https://git.tdem.in/mermaid-js/mermaid/issues/5508); [PR #7700](https://github.com/mermaid-js/mermaid/pull/7700)
- Security context: loose mode and click directives have produced XSS reports. Dify fixed CVE-2026-21866 by switching from `loose` to `strict`. GitLab's sandboxed Mermaid blocked links for years. — [Snyk Labs: exploiting diagram renderers](https://labs.snyk.io/resources/exploiting-diagram-renderers/); [GitLab issue 353389](https://gitlab.com/gitlab-org/gitlab/-/issues/353389)

**Excalidraw**
- "Element linking" (PR #8812, "in canvas links between shapes", merged 2024-11-26) shipped in v0.18.0 (2025-03-11). A shape's link can point to another element or group in the same scene, so clicking it navigates the canvas there. Host apps can override link generation and handle it in `onLinkOpen`. — [excalidraw v0.18.0 release](https://github.com/excalidraw/excalidraw/releases/tag/v0.18.0); [PR #8812](https://github.com/excalidraw/excalidraw/pull/8812)
- v0.18.0 also improved frames: "Add action to wrap selected items in a frame" (#9005), box-select a frame and its children (#9031). — [excalidraw v0.18.0 release](https://github.com/excalidraw/excalidraw/releases/tag/v0.18.0)
- Tip for viewers: switch to View mode (right-click empty canvas) so that clicking a linked object follows the link instead of moving it. — [The Data School: Navigating in Excalidraw](https://www.thedataschool.co.uk/stefan-ladwig/navigating-in-excalidraw)
- In the Obsidian Excalidraw plugin, element and frame links use block-reference syntax such as `[[file#^group=elementID]]` and `[[my-drawing#^frame=FrameName]]` (third-party). — [obsidian-excalidraw-plugin](https://github.com/zsviczian/obsidian-excalidraw-plugin/); [Excalink plugin](https://community.obsidian.md/plugins/excalink)

**tldraw**
- Deep links: `editor.createDeepLink()` and `editor.navigateToDeepLink()` open the editor at a shape, a viewport or a page. Enable with `options={{ deepLinks: true }}`. — [tldraw deep links](https://tldraw.dev/sdk-features/deep-links)
- Shape `meta` is free-form: "Tldraw stores and syncs this data but doesn't use it itself". There is no built-in click-a-shape-to-go-to-a-frame behaviour. — [tldraw shapes docs](https://tldraw.dev/docs/shapes)
- A "Slideshow (fixed camera)" example exists in the SDK examples. It is code you write, not an app feature. — [tldraw slideshow example](https://tldraw.dev/examples/slideshow)

### Inferences
- Smoothest viewer experience for "go inside": D2 (exported PDF or SVG, one click into a child board, breadcrumb back) and the draw.io lightbox or HTML viewer (click goes to the page, with page tabs and arrows). Both need no code.
- Mermaid can imitate drill-down only by writing one diagram per level and using `click X href "level2.html"` in a custom HTML page with `securityLevel: 'loose'`. This works in a self-made HTML page, but not on GitHub-rendered Markdown, where clicks appear to be off.
- Excalidraw and tldraw suit a "zoomable whiteboard" style (one big canvas, frames per subsystem, links pan to them), not true nested boards.

### Gaps
- No official confirmation of GitHub.com's exact Mermaid `securityLevel`. The inference that clicks are disabled rests on the strict default plus GitLab's sandbox history.
- Whether the D2 animated single SVG (`--animate-interval`) keeps clickable internal links is not documented.
- No official Excalidraw docs page describes the element-link UI (menu path). The evidence comes from the release notes and the PR.

## Can it be exported as a single self-contained offline interactive HTML file and/or a multi-page PDF with clickable links? (exact commands)

### Takeaway
**D2**: yes for a multi-page PDF with clickable board links (`d2 arch.d2 arch.pdf`). The default multi-board SVG export writes one SVG per board into directories with rewritten links. There is no official HTML export, and the single animated SVG auto-plays rather than navigating. **draw.io**: HTML export is *not* self-contained (it loads the viewer JS from the draw.io server and needs internet). Clickable page links in PDF are unconfirmed or historically unsupported. The `.drawio` file opened in the desktop app (or the desktop lightbox) is the reliable offline route. **Mermaid**: SVG, PNG or PDF via `mmdc`. Links only survive in an HTML page you write with loose mode. **Excalidraw**: PNG, SVG, `.excalidraw` JSON and a readonly share link. No multi-page PDF.

### Cited Findings

**D2**
- Formats: SVG (default), PNG, PDF, PPTX, GIF, ASCII/txt (beta). The output format follows the output file extension: `d2 in.d2 out.pdf`. `--stdout-format svg|png|pdf|pptx|gif|ascii|txt` sets the stdout format. — [D2 Exports](https://d2lang.com/tour/exports)
- Multi-board export behaviour: **Multiple SVGs (default)**, where each board is its own SVG in directories and internal links are rewritten to point to those files. **Single animated SVG** via `--animate-interval=1200` (for a few steps or scenarios). **Animated GIF**. **PDF**, where "each board becomes a page" and objects link to those pages, which the docs call the format most suitable for layers. **PPTX** (also works in Google Slides). — [D2 composition export formats](https://d2lang.com/tour/composition-formats)
- PDF "places PNG renders on pages. Links remain clickable, but `animate` does not appear". — [D2 Exports](https://d2lang.com/tour/exports)
- v0.9.0 (2026-09-07): "render PNG, GIF, PDF, and PPTX with the built-in renderer". Earlier (v0.8.2) PNG export prompted for a Chromium download through the CLI. — [D2 v0.9.0 release](https://github.com/terrastruct/d2/releases/tag/v0.9.0); [D2 releases](https://github.com/terrastruct/d2/releases)
- Man page (v0.9.0) flags: `--animate-interval` ("multiple boards are packaged as 1 SVG which transitions through each board at the interval... Can only be used with SVG or GIF exports"); `--target` ("Target board to render... `--target='layers.x.*'` to render layer 'x' with all of its children"); `-w, --watch` ("Watch for changes to input and live reload", with `--host` and `--browser`); `-l, --layout`; `-t, --theme`; `-s, --sketch`. — [D2 man page source](https://github.com/terrastruct/d2/blob/master/ci/release/template/man/d2.1)
- v0.6.9 (2025-02-05) added `--no-xml-tag` "for direct HTML embedding" of the SVG. — [D2 releases](https://github.com/terrastruct/d2/releases)

**draw.io**
- HTML export: **File > Export as > HTML**. Options: include a copy of the diagram, link target, Dark, Zoom/Fit, **All Pages** (viewers can step through pages), **Lightbox**, and Advanced Layers/Tags toggles, Link Icons and Tooltip Icons. It is **not self-contained**: the diagram is rendered "by calling a JavaScript hosted on the draw.io server" and you "need a working internet connection". — [draw.io: export to HTML](https://www.drawio.com/doc/faq/export-to-html)
- PDF export: **File > Export As > PDF**. Options: All Pages, Crop, and "Include a copy of my diagram". The last is not available in the desktop app without an export server. The page says nothing about clickable links. — [draw.io: export to PDF](https://www.drawio.com/docs/manual/export/export-to-pdf/)
- On links in PDF, sources conflict or are old: a 2019 community answer says the built-in PDF export does not support links. The draw.io format comparison says PDF loses interactivity (links, layers, tooltips). No 2025-2026 confirmation was found either way. — [Atlassian community thread (2019)](https://community.atlassian.com/t5/Marketplace-Apps-Integrations/PDF-Export-with-multiple-tabs-and-links/qaq-p/1106135); [draw.io: export diagram](https://www.drawio.com/docs/manual/export/export-diagram/)
- Desktop CLI: `drawio --export --format pdf --all-pages -o out.pdf diagram.drawio`. `-a` exports all pages, `-p` one page, `-g` a page range (options added in v10.7.5). — [linuxcommandlibrary: drawio](https://linuxcommandlibrary.com/man/drawio); [drawio-desktop v10.7.5 notes](https://newreleases.io/project/github/jgraph/drawio-desktop/release/v10.7.5)
- Multi-page PDF from the browser editor: File > Print, then the browser's print-to-PDF. — [draw.io multiple page diagrams](https://www.drawio.com/blog/multiple-page-diagrams.html)

**Mermaid**
- Interaction exists only in a live JS render with `securityLevel: 'loose'`. A static SVG or PDF from the CLI has no JS callbacks. (`href` links may survive as SVG anchors. This was not verified.) — [Mermaid flowchart docs](https://mermaid.js.org/syntax/flowchart.html)
- mermaid-cli (`mmdc`) is at 12.2.0 (2026-11-02). — [mermaid-cli releases](https://github.com/mermaid-js/mermaid-cli/releases)

**Excalidraw**
- "Export to PNG, SVG & clipboard", "export drawings as an `.excalidraw` json file", "PWA support (works offline)", "Shareable links (export to a readonly link)", "End-to-end encryption". — [Excalidraw README](https://github.com/excalidraw/excalidraw)
- v0.18.0: font subsetting for SVG export, and the SVG export payload moved to `<metadata>`. — [excalidraw v0.18.0](https://github.com/excalidraw/excalidraw/releases/tag/v0.18.0)

**tldraw**
- The SDK has an image-export docs page (PNG/SVG). Details were not verified in this pass. — [tldraw shapes docs sidebar](https://tldraw.dev/docs/shapes)

### Inferences
- The best "one file, offline, clickable" artefact is a **D2-generated multi-page PDF**: each layer is a page, boxes link to the child page, and the breadcrumb links back. It opens in Preview or Chrome on the Mac with no network.
- For an HTML experience with D2, the default multi-SVG output (a folder of SVGs with rewritten links) can be opened offline in a browser. It is a folder, not one file.
- The draw.io offline HTML route is broken by design (CDN viewer). For offline presenting, open the `.drawio` file in **draw.io desktop** and use lightbox or presentation mode.
- A custom single HTML file could inline several Mermaid- or D2-rendered SVGs and wire up the clicks with a few lines of JS. That works for any of these tools.

### Gaps
- Whether draw.io desktop v32.x PDF export (GUI or CLI) keeps page links clickable. This needs a 2-minute local test.
- Whether D2 PPTX export keeps internal links as slide hyperlinks (not stated in the docs).
- Exact `mmdc` flags for PDF (`-o out.pdf`, `--pdfFit`) were not re-verified this session.

## Cost and licensing (2025-2026)

### Takeaway
D2, Mermaid, Excalidraw and draw.io desktop are free. The big 2026 change is that **D2's TALA layout engine became open source and bundled in v0.9.0 (2026-09-07)**: no license key, no watermark. tldraw is the only one with restrictive licensing: production use needs a license key, and the hobby license is discretionary and carries a watermark.

### Cited Findings
- D2 is licensed MPL-2.0 (GitHub API). — [terrastruct/d2](https://github.com/terrastruct/d2)
- D2 v0.9.0: "TALA is now open source and bundled with D2, including the JavaScript/WASM package. Select it with `d2 --layout=tala`, `D2_LAYOUT=tala`, or `vars.d2-config.layout-engine: tala`. No separate plugin installation or license key is required." The installer now rejects the obsolete `--tala` flag. — [D2 v0.9.0 release](https://github.com/terrastruct/d2/releases/tag/v0.9.0)
- The D2 README now lists three bundled engines: Dagro (the default, a native Go port of Dagre), elk-go (a Go port of ELK), and TALA ("designed specifically for software architecture diagrams"). — [D2 README](https://github.com/terrastruct/d2)
- The old `terrastruct.com/tala/` pricing page now 301-redirects to d2lang.com, consistent with TALA no longer being sold separately. — fetched 2026-11-17, [terrastruct.com/tala](https://terrastruct.com/tala/)
- Mermaid and mermaid-cli are MIT. — [mermaid-js/mermaid](https://github.com/mermaid-js/mermaid)
- draw.io desktop is GPL-3.0, and you can use it for any purpose. — [drawio-desktop README](https://github.com/jgraph/drawio-desktop)
- Excalidraw is MIT. The paid Excalidraw+ is referenced in the code ("Export scene to e+"), but its pricing was not checked. — [excalidraw v0.18.0](https://github.com/excalidraw/excalidraw/releases/tag/v0.18.0)
- tldraw SDK: "only in development" by default. Production needs a trial (100 days, pings tldraw servers with a key hash), commercial (pricing via sales) or hobby license (non-commercial, discretionary, requires a "made with tldraw" watermark). Not open source. — [tldraw license](https://tldraw.dev/community/license)

### Inferences
- A class demo built from local files only (D2 or draw.io) costs $0. Older articles describing TALA as a paid engine (~2023-2025) are now outdated.

### Gaps
- Current pricing for D2 Studio (Terrastruct's hosted editor), Excalidraw+ and tldraw commercial was not verified. None is needed for this use case.

## Fully offline / self-hosted with no data sent externally?

### Takeaway
All four main options can run fully offline. The D2 CLI is a local binary, and since v0.9.0 it no longer needs a Chromium download for PNG, PDF or PPTX. draw.io desktop is explicitly isolated (disable update checks). The Mermaid CLI runs locally. Excalidraw is a PWA and has an official Docker client image, but collaboration still points at the hosted server unless you run the community stack.

### Cited Findings
- draw.io desktop "is designed to be completely isolated from the Internet, apart from the update process". "No diagram data is ever sent externally". The CSP blocks remote JS. External images or fonts referenced in a diagram are fetched. Disable updates with `DRAWIO_DISABLE_UPDATE=true` or `--disable-update`. — [drawio-desktop README](https://github.com/jgraph/drawio-desktop)
- D2 v0.9.0 renders PNG, GIF, PDF and PPTX with a built-in renderer. Before that, v0.8.2 prompted to download Chromium for PNG. — [D2 releases](https://github.com/terrastruct/d2/releases)
- Excalidraw: "PWA support (works offline)". — [Excalidraw README](https://github.com/excalidraw/excalidraw)
- Official client image: `docker run -p 5000:80 excalidraw/excalidraw:latest`. Self-hosting doesn't support sharing or collaboration. One guide says the image hard-codes the collaboration URL to `oss-collab.excalidraw.com`. The community `excalidraw-docker` stack bundles the client, collab and storage servers for no-internet use. — [Excalidraw development docs](https://docs.excalidraw.com/docs/introduction/development); [Sliplane guide (2026)](https://sliplane.io/blog/self-hosting-excalidraw-the-easy-way); [abdulaziz-git/excalidraw-docker](https://github.com/abdulaziz-git/excalidraw-docker)
- The draw.io HTML export requires internet (the viewer JS comes from the draw.io server). — [draw.io export to HTML](https://www.drawio.com/doc/faq/export-to-html)
- tldraw license keys are validated client-side and work offline. The trial license pings servers with a key hash. — [tldraw license](https://tldraw.dev/community/license)

### Inferences
- This fits the project's "nothing leaves the network" story. The D2 CLI or draw.io desktop keep the diagram tooling consistent with the sovereignty theme. Avoid play.d2lang.com, mermaid.live and excalidraw.com for any sensitive content (common sense, not sourced).

### Gaps
- Whether `mmdc` downloads Puppeteer's Chromium at install time (likely, since it uses Puppeteer) was not re-verified this session.

## Diagrams-as-code suitability (git, CI, diffs)

### Takeaway
D2 and Mermaid are true text DSLs: small diffs, easy to render in CI. D2 adds multi-board composition and imports, which suit 3-level drill-down. draw.io stores XML (`.drawio`, which is diffable but noisy, often compressed) and has a CLI export for CI. Excalidraw and tldraw store JSON scenes with coordinates, so diffs are poor and there is no hand-authoring.

### Cited Findings
- D2: input is a `.d2` text file. The CLI renders by output extension. `--watch` live reloads in the browser. `--target` renders specific boards. Imports and `suspend`/`unsuspend` (v0.7.0) support reuse across files. — [D2 man page](https://github.com/terrastruct/d2/blob/master/ci/release/template/man/d2.1); [D2 releases](https://github.com/terrastruct/d2/releases)
- D2 v0.7.1: "autoformatter preserves board order" (`d2 fmt`). — [D2 releases](https://github.com/terrastruct/d2/releases)
- Mermaid flowcharts are plain text and render natively in GitHub and GitLab Markdown, but interaction is off there (see above). — [Mermaid flowchart docs](https://mermaid.js.org/syntax/flowchart.html)
- draw.io CLI export enables CI: `drawio --export --format pdf --all-pages -o out.pdf diagram.drawio`. — [linuxcommandlibrary: drawio](https://linuxcommandlibrary.com/man/drawio)
- Excalidraw's "open format" is `.excalidraw` JSON. The SVG export embeds the scene payload in `<metadata>`. — [Excalidraw README](https://github.com/excalidraw/excalidraw); [v0.18.0](https://github.com/excalidraw/excalidraw/releases/tag/v0.18.0)

### Inferences
- A CI job (GitHub Actions, which is item 6 on the project's to-do list) could run `d2 docs/arch.d2 docs/arch.pdf` and `d2 docs/arch.d2 docs/arch/` on every push. It is one static binary, with no Chromium since v0.9.0.
- The draw.io desktop CLI in CI needs Electron and a headless X server (xvfb) on Linux. This is common knowledge, not verified this session.

### Gaps
- No 2025-2026 head-to-head comparison article was found or fetched. This section is based on primary docs.

## Learning curve and effort for ~25 components, 3 nesting levels

### Takeaway
D2: low to moderate. Syntax like `a -> b`, containers with `{}`, and `layers` with `link` can be learned in about an hour from the tour. Three levels means about 1 root board, ~5 layer boards and a few sub-layers. draw.io: the lowest barrier (GUI, drag and drop), but manual layout, page IDs for links, and noisy git diffs. Mermaid: easy syntax, but drill-down must be hand-built. Excalidraw: easy and attractive hand-drawn style, but every link and layout is manual.

### Cited Findings
- Each D2 Layer is a blank board, a fit for "different objects at every level of abstraction". `_` links back to the parent board, and the breadcrumb is automatic. — [D2 Layers](https://d2lang.com/tour/layers); [D2 Linking](https://d2lang.com/tour/linking)
- D2 TALA (now free) is "designed specifically for software architecture diagrams". Dagre and ELK are the free defaults. — [D2 README](https://github.com/terrastruct/d2)
- In draw.io, linking a shape to a page is a 3-step dialog (right-click, Edit Link, pick page, Apply). — [draw.io blog](https://www.drawio.com/blog/multiple-page-diagrams.html)
- Mermaid subgraph direction is ignored when inner nodes link outside, a common layout frustration. — [Mermaid flowchart docs](https://mermaid.js.org/syntax/flowchart.html)

### Inferences
- Rough effort estimate (my inference, not sourced): D2, ~3-5 hours for a first full 3-level version of ~25 components, plus quick iteration afterwards. draw.io, ~4-6 hours (manual layout on ~6-8 pages), with slower edits later. Mermaid plus a custom HTML drill-down wrapper, ~5-8 hours. Excalidraw, ~4-6 hours for one big canvas with frames and element links.
- Suggested D2 structure for this project: root board (User → API x2 → Temporal → workers → Postgres/pgvector, Ollama gateway, SigNoz), with `layers.k3s` (two nodes, taints, 34 pods), `layers.temporal` (task queues, workflows, KEDA), `layers.rag` (ingest → embed → pgvector), and `layers.observability` (OTel collectors → SigNoz). A third level sits under these (e.g. `layers.temporal.layers.agent_workflow`). Use `steps` for a request walkthrough or chaos scenario. Export the PDF for the presentation and the SVG folder for the repo.

### Gaps
- No measured student-learning-time data found for any tool.

## Current maintenance activity

### Takeaway
All are actively maintained as of November 2026. Mermaid, draw.io and tldraw ship several releases a month. D2 ships fewer releases, but v0.9.0 (Sept 2026) was a major one. Excalidraw's npm package releases rarely (v0.18.1, Apr 2026), but the repo is pushed daily.

### Cited Findings
- D2: v0.9.0 2026-09-07, v0.8.2 2026-08-28, v0.7.1 2025-08-19, v0.7.0 2025-05-02. Repo last pushed 2026-10-11. About 25.9k stars. — [GitHub API: terrastruct/d2](https://github.com/terrastruct/d2/releases)
- Mermaid: mermaid@12.3.0 2026-11-03, layout-elk@1.0.2. mermaid-cli 12.2.0 2026-11-02, 12.0.0 2026-09-24. About 91k stars. — [mermaid releases](https://github.com/mermaid-js/mermaid/releases); [mermaid-cli releases](https://github.com/mermaid-js/mermaid-cli/releases)
- draw.io desktop: v32.7.4 2026-11-17, v32.6.10 2026-11-04, v32.6.1 2026-10-23, v32.5.5 2026-10-18. About 64k stars. — [drawio-desktop releases](https://github.com/jgraph/drawio-desktop/releases)
- Excalidraw: v0.18.1 2026-04-21, v0.18.0 2025-03-11, v0.17.3 2024-02-09. Repo pushed 2026-11-17. About 136k stars. — [excalidraw releases](https://github.com/excalidraw/excalidraw/releases)
- tldraw: v5.6.1 2026-11-16, v5.6.0 2026-10-28. About 51k stars. — [tldraw releases](https://github.com/tldraw/tldraw/releases)

### Inferences
- Mermaid jumped from 11.x to 12.x in late 2026, so docs that reference "v11.17.0+" features (collapsible subgraphs) still apply.

### Gaps
- The D2 repo listing shows `terrastruct/d2`, while the README links `d2lang/*` sub-repos (dagro, elk-go). A possible org move was not investigated.
