import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import solidPlugin from "vite-plugin-solid";
import wasmPlugin from "vite-plugin-wasm";

export default defineConfig({
  // Where Django serves the build (static/vendor/slippilab/ in the site repo).
  // Character animation zips are NOT bundled; see src/embed/config.ts.
  base: "/static/vendor/slippilab/",
  assetsInclude: [/.*zip$/, /.*ttf$/],
  plugins: [solidPlugin(), wasmPlugin()],
  resolve: {
    alias: { "~": fileURLToPath(new URL("./src", import.meta.url)) },
    conditions: ["browser"],
  },
  build: {
    target: "esnext",
    outDir: fileURLToPath(
      new URL("../../static/vendor/slippilab/", import.meta.url)
    ),
    emptyOutDir: true,
  },
});
