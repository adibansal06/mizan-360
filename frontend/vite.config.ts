import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // In development the API runs separately. In the image, the API serves these files itself.
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  // The stylesheet is empty in tests, unless it is named here. design.test.ts reads it.
  test: { environment: "jsdom", css: { include: [/index\.css/] } },
});
