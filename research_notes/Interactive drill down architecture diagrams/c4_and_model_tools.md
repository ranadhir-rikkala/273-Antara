# Model-based "zoom into a box" diagram tools: Structurizr, LikeC4, IcePanel, Ilograph

Researched 2026-11-17. Scope: click-to-drill-down tools for showing a small distributed system (k3s on Colima, Temporal workers, Postgres+pgvector, Ollama, SigNoz) to beginners in a class demo. Several official doc pages (docs.structurizr.com/products, /eol, structurizr.com/help/changelog, Patreon post, Ilograph browsing page) returned 503/403/404 when fetched, so some details come from search-result summaries of those pages and are marked as such.

## 1. How drill-down / zoom works, and is it smooth for a non-technical viewer?

### Takeaway
All four tools have click-to-go-deeper navigation, but in two different styles. In Structurizr and LikeC4 you double-click or click a box to jump to a separate child view (C4 context → container → component). In IcePanel you zoom into an object with a magnifier button. In Ilograph you click a box to "focus" it in place, so its children appear and unrelated boxes are hidden. Ilograph's in-place focus and IcePanel's zoom feel the most "zoom into a box" to beginners. Structurizr and LikeC4 are view-to-view jumps.

### Cited Findings
- **Structurizr**: the static-site export viewer supports "double-click navigation, zooming and scrolling, a diagram key, tooltips, perspectives, animation, toggling element descriptions and metadata, and quick navigation". It can be embedded via iframe with `diagram`, `perspective` and `introduction` URL parameters. — [Structurizr static site export docs](https://docs.structurizr.com/export/static-site)
- c4model.com hosts a live example of this interactive viewer (double-click an element to open its child diagram). — [c4model.com/example](https://c4model.com/example); [Structurizr diagram viewer docs](https://docs.structurizr.com/server/diagrams/viewer)
- **LikeC4**: a scoped view (`view view1 of cloud.backend { ... }`) "becomes the default for the element", and clicking that element in a parent view "navigates to 'view1'". "You can define multiple views for the same element, with the default determined by their order." — [LikeC4 views docs](https://likec4.dev/dsl/views/)
- LikeC4 v1.59.0 (19 Jul) added flow control in dynamic views, and v1.59.4 (21 Sep) added embedded-diagram zoom controls and "sequence walkthrough" updates. Dynamic views can be stepped through as an animated walkthrough. — [LikeC4 releases](https://github.com/likec4/likec4/releases)
- **IcePanel**: it has three connected C4 levels (context, container, component). Level 4 is replaced by "linking objects to reality" (code and docs). You zoom with the magnifying-glass control at the top-left of a system object, then add containers inside it. Flows show "data and user journeys". Tags "overlay different perspectives for different audiences". — [IcePanel docs](https://docs.icepanel.io/); [IcePanel diagramming docs](https://docs.icepanel.io/features/diagramming); [IcePanel blog: interactive zoomable diagrams](https://icepanel.io/blog/how-to-create-interactive-zoomable-software-architecture-diagrams)
- IcePanel share links open where the creator was, including position, selected object, Flow and tags. Viewers need no account. — [IcePanel sharing docs](https://docs.icepanel.io/collaboration/sharing)
- **Ilograph**:
  - Clicking a resource selects it, and clicking it again selects its parent.
  - "Users can click on resources to 'focus' them... Doing this shows more details about that resource and hides resources that are not related to it". Only resources with children can be focused.
  - Perspectives are listed in a tray at the bottom of the screen. Dots on a resource switch perspective while keeping it selected.
  - A resource finder locates and focuses resources in large diagrams.
  - Source: [Ilograph browsing diagrams](https://ilograph.com/docs/getting-started/browsing-diagrams); [Ilograph features](https://www.ilograph.com/features.html)
- Ilograph perspectives give each diagram several "unique way[s] to look at the resources in a diagram and the relations between them". Types include relation perspectives and sequence perspectives. Walkthroughs give a guided, step-by-step tour. — [Ilograph perspectives docs](https://www.ilograph.com/docs/editing/perspectives/); [Ilograph walkthroughs spotlight](https://www.ilograph.com/blog/posts/feature-spotlight-walkthroughs/)
- Ilograph contexts are alternative resource trees for the same resources (e.g. group by region instead of by service). The viewer switches between them with a drop-down at the top-right, and the layout changes but the relations do not. — [Ilograph contexts docs](https://www.ilograph.com/docs/editing/contexts/)

### Inferences
- For beginners, Ilograph's focus-in-place is the most literal "zoom into a box". Its walkthroughs and LikeC4 dynamic-view walkthroughs suit a guided demo, e.g. "a question flows API → Temporal → agent worker → Ollama → pgvector".
- Structurizr's double-click is not discoverable for a novice. It works well when the presenter drives the demo, less well for self-exploration.
- The C4 levels map naturally onto the Antara system:
  - Context: the helpdesk users and the Antara system.
  - Container: API, Temporal, workers, Postgres, Ollama, SigNoz, SeaweedFS.
  - Component: the inside of the agent worker.
  - A deployment view could show the two k3s nodes.

### Gaps
- No usability study found comparing these tools for non-technical viewers; smoothness claims above are inference from documented interaction models.
- IcePanel's exact zoom animation behaviour was not verified beyond the docs/blog descriptions.

## 2. Export as self-contained interactive HTML and/or PDF/PNG

### Takeaway
LikeC4 has the best free path. `likec4 build --output-single-file` writes one self-contained interactive HTML file, and `likec4 export png` writes images. Structurizr has a free interactive static-site export (a folder of files meant for a web server). Ilograph's self-contained HTML export needs the paid Pro plan or Desktop. IcePanel is SaaS-first, and its share links and iframes need its servers. Its pricing page lists an "HTML" export, but a vendor comparison does not, so this is unclear.

### Cited Findings
- **LikeC4**:
  - `likec4 build -o ./dist` builds a static website, internally by calling `vite build`.
  - The output is "strictly bound to the given base path"; use `--base "./"` for a relocatable app.
  - `--output-single-file` "Generates a single self-contained HTML file".
  - `likec4 preview -o ./dist` previews the build, and `--use-hash-history` is available.
  - Source: [LikeC4 CLI docs](https://likec4.dev/tooling/cli/)
- LikeC4 `likec4 export png -o ./assets` (also `jpg`) "starts local web server and uses Playwright to take screenshots". Options are `--filter`, `--theme`, `--timeout` (default 15 s) and `--ignore`. — [LikeC4 CLI docs](https://likec4.dev/tooling/cli/)
- LikeC4 also exports Markdown with Mermaid (v1.59.3), plus Mermaid, PlantUML and Draw.io (titles fixed in v1.61.0). v1.58.0 inlines the favicon in single-file builds. v1.57.0 added a `--public` dir copy that works with `--output-single-file`. — [LikeC4 releases](https://github.com/likec4/likec4/releases)
- **Structurizr**:
  - The export command is `export -format static ...` (the docs page showed only this prefix).
  - It produces a static site that "renders diagrams only" (documentation and decision records are removed), hostable "from a simple web server or an Amazon Web Services S3 bucket".
  - It accepts JSON or DSL. JSON keeps manual layout, while DSL uses automatic layout only.
  - Source: [Structurizr static site export](https://docs.structurizr.com/export/static-site)
- Structurizr export formats also include PlantUML, C4-PlantUML, Mermaid, WebSequenceDiagrams and PNG/SVG. — [docs.structurizr.com](https://docs.structurizr.com/)
- **Ilograph**: HTML export is on Pro and above. Exports are "100% self-contained HTML files that can be hosted anywhere". The Free plan does not include it. — [Ilograph pricing](https://www.ilograph.com/pricing.html)
- **IcePanel** export formats conflict between sources:
  - The pricing page lists PNG, PDF, JSON, CSV, HTML and LLMs.txt. — [IcePanel pricing](https://icepanel.io/pricing)
  - IcePanel's own comparison post (14 Nov 2025) lists PNG, PDF, SVG, JSON, CSV and REST API, with PlantUML/Mermaid for Flows only. — [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)
  - Sharing is via share links or iframe embeds (Miro, Confluence, Notion). — [IcePanel sharing docs](https://docs.icepanel.io/collaboration/sharing)

### Inferences
- For a demo laptop with no network, the safest option is a LikeC4 single-file HTML opened from disk, or an Ilograph Desktop/HTML export if paid.
- A Structurizr static site probably needs a local web server (e.g. `python3 -m http.server`). The docs only mention web servers and S3, not `file://`.
- From my prior knowledge, not re-verified this session: with the new unified Docker image, the export command looks like `docker run --rm -v $PWD:/usr/local/structurizr structurizr/structurizr export -workspace workspace.dsl -format static -output site`. The flag names follow the old structurizr-cli. Verify before use.

### Gaps
- Whether the Structurizr static site works from `file://` was not confirmed.
- Whether IcePanel's "HTML" export is a standalone interactive file or a static page was not confirmed, and the Free plan's export entitlements are not stated.
- Whether an Ilograph HTML export keeps perspectives, walkthroughs and focus interactivity is implied ("self-contained") but was not explicitly confirmed.

## 3. Cost and licensing (2025-2026)

### Takeaway
LikeC4 is MIT and free. Structurizr's core tooling (DSL, `local`, `export`, playground) is free and open source; only the packaged `server` needs a paid license, and its cloud service is end-of-life. IcePanel has a free tier of 1 editor and 100 objects. Ilograph's free tier is online-only; HTML export starts at Pro ($18-22/month) and Desktop (offline) is paid.

### Cited Findings
- **LikeC4**: MIT License, about 6.1k GitHub stars. — [github.com/likec4/likec4](https://github.com/likec4/likec4)
- **Structurizr**:
  - "All commands are free except `server`, which requires a license when used through the prebuilt binaries." — [docs.structurizr.com](https://docs.structurizr.com/)
  - `local` is described as "free and open source". — [Structurizr local docs](https://docs.structurizr.com/local)
  - The Structurizr EOL page (via search summary) lists the cloud service as end-of-life with no replacement. Lite, the CLI and on-premises are listed as EOL and replaced by `local`, the push/pull/export commands, and `server`. — [Structurizr EOL](https://docs.structurizr.com/eol) (page 404'd on direct fetch; content from search summary)
  - A third-party ADR gives the cloud shutdown as **30 September 2026**. This is not confirmed from an official page. — [Scaffoldizr ADR 0003](https://formulamonks.github.io/scaffoldizr/adrs/0003-unified-structurizr-docker)
  - A Structurizr Patreon post (via search summary) says the open-source tools were "completely open source for a few years" but "this is not sustainable". It describes moving server functionality to open core with a paid license, e.g. £600/month for 21–50 users, billed annually. — [Structurizr Patreon](https://www.patreon.com/Structurizr/posts/introducing-146923136) (403 on fetch)
  - IcePanel's comparison says the Structurizr server starts at £300 for up to 20 users. This is vendor-written, so treat with caution. — [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)
- **IcePanel**: — [IcePanel pricing](https://icepanel.io/pricing)
  - Free is $0 for 1 editor, up to 100 model objects, unlimited diagrams and viewers, 2 tag groups and 1 flow per diagram.
  - Growth is $40 per editor/month billed annually ($50 monthly, per [IcePanel blog](https://icepanel.io/blog/icepanel-vs-structurizr)).
  - Scale is $80 per editor/month for 20+ editors. Enterprise is custom pricing for 50+ editors.
  - A 14-day Growth trial is available. No education discount is listed.
- **Ilograph**: — [Ilograph pricing](https://www.ilograph.com/pricing.html)
  - Free (online) has unlimited public and private diagrams with 14-day history.
  - Pro is $18 or $22/month and adds HTML export, custom icons and private links (20 viewers each).
  - Team is $25 or $30 per editor/month. Team+ is custom.
  - Desktop (offline) is $11, $14 or $99/month, with a free trial only.
  - The page does not say which price is monthly vs annual.

### Inferences
- For a $0 student project, LikeC4 and Structurizr (local plus static export) are the only options that are fully free.
- The IcePanel free tier's 100-object limit easily fits about 25 components, but it is cloud-only.
- Ilograph Free can be shown live in a browser, but online only and with no HTML export.

### Gaps
- Official Structurizr server price list and official cloud shutdown date were not retrievable (pages 503/403).
- Ilograph billing intervals are ambiguous on the pricing page.
- No academic or education plans were found for IcePanel or Ilograph.

## 4. Fully offline / self-hosted, no data sent externally

### Takeaway
LikeC4 (local CLI and static build) and Structurizr (`local` plus static export via Docker) run fully on the laptop. Ilograph needs the paid Desktop app for offline use. IcePanel is SaaS-only; even Enterprise "single-tenant" is hosted by IcePanel.

### Cited Findings
- Structurizr `local` is only accessible via localhost URLs, with no auth or collaboration. It is "equivalent to the previous Structurizr Lite tooling". — [Structurizr local docs](https://docs.structurizr.com/local)
- Structurizr is self-hosted only now that the cloud service is EOL (vendor claim). — [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)
- LikeC4 `likec4 start` serves locally on port 5173 and binds to localhost by default (`--listen 0.0.0.0` exposes it). — [LikeC4 CLI docs](https://likec4.dev/tooling/cli/)
- LikeC4 v1.56.0 extracted `@likec4/spa` and added "CDN icon loading". Built-in icon sets may fetch from a CDN at view time. — [LikeC4 releases](https://github.com/likec4/likec4/releases)
- Ilograph Desktop works offline with local files and needs "no internet access required". There is no free desktop tier. — [Ilograph pricing](https://www.ilograph.com/pricing.html)
- IcePanel is cloud-based. Enterprise offers a single-tenant environment and data residency on GCP, but it is still hosted by IcePanel, and no self-host option is listed. — [IcePanel pricing](https://icepanel.io/pricing); [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)

### Inferences
- Antara's "nothing leaves the network" story fits LikeC4 or Structurizr best.
- If LikeC4 icons (e.g. the `tech:` / `aws:` sets) load from a CDN, an offline single-file build may show broken icons. Test the build with networking turned off before the demo.

### Gaps
- Telemetry was not documented on any of the fetched pages for Structurizr or LikeC4, so its presence or absence is unverified. The LikeC4 VS Code extension may follow VS Code telemetry settings (unverified).
- Whether LikeC4 CDN icon loading is the default or opt-in was not confirmed.

## 5. Diagrams-as-code: source format, git, CI

### Takeaway
Structurizr DSL (`workspace.dsl`), LikeC4 DSL (`*.c4` / `*.likec4`) and Ilograph YAML are plain text files that live in git. LikeC4 and Structurizr have CLIs suited to CI: build the static site and export PNGs on each commit. IcePanel is drag-and-drop first, with only partial "model as code" through JSON/YAML, a REST API and SDKs.

### Cited Findings
- **Structurizr**: the Structurizr DSL is the "models as code" language. The commands include `validate`, `export`, `push`, `pull` and `generate`. — [docs.structurizr.com](https://docs.structurizr.com/)
- `local` reads `workspace.dsl` (then `workspace.json`) from the data directory. Changes show on browser refresh. — [Structurizr local docs](https://docs.structurizr.com/local)
- A DSL-only workspace uses auto-layout, while a JSON workspace keeps manual layout. — [Structurizr static site export](https://docs.structurizr.com/export/static-site)
- The unified Docker image requires Docker for push/pull/export (the old CLI ran as a standalone binary), and `push` changed from `-secret` to `-key`. — [Scaffoldizr ADR 0003](https://formulamonks.github.io/scaffoldizr/adrs/0003-unified-structurizr-docker)
- **LikeC4**: `likec4 start` recursively finds `*.c4` and `*.likec4` files and hot-reloads. — [LikeC4 CLI docs](https://likec4.dev/tooling/cli/)
- LikeC4 ships extensions for VS Code (Marketplace) and Open VSX, and runs with `npx likec4 start`. — [github.com/likec4/likec4](https://github.com/likec4/likec4)
- Recent LikeC4 releases (some features experimental) added:
  - Model Diffs (as-is / changes / to-be) in v1.61.0.
  - An MCP server for AI tools (v1.59.x).
  - Orthogonal edge routing in v1.60.0.
  - Source: [LikeC4 releases](https://github.com/likec4/likec4/releases)
- **Ilograph**: diagrams are written in the Ilograph Spec (YAML), with resources, perspectives, contexts and walkthroughs as top-level keys. — [The Ilograph Spec](https://www.ilograph.com/docs/spec); [Ilograph contexts](https://www.ilograph.com/docs/editing/contexts/)
- **IcePanel**: it is primarily drag-and-drop, with "model as code" via JSON/YAML, REST API and SDKs, which IcePanel rates as partial support. — [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)

### Inferences
- A CI job (GitHub Actions is item 6 on the team's list) could run `npx likec4 build --output-single-file` and `likec4 export png`, then attach the outputs as artifacts. The PNG export needs Playwright browsers installed in CI.
- For Structurizr, CI would run the `structurizr/structurizr` Docker image with `export -format static`.

### Gaps
- No official GitHub Action was confirmed for either tool in this session.

## 6. Learning curve and time to model ~25 components

### Takeaway
No source gives measured times. Judging from the documented syntax, each DSL is small, and a team member who knows the system could model about 25 elements with relationships in a few hours. Ilograph's perspectives and contexts model takes more design thought. IcePanel's drag-and-drop is the fastest to start but is not in git.

### Cited Findings
- Structurizr contributors "must learn that syntax first" (a vendor-written criticism). — [IcePanel vs Structurizr](https://icepanel.io/blog/icepanel-vs-structurizr)
- LikeC4 needs a scoped view per element you want to drill into (`view x of element`). — [LikeC4 views docs](https://likec4.dev/dsl/views/)
- Ilograph models one resource tree plus optional contexts (alternative trees) and multiple perspectives. — [Ilograph contexts](https://www.ilograph.com/docs/editing/contexts/); [Ilograph perspectives](https://www.ilograph.com/docs/editing/perspectives/)

### Inferences
- Rough estimates (my estimates, not sourced):
  - LikeC4 or Structurizr: about 2–4 hours for a 25-element model with 3–4 drill-down views.
  - Ilograph: about 3–5 hours including 2–3 perspectives and a walkthrough.
  - IcePanel: about 1–3 hours by drag-and-drop.
- Structurizr DSL-only workspaces get auto-layout. Polished layouts need manual tweaking in `local`, which saves JSON.

### Gaps
- No 2025-2026 benchmark or user study of modeling time was found.

## 7. Maintenance activity (2025-2026)

### Takeaway
LikeC4 is very active, with roughly monthly minor releases through November 2026 (v1.61.0 on 14 Nov). Structurizr went through a major consolidation: the "vNext" unified tool replaces Lite, the CLI and on-premises, the cloud service is EOL, and binaries are labelled v2026.09.19. IcePanel is actively selling and publishing (blog November 2025). Ilograph has a release-notes file for Desktop, but no 2026 version was confirmed.

### Cited Findings
- **LikeC4** releases (years inferred as 2026 from asset timestamps, since the page shows day and month only) — [LikeC4 releases](https://github.com/likec4/likec4/releases):

| Version | Date | Notes |
| --- | --- | --- |
| v1.61.0 | 14 Nov | Latest. Adds Model Diffs, Safe Delete and Markdown links. |
| v1.60.0 | 15 Oct | Adds orthogonal edge routing. |
| v1.59.4 | 21 Sep | Adds embedded-diagram zoom controls and sequence walkthrough updates. |
| v1.59.3 | 2 Sep | Adds MCP Apps `render-view`/`preview-view` and Markdown export. |
| v1.59.0 | 19 Jul | Adds flow control in dynamic views. |
| v1.58.0 | 5 Jun | Adds diagram delete and edge-label editing. |
| v1.57.0 | 22 May | Adds the `--public` option and AI-assisted layout (experimental). |
| v1.56.0 | 28 Apr | Extracts `@likec4/spa` and adds CDN icon loading. |

- **Structurizr**:
  - The binaries page is labelled "v2026.09.19". — [docs.structurizr.com](https://docs.structurizr.com/)
  - The EOL/vNext consolidation is described above. — [Structurizr EOL](https://docs.structurizr.com/eol); [Structurizr changelog (search result title: "Cloud service end of life announcement | Introducing Structurizr vNext | Migration guide")](https://www.structurizr.com/help/changelog)
- **IcePanel**: the comparison blog is dated 14 Nov 2025, and a changelog exists. — [IcePanel blog](https://icepanel.io/blog/icepanel-vs-structurizr); [IcePanel changelog](https://icepanel.io/changelog)
- **Ilograph**: the Desktop release notes file exists. — [Ilograph Desktop release notes](https://www.ilograph.com/desktop/releaseNotes.txt) (not fetched; latest version unknown)

### Inferences
- Much of the Structurizr material online, including tutorials using `structurizr/lite` or `structurizr-cli`, is now outdated. Use the unified `structurizr/structurizr` image and the `local` / `export` commands.

### Gaps
- Exact Structurizr vNext announcement date, official cloud shutdown date, latest Ilograph Desktop version/date, and IcePanel's latest changelog entries were not retrieved.
