import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

/**
 * Production builds carry a Content-Security-Policy in the page itself, so
 * the app is locked down on any static host, including ones where response
 * headers cannot be configured.  (A host that can set headers should send
 * the same policy plus `frame-ancestors 'none'`, which a meta tag cannot
 * express.)  The dev server is exempt: hot reload needs inline scripts.
 *
 * `style-src 'self'` has no 'unsafe-inline': nothing in src/ may use a
 * `style` attribute or inject a <style> element.
 */
function contentSecurityPolicy(apiBase: string): Plugin {
  const connect = ["'self'"];
  if (apiBase) {
    let origin: string;
    try {
      origin = new URL(apiBase).origin;
    } catch {
      throw new Error(`VITE_API_BASE must be an absolute URL, got "${apiBase}"`);
    }
    connect.push(origin);
  }
  const policy = [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src ${connect.join(" ")}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
  return {
    name: "logchain-content-security-policy",
    apply: "build",
    transformIndexHtml() {
      return [
        {
          tag: "meta",
          attrs: { "http-equiv": "Content-Security-Policy", content: policy },
          injectTo: "head-prepend",
        },
      ];
    },
  };
}

export default defineConfig(({ mode }) => {
  // Read .env files here too: the dev-server settings below are not
  // `import.meta.env` values and would otherwise only come from the shell.
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const backend = env.VITE_BACKEND_URL || "http://localhost:8010";
  // Loopback unless told otherwise: the dev and preview servers forward
  // /api to the backend, so exposing them exposes the backend.
  const host = env.VITE_HOST || "localhost";
  const proxy = Object.fromEntries(
    ["/api", "/healthz", "/readyz"].map((path) => [path, { target: backend, changeOrigin: true }]),
  );

  return {
    plugins: [react(), contentSecurityPolicy(env.VITE_API_BASE ?? "")],
    server: { host, port: 5173, strictPort: true, proxy },
    preview: { host, port: 4173, strictPort: true, proxy },
    build: { target: "es2022", sourcemap: false },
    test: {
      environment: "jsdom",
      setupFiles: ["src/test/setup.ts"],
      include: ["src/**/*.test.{ts,tsx}"],
      css: false,
      restoreMocks: true,
      unstubGlobals: true,
    },
  };
});
