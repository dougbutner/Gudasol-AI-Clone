import { execFileSync, spawn } from "node:child_process"
import { createReadStream, existsSync, statSync } from "node:fs"
import http from "node:http"
import { connect } from "node:net"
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
        agent: new http.Agent({ keepAlive: false }),
      },
    },
  },
  plugins: [
    brandStatic(),
    {
      name: "ceo-api",
      async configureServer() {
        if (globalThis.ceoApi && globalThis.ceoApi.exitCode == null) return
        const up = () =>
          new Promise((resolve) => {
            const socket = connect({ host: "127.0.0.1", port: 8765 }, () => {
              socket.end()
              resolve(true)
            })
            socket.on("error", () => resolve(false))
          })
        try {
          const listed = execFileSync("lsof", ["-nP", "-t", "-iTCP:8765", "-sTCP:LISTEN"], {
            encoding: "utf8",
          }).trim()
          for (const pid of listed.split("\n").filter(Boolean)) {
            let cmd = ""
            try {
              cmd = execFileSync("ps", ["-p", pid, "-o", "command="], { encoding: "utf8" })
            } catch {
              continue
            }
            if (cmd.includes("ceo.py") && cmd.includes("serve")) process.kill(Number(pid), "SIGTERM")
          }
        } catch {
          /* nothing is listening */
        }
        for (let i = 0; i < 30 && (await up()); i++) {
          await new Promise((r) => setTimeout(r, 50))
        }
        if (await up()) return
        const child = spawn(
          process.env.CEO_PYTHON ||
            (existsSync("/Users/fresh/miniforge3/x86/bin/python3")
              ? "/Users/fresh/miniforge3/x86/bin/python3"
              : "python3"),
          ["-u", resolve(root, "../tools/ceo.py"), "serve"],
          {
            cwd: resolve(root, ".."),
            stdio: "inherit",
          },
        )
        globalThis.ceoApi = child
        child.on("exit", () => {
          if (globalThis.ceoApi === child) globalThis.ceoApi = null
        })
        if (!globalThis.ceoApiStop) {
          globalThis.ceoApiStop = true
          process.on("exit", () => {
            if (globalThis.ceoApi && globalThis.ceoApi.exitCode == null) globalThis.ceoApi.kill()
          })
        }
        for (let i = 0; i < 50; i++) {
          if (await up()) return
          if (child.exitCode != null) return
          await new Promise((r) => setTimeout(r, 100))
        }
      },
    },
  ],
  build: {
    target: "esnext",
    rollupOptions: {
      input: {
        desk: resolve(root, "index.html"),
      },
    },
  },
})
