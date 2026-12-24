import type { NextConfig } from "next";

// OIDC 的发现文档和公钥要挂在签发者地址的根上（https://auth.funk-and.love/.well-known/...），
// 而 nginx 只把 /api 转给后端，其余都到这里。所以这两个路径由前端转给后端。
// 构建时写死：线上后端只听 127.0.0.1:5002，本地是 5000。
const BACKEND =
  process.env.LOCKAUTH_BACKEND_URL ??
  (process.env.NODE_ENV === "production" ? "http://127.0.0.1:5002" : "http://localhost:5000");

const nextConfig: NextConfig = {
  // 和 LockCloud / LockAI 一样打 standalone 包：线上只需要 node server.js
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [
      { source: "/.well-known/openid-configuration", destination: `${BACKEND}/.well-known/openid-configuration` },
      // OAuth 授权服务器元数据（RFC 8414），MCP 客户端先找这个
      { source: "/.well-known/oauth-authorization-server", destination: `${BACKEND}/.well-known/oauth-authorization-server` },
      { source: "/.well-known/jwks.json", destination: `${BACKEND}/.well-known/jwks.json` },
    ];
  },
  async headers() {
    // 不许别的网站把这里的页面嵌进去：防止有人把登录框、同意页的按钮藏在自己页面底下骗点击
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
        ],
      },
    ];
  },
};

export default nextConfig;
