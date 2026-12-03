import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Domain A has no dev proxy on purpose. Its backends are the external subscription API
// (VITE_SUBSCRIPTION_API_URL) and, only through src/lib/coreApi.ts, the gated gateway
// (VITE_CORE_API_URL) called cross-origin with the key in a header. See ../../docs/DOMAIN_BOUNDARY.md.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: "127.0.0.1", port: Number(process.env.VITE_PORT ?? 5180), strictPort: true },
});
