import { defineConfig } from "vite";
import { version } from "./package.json";
export default defineConfig({
  define: { "import.meta.env.VITE_STUDIO_VERSION": JSON.stringify(version) },
  plugins: [
    {
      name: "studio-version",
      transformIndexHtml(html) {
        return html.replace("%STUDIO_VERSION%", version);
      },
    },
  ],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("node_modules/")) return;
          if (id.includes("@xterm/")) return "terminal";
          if (
            /(@lezer|@codemirror\/state|@codemirror\/view|style-mod|crelt)/.test(
              id,
            )
          )
            return "editor-core";
          if (/(codemirror|style-mod|crelt)/.test(id)) return "editor";
          if (id.includes("/node_modules/katex/")) return "math";
          if (id.includes("highlight.js/")) return "syntax";
          if (/(remark|mdast|micromark|unified|hast-|unist)/.test(id))
            return "markdown";
          if (/(motion|lucide)/.test(id)) return "motion";
          if (/node_modules\/(react|react-dom|scheduler)\//.test(id))
            return "react";
        },
      },
    },
  },
});
