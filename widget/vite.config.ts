import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

// The agent-UI MCP App: React + LangGraph's LoadExternalComponent + ext-apps, in ONE HTML file.
// `npm run build` writes dist/agent-ui.html and copies it into graphport-py, which inlines each
// graph's UI bundle into it at serve time.
export default defineConfig({
  plugins: [viteSingleFile()],
  build: { outDir: "dist", emptyOutDir: true, target: "es2022", rollupOptions: { input: "agent-ui.html" } },
});
