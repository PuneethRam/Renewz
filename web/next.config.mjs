/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // scripts/run_local.sh sets this so a second local instance doesn't share the default build dir.
  distDir: process.env.RENEWZ_NEXT_DIST_DIR || ".next",
};
export default nextConfig;
