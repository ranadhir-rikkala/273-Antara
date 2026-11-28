# a2ui.js

A vendored build of the A2UI Lit renderer, so pages render A2UI surfaces without reaching the internet.
It exposes `window.antaraA2ui.render(container, messages)` for A2UI v1.0 messages built by `api/surfaces.py`.

Built from `@a2ui/lit` 0.16.0, `@a2ui/web_core` 0.16.1 and `lit` 3.3.3 with esbuild 0.25:

```js
// entry.js
import { MessageProcessor } from "@a2ui/web_core";
import { basicCatalog } from "@a2ui/web_core/catalogs/basic/v1";
import { A2uiSurface } from "@a2ui/lit";
window.antaraA2ui = {
  surfaceElement: A2uiSurface,
  render(container, messages) {
    const processor = new MessageProcessor([basicCatalog]);
    processor.onSurfaceCreated((surface) => {
      const element = document.createElement("a2ui-surface");
      element.surface = surface;
      container.replaceChildren(element);
    });
    processor.processMessages(messages);
  },
};
```

```bash
npm i @a2ui/lit@0.16.0 @a2ui/web_core@0.16.1 lit@3.3.3 esbuild@0.25
npx esbuild entry.js --bundle --format=iife --minify --target=es2020 --legal-comments=eof --outfile=a2ui.js
```
