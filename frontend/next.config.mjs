/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // The dashboard calls the API at the relative path /api/v1. Behind the reverse proxy
  // (http://shifttrack.test) the proxy sends /api straight to the backend; when the dashboard
  // is opened directly on :3000, this rewrite forwards /api to the backend container instead.
  async rewrites() {
    const backend = (process.env.INTERNAL_API_URL || "http://backend:8000").replace(/\/$/, "");
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
