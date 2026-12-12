import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.NODE_ENV === "development" ? ".next-dev" : ".next",
  experimental: {
    // Import only the icons/helpers actually used instead of whole barrels.
    optimizePackageImports: ["lucide-react", "simple-icons"],
  },
};

export default nextConfig;