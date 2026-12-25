import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // The development server would otherwise print form values, such as phone numbers, in its log.
  logging: { serverFunctions: false },
};

export default nextConfig;
