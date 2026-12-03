import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Domain A has no dev proxy on purpose. It never talks to the LCA core or its local
// gateway. Its only backend is the external subscription API named in
// VITE_SUBSCRIPTION_API_URL. See ../../docs/DOMAIN_BOUNDARY.md.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: "127.0.0.1", port: Number(process.env.VITE_PORT ?? 5180), strictPort: true },
});
