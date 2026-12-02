import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Standalone output is what the docker-compose `web` service copies.
  output: "standalone",
  reactStrictMode: true,
  // The browser talks to the API through the same origin (Caddy in production,
  // the Next dev proxy in development), so no rewrites live here.
};

export default nextConfig;
