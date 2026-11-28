import { createReadStream, existsSync, statSync } from "node:fs"
import { extname, join, normalize, resolve } from "node:path"
import { fileURLToPath } from "node:url"
import { defineConfig } from "vite"

const root = fileURLToPath(new URL(".", import.meta.url))
const brand = "/Users/fresh/Dropbox/htdocs/Visual-Identity/brand"
const mime = {
  ".css": "text/css",
  ".js": "text/javascript",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".woff2": "font/woff2",
}

function brandStatic() {
  return {
    name: "brand-static",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const path = decodeURIComponent((req.url || "").split("?")[0])
        if (!path.startsWith("/brand/")) return next()
        const rel = normalize(path.slice("/brand/".length))
        if (rel.startsWith("..")) return next()
        const file = join(brand, rel)
        if (!existsSync(file) || !statSync(file).isFile()) return next()
        res.setHeader("content-type", mime[extname(file)] || "application/octet-stream")
        createReadStream(file).pipe(res)
      })
    },
  }
}

export default defineConfig({
  resolve: {
    alias: {
      brand,
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5174,
    fs: {
      allow: [root, brand, "/Users/fresh/Dropbox/htdocs/Visual-Identity"],
    },
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        changeOrigin: true,
      },
    },
  },
  plugins: [brandStatic()],
  build: {
    target: "esnext",
    rollupOptions: {
      input: {
        desk: resolve(root, "index.html"),
      },
    },
  },
})
