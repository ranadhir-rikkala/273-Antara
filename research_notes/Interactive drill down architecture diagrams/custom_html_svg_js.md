# Custom single-file HTML/SVG/JS drill-down architecture diagram (techniques and libraries)

Scope: hand-building a "click a box to zoom inside it" diagram of Mac -> Colima VM -> Docker -> two k3s nodes -> pods (API, Temporal, workers, Ollama, Postgres+pgvector, SigNoz) that opens offline from one HTML file. Library versions were checked against the npm registry on 2026-11-17 (see the table under question 2).

## Q1. Which drill-down pattern works best (circle packing, treemap/icicle, animated viewBox, breadcrumb + replace view, semantic zoom), and how does each handle arrows/flows?

### Takeaway
D3's zoomable circle packing, treemap and icicle are the standard "click to zoom into a child" examples. They show containment well, but they compute positions from data values and draw no edges, so arrows between pods would have to be added by hand. For a small, hand-authored architecture (about 30 boxes, 4-5 levels), the best fit is a hand-laid-out nested SVG where the camera moves by tweening the `viewBox` to the clicked group's bounding box. Add semantic zoom (show a level's children and arrows only when it has focus) and a breadcrumb trail built from the ancestors of the focused node.

### Cited Findings
- The D3 zoomable circle packing example tweens a "view" `[x, y, diameter]` with `d3.interpolateZoom(view, [focus.x, focus.y, focus.r * 2])` over 750 ms (7500 ms with Alt held). Each frame calls `zoomTo(v)`, which rescales every node by `k = width / v[2]` — [Observable @d3/zoomable-circle-packing source](https://api.observablehq.com/@d3/zoomable-circle-packing.js?v=3)
- The same example implements semantic zoom for labels. Only labels whose `d.parent === focus` are shown: they fade `fill-opacity` to 1 with `display: inline` on transition start, and the others fade to 0 and get `display: none` on transition end — [Observable @d3/zoomable-circle-packing source](https://api.observablehq.com/@d3/zoomable-circle-packing.js?v=3)
- The canonical "Zoomable treemap" (Mike Bostock, updated Sep 2024) builds the layout with `d3.treemap().tile(tile)(hierarchy)` and maps it to the screen with `d3.scaleLinear`. On zoom the layout coordinates stay the same and only the scale domains change, so the layout never has to be recomputed — [Observable @d3/zoomable-treemap](https://observablehq.com/@d3/zoomable-treemap); the technique summary comes from [d3-power-tools hierarchy-interaction notes](https://syntagmatic.github.io/d3-power-tools/skills/hierarchy-interaction/SKILL.md)
- A breadcrumb for D3 hierarchies is usually built from `focus.ancestors().reverse()` (root to current), with each crumb's click calling the zoom function on that node — [d3-power-tools hierarchy-interaction notes](https://syntagmatic.github.io/d3-power-tools/skills/hierarchy-interaction/SKILL.md)
- Zoomable icicle: [Observable @d3/zoomable-icicle](https://observablehq.com/@d3/zoomable-icicle) (the page returned HTTP 429 during this research, so its internals were not verified here)
- Animated viewBox technique: read the clicked element's `getBBox()`, add padding, set `viewBox`, and keep the aspect ratio with `preserveAspectRatio="xMidYMid meet"`. Animate it with a D3 transition (`svg.transition().duration(1000).attr("viewBox", ...)`), GSAP's attr plugin, or a SMIL `<animate attributeName="viewBox">` — [Stack Overflow mirror: zoom to an element in SVG](https://kiwix.lema.org/stackoverflow.com_en_all_2023-11/questions/9029469/zoom-to-an-element-jquery-svg); [bradwoods SVG guide](https://svg.bradwoods.io/); [CSS-Tricks on GSAP viewBox](https://css-tricks.com/?p=242512)
- Caveat: `getBBox()` does not account for transforms on the element or its parents, so with nested `transform="translate(...)"` groups you have to add the ancestor offsets yourself, or use `getCTM()`/`getScreenCTM()` — [MDN getBBox](https://developer.mozilla.org/docs/Web/API/SVGGraphicsElement/getBBox)
- NN/g: zoom-in animation "creat[es] the impression of going deeper into the hierarchy" and zoom-out suggests moving up. Animation must support visible navigation and is "alone ... not a suitable substitute" for clear labels — [NN/g, The Role of Animation and Motion in UX](https://www.nngroup.com/articles/animation-purpose-ux/)
- Lightweight pan/zoom helper if free panning is wanted: `svg-pan-zoom` 3.6.2, BSD-2-Clause, about 30 KB minified — [npm registry](https://registry.npmjs.org/svg-pan-zoom/latest)

### Inferences
- Pattern comparison for this project:

| Pattern | Hierarchy | Arrows/flows | Fit for a hand-authored infra diagram |
| --- | --- | --- | --- |
| D3 zoomable circle packing | Excellent, smooth zoom | None; circles make arrows awkward | Poor: boxes-in-boxes reads better for VMs, nodes and pods |
| D3 zoomable treemap | Good, rectangular | None; sizes come from data values | Medium: rectangles fit, but the layout is algorithmic, not hand-placed |
| D3 zoomable icicle/partition | Good for depth | None | Poor: shows depth bands, not containment |
| Nested SVG + animated viewBox (hand layout) | Good | Full control; draw `<path>` arrows per level | Best: matches the "Mac > VM > Docker > node > pod" mental model |
| Breadcrumb + replace view (one level per screen, no camera) | Good | Each view has its own arrows | Simplest to build, most robust, prints well; loses the spatial continuity of zoom |
| Semantic zoom layered on the above | n/a | Show only the focused level's arrows | Recommended in addition: it keeps a beginner from seeing 30 arrows at once |

- A practical hybrid: one SVG holding the whole world, with each container as a `<g data-id>`. Clicking tweens the viewBox to that group, toggles a CSS class (`.focus-docker`) that fades in its children and arrows, and updates the breadcrumb and side panel. The same data JSON drives everything, which also makes the print version easy (question 4).
- For cross-boundary flows (for example API pod -> Temporal -> worker -> Ollama), draw arrows at the deepest level where both endpoints are visible. At outer levels, collapse them into one thick "aggregate" arrow between the parent boxes, as the expand/collapse graph libraries do automatically (question 2).

### Gaps
- Could not fetch the zoomable icicle and treemap notebook source (Observable returned HTTP 429), so their zoom code was not verified line by line.
- d3-graph-gallery pages were not fetched. Their circle packing and treemap examples are known to exist, but nothing beyond that is verified here.

## Q2. Graph libraries with compound (nested) nodes and expand/collapse: capability, single-file offline bundling, licensing

### Takeaway
Cytoscape.js (MIT) is the strongest ready-made option for a single offline HTML file. It ships a UMD `cytoscape.min.js`, has compound nodes via `data.parent`, and has an MIT expand-collapse extension that draws collapsed edges, though that extension is unmaintained. React Flow/xyflow has sub flows via `parentId` but needs React and a bundler step. ELK.js is a layout engine only and is large (about 1.6 MB). vis-network draws on canvas and offers logical clustering, not visual nesting. GoJS is commercial. JointJS core is MPL-2.0, but its advanced features are paid.

### Cited Findings
- Versions and licenses from the npm registry (queried 2026-11-17), with minified file sizes fetched from jsDelivr:

| Package | Latest | License | Single-file browser build (bytes, unzipped) |
| --- | --- | --- | --- |
| d3 | 7.9.2 | ISC | `d3.min.js` ~280 KB |
| cytoscape | 3.35.0 | MIT | `cytoscape.min.js` ~443 KB |
| cytoscape-expand-collapse | 4.1.1 (published 2024-08) | MIT | ~31 KB |
| cytoscape-fcose | 2.2.0 (published 2023-01) | MIT | small; needs `layout-base` + `cose-base` scripts |
| cytoscape-elk | 2.4.0 | MIT | adapter; needs elkjs |
| elkjs | 0.12.1 | EPL-2.0 OR GPL-3.0-or-later | `elk.bundled.js` ~1.65 MB |
| @xyflow/react | 13.0.2 | MIT | no official UMD; needs React + bundler |
| vis-network | 10.1.5 | Apache-2.0 OR MIT | `standalone/umd/vis-network.min.js` ~654 KB (CSS injected) |
| @joint/core | 4.3.4 | MPL-2.0 | — |
| gojs | 4.0.5 | "SEE LICENSE IN license.html" (commercial) | `go.js` ~1.06 MB |
| svg-pan-zoom | 3.6.2 | BSD-2-Clause | ~30 KB |

  Sources: [npm registry](https://registry.npmjs.org/) (per-package `/latest` endpoints) and [jsDelivr](https://cdn.jsdelivr.net/npm/)
- Cytoscape.js: "Permissive open source license (MIT) for the core Cytoscape.js library and all first-party extensions." Compound nodes are declared with `parent` in a node's `data`. "A compound parent node does not have independent dimensions (position and size)": a parent's box is inferred from its children. Graph algorithms (`dijkstra`, `neighborhood`) "do not make special allowances for compound nodes." It ships `cytoscape.min.js` as a UMD build. Layout extensions listed: fCoSE, Cola, ELK, Klay, Dagre — [js.cytoscape.org](https://js.cytoscape.org/)
- cytoscape-expand-collapse: expands and collapses compound nodes and edges. Requires Cytoscape ^3.3.0, with cose-bilkent suggested for re-layout after expand or collapse. MIT. "Plain HTML/JS has the extension registered for you automatically." The README states the repository "is no longer being maintained" — [GitHub iVis-at-Bilkent/cytoscape.js-expand-collapse](https://github.com/iVis-at-Bilkent/cytoscape.js-expand-collapse)
- React Flow sub flows: a child sets `parentId` (formerly `parentNode`) and its position is relative to the parent, with `{x:0,y:0}` at the parent's top-left. `extent: 'parent'` keeps a child inside its parent's bounds. The parent can be a `group` node. Edges can connect nodes inside a group to outside nodes. Edges render below nodes by default, which can be changed with `defaultEdgeOptions={{ zIndex: 1 }}`. The docs site shows a "React Flow 13" banner and a "Migrate to v13" guide — [reactflow.dev sub flows](https://reactflow.dev/learn/layouting/sub-flows)
- Version conflict: a web search summary said 12.x (12.12.0) was the current line — [reactflow.dev whats-new](https://reactflow.dev/whats-new). The npm registry shows `@xyflow/react` 13.0.2 published 2026-11-17 — [npm registry](https://registry.npmjs.org/@xyflow/react/latest). v13 is brand new, so tutorials written for v12 may be outdated.
- elkjs: "elkjs itself is a graph layout engine only": it computes positions and renders nothing. The browser bundle `elk.bundled.js` exposes a global `ELK`, and it can run in a Web Worker via `workerUrl` — [GitHub kieler/elkjs](https://github.com/kieler/elkjs)
- ELK hierarchy: with `hierarchyHandling: INCLUDE_CHILDREN`, a node and all its descendants are laid out in one run, so edges that cross hierarchy levels are routed properly. The default at the root is effectively `SEPARATE_CHILDREN` — [ELK option reference: hierarchyHandling](https://eclipse.dev/elk/reference/options/org-eclipse-elk-hierarchyHandling.html)
- vis-network: `cluster()`, `clusterByConnection()`, `openCluster()`, `isCluster()` and `getNodesInCluster()` provide logical grouping that collapses to a single node. It renders to HTML canvas. The standalone UMD build injects its own CSS. The docs do not describe visual nesting of nodes inside nodes — [vis-network docs](https://visjs.github.io/vis-network/docs/network/)
- GoJS: private evaluation is allowed only under the Evaluation License Agreement, and deployment needs a purchased, domain-bound license key. It has no external dependencies, and the downloaded samples "will run locally." No prices were listed on the download page — [gojs.net download](https://gojs.net/latest/download.html)
- JointJS: "The JointJS library is licensed under the Open Source Mozilla Public License Version 2.0." JointJS+ is a commercial extension: Standard costs $3,468 per developer, one-time, with 12 months of updates (50% off until 29 Nov 2026) — [jointjs.com/license](https://www.jointjs.com/license)

### Inferences
- Effort to bundle into one offline file:
  - **Cytoscape.js**: easy. Paste `cytoscape.min.js`, plus `cytoscape-expand-collapse.js` and optionally the fcose chain (`layout-base`, `cose-base`, `cytoscape-fcose`), into `<script>` tags. That is roughly 0.5-0.6 MB in total. No build step.
  - **ELK + Cytoscape or custom SVG**: easy, but it adds about 1.65 MB. The EPL/GPL licensing is fine for a class project but worth noting. It is overkill if you hand-place the boxes.
  - **React Flow**: medium. It needs React, ReactDOM and @xyflow/react compiled by Vite or esbuild into one file (for example with the `vite-plugin-singlefile` approach, not verified here). It has the best editor-like UX, but there is no official UMD, and v13 just shipped.
  - **vis-network**: easy (one UMD file), but canvas rendering and no true containment make it a poor fit for "boxes inside boxes."
  - **GoJS**: technically easy (one file, no dependencies), but the license needs to be clarified before using it in a public demo or report.
  - **JointJS core**: possible, though embedding and nesting support in core was not verified here.
- For Antara's 34-pod, two-node picture, the boxes are known and few. A hand-built nested SVG with D3 used only for transitions (or no library at all) avoids the layout-engine problem completely and is the smallest file. Pick Cytoscape + expand-collapse only if the team wants automatic layout and automatic edge aggregation when boxes collapse.

### Gaps
- Could not confirm whether cytoscape-expand-collapse 4.1.1 is compatible with Cytoscape 3.35 (it requires ^3.3.0, so it should be, but this was not tested).
- JointJS core support for nested ("embedded") elements was not verified from docs fetched in this session.
- GoJS pricing and whether an evaluation build shows a watermark were not stated on the page fetched.
- The size of a React Flow single-file bundle was not measured.

## Q3. Accessibility and beginner UX best practices for drill-down diagrams

### Takeaway
Use a breadcrumb trail based on the hierarchy, where every ancestor is a link and the current level is plain text. Use short zoom-in and zoom-out animations to convey depth, but always pair them with visible labels. Honour `prefers-reduced-motion` by swapping the tween for an instant jump or a crossfade. Add a "you are here" cue, a side panel that explains the focused box in plain words, and keyboard access to every box.

### Cited Findings
- NN/g breadcrumb guidelines: breadcrumbs are "a secondary form of navigation" that make "users aware of their current location within the hierarchical structure." Base the trail on hierarchy, not history. The root comes first. End with the current page, which "should not be a link." Never have "a link that does nothing." On mobile, avoid wrapping and consider showing only the last one or two levels — [NN/g, Breadcrumbs: 11 Design Guidelines](https://www.nngroup.com/articles/breadcrumbs/)
- Zoom-in and zoom-out animations communicate going deeper into or back up a hierarchy. Animations should be "unobtrusive, brief, and subtle." Animation alone is not a substitute for clear labels — [NN/g animation article](https://www.nngroup.com/articles/animation-purpose-ux/)
- `prefers-reduced-motion: reduce` signals that the user "prefers an interface that removes, reduces, or replaces motion-based animations." Scaling or panning large objects can trigger vestibular discomfort, which is exactly what a zoom diagram does. Detect it in JS with `matchMedia('(prefers-reduced-motion: reduce)')` and listen for `change` — [MDN prefers-reduced-motion](https://developer.mozilla.org/en-US/docs/Web/CSS/@media/prefers-reduced-motion)
- D3's circle packing example uses a 750 ms zoom transition — [Observable source](https://api.observablehq.com/@d3/zoomable-circle-packing.js?v=3)

### Inferences
- A practical checklist (derived from the sources above and standard ARIA practice, not individually cited):
  - Breadcrumb in a `<nav aria-label="Breadcrumb">`, with `aria-current="page"` on the last item.
  - A Back button and the `Escape` key go up one level. Optionally sync `location.hash` (`#/mac/colima/docker/node1/api`) so the browser Back button and deep links work. That also works offline from `file://`.
  - Each clickable box is `<g role="button" tabindex="0" aria-label="Docker engine: contains two k3s nodes. Press Enter to open">`, and `Enter`/`Space` zooms in. Arrow keys or `Tab` move between siblings. Show a visible `:focus-visible` outline.
  - The SVG has `<title>`/`<desc>`, plus an `aria-live="polite"` region that announces "Now viewing: k3s node 2 (worker), 17 pods."
  - "You are here": a mini-map or nested outline list in the side panel, with the current level highlighted. Dim (do not hide) the siblings of the focused box for context.
  - Side panel for each box: what it is, why it exists, which of the ten promised mechanisms it shows (for example "KEDA scales these pods on queue backlog"), and a "go deeper" button.
  - Tooltips on hover must also be reachable on focus. Do not put essential information only in tooltips.
  - Reduced motion: set the transition duration to 0, or crossfade with opacity instead of scaling.
  - Keep animation to about 400-750 ms. 750 ms is D3's default in its own example, and NN/g advises brief animations.
  - An outline/table view of the same hierarchy as a fallback for screen readers and for printing.

### Gaps
- No NN/g article specific to zoomable UIs (ZUIs) was fetched. The guidance above combines the breadcrumb and animation articles.
- WAI-ARIA authoring-practice pages (tree view pattern) were not fetched. ARIA details are standard practice, not cited.

## Q4. Producing a PDF/print version from the same source

### Takeaway
Drive both the interactive view and the print view from one JSON hierarchy. For print, use a `@media print` stylesheet, or a "print mode" that renders every level as its own static SVG panel with `break-inside: avoid`. Then use the browser's Print -> Save as PDF, or headless Chrome's `--print-to-pdf`.

### Cited Findings
- Put `break-inside: avoid` (plus the legacy `page-break-inside: avoid`) on blocks that must stay intact. "avoid" is a request, not a guarantee. Chromium's support for breaks inside flex and grid containers is imperfect, so wrap them in a plain block — [slicker.me CSS for print & PDF](https://slicker.me/css/print-pdf.html); [htmlcsstoimage, optimize HTML for PDF printing](https://htmlcsstoimage.com/blog/optimize-html-for-pdf-printing)
- Headless Chrome reportedly supports `@page` size and margins. The source is low-authority, so treat this as a lead to test — [21pdf CSS print guide](https://21pdf-marketing.pages.dev/blog/css-print-complete-guide)
- Cytoscape.js documents image export (`cy.png()`, `cy.jpg()`). An SVG export exists via the third-party `cytoscape-svg` extension. Not verified in this session: the fetched docs page was truncated before the export section — [js.cytoscape.org](https://js.cytoscape.org/)

### Inferences
- Recommended approach for a hand-built SVG: under `@media print`, hide the breadcrumb, buttons and side panel, then render a "storyboard". Clone the world SVG once per level, set each clone's `viewBox` to that level's box, show all labels and arrows, and add the side-panel text as a caption under each panel. One page per level gives about 6 pages (Mac/VM, Docker, node 1, node 2, plus key pods).
- Command line, for repeatability in CI: `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless --print-to-pdf=diagram.pdf --no-pdf-header-footer "file:///…/diagram.html?print=1"`. The flag names come from general knowledge of Chrome and were not verified from an authoritative source in this session.
- Because SVG is vector, the PDF stays crisp. Canvas-based libraries (vis-network, and Cytoscape's renderer) produce raster images unless an SVG exporter is used, which is another reason to prefer hand-built SVG.

### Gaps
- No official Chromium documentation for `--print-to-pdf` and `--no-pdf-header-footer` was retrieved.
- Cytoscape's export API details were not verified in this session (truncated fetch).

## Q5. Rough effort: hand-built vs library-based

### Takeaway
No source gives effort estimates for this exact task. The estimates below are inferences for a student team that already knows basic JS. Hand-built nested SVG with a viewBox tween is about 2-4 person-days to a polished, accessible, printable version. Cytoscape + expand-collapse is about 1-2 days to a working prototype, but more time goes into fighting automatic layout and styling. React Flow is about 2-3 days including the bundling setup.

### Cited Findings
- The core zoom mechanism is small. The whole D3 circle-packing zoom is two short functions (`zoomTo`, `zoom`) of about 20 lines — [Observable source](https://api.observablehq.com/@d3/zoomable-circle-packing.js?v=3)
- The viewBox zoom-to-element technique is a few lines (`getBBox` -> `setAttribute('viewBox', …)`) plus a tween — [Stack Overflow mirror](https://kiwix.lema.org/stackoverflow.com_en_all_2023-11/questions/9029469/zoom-to-an-element-jquery-svg)
- Cytoscape compound parents size themselves from their children, so the boxes cannot be hand-sized directly — [js.cytoscape.org](https://js.cytoscape.org/)
- The expand-collapse extension is unmaintained — [GitHub README](https://github.com/iVis-at-Bilkent/cytoscape.js-expand-collapse)

### Inferences
- Effort table (estimates, uncited):

| Approach | Build | Polish (a11y, panel, print) | File size | Risk |
| --- | --- | --- | --- | --- |
| Hand-built SVG + vanilla JS (or D3 for tweens only) | 1-2 days | 1-2 days | ~50-300 KB | Hand-placing about 30 boxes and arrows; transforms vs `getBBox` |
| D3 zoomable treemap/packing adapted | 1 day | 1-2 days, plus custom arrow overlay | ~300 KB | Layout driven by data values, no edges |
| Cytoscape + expand-collapse (+ fcose) | 0.5-1 day | 1-2 days | ~0.5-0.6 MB | Auto-layout surprises; unmaintained extension; canvas, so a weaker print path |
| Cytoscape + ELK (`INCLUDE_CHILDREN`) | 1 day | 1-2 days | ~2.1 MB | Large bundle; tuning ELK options |
| React Flow 13 single-file build | 1-1.5 days incl. Vite single-file setup | 1-2 days | ~0.3-0.5 MB (unmeasured) | New major version; needs React knowledge |
| GoJS / JointJS+ | 1 day | 1 day | ~1 MB | License cost or terms |

- Recommendation for Antara: hand-build. The hierarchy is fixed and small, the course grades the mechanisms rather than the tooling, and a dependency-free SVG file prints to a vector PDF for the report. Encode the hierarchy and the arrows (for example `api -> temporal`, `worker -> ollama`, `worker -> postgres`, `otel -> signoz`) in one JSON object. Render nested `<g>` groups from it, tween the viewBox on click, and drive the breadcrumb, side panel, hash routing and print storyboard from that same object.

### Gaps
- No published benchmarks or case studies with effort figures for building drill-down diagrams were found. All effort numbers are inferences.
