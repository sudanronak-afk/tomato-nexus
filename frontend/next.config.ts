import type { NextConfig } from "next";

// Production is a static export served by the reverse proxy on the same origin as the API, so the browser never needs a
// key, a token or CORS. The development server proxies to the local services.
const dev = process.env.NODE_ENV === "development";
const config: NextConfig = dev
  ? {
      rewrites: async () => [
        { source: "/api/admin/:path*", destination: "http://127.0.0.1:8001/api/admin/:path*" },
        { source: "/api/agent/:path*", destination: "http://127.0.0.1:8002/api/agent/:path*" },
        { source: "/v1/:path*", destination: "http://127.0.0.1:8000/v1/:path*" },
      ],
    }
  : { output: "export" };
export default config;
