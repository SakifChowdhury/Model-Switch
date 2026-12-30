import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  async rewrites() {
    return [
      {
        source: "/health",
        destination: "/api/index.py",
      },
      {
        source: "/docs",
        destination: "/api/index.py",
      },
      {
        source: "/openapi.json",
        destination: "/api/index.py",
      },
      {
        source: "/api/v1/:path*",
        destination:
          process.env.NODE_ENV === "development"
            ? "http://127.0.0.1:8000/api/v1/:path*"
            : "/api/index.py",
      },
      {
        source: "/v1/:path*",
        destination:
          process.env.NODE_ENV === "development"
            ? "http://127.0.0.1:8000/v1/:path*"
            : "/api/index.py",
      },
    ];
  },
};

export default nextConfig;
