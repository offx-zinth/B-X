import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Enterprise auth gate: B-X Nexus is private operating software — not a public website.
// Unauthenticated requests go straight to /login (no broken public navbar or empty views).
const PROTECTED = [
  "/dashboard",
  "/analytics",
  "/reports",
  "/data-explorer",
  "/workspace",
  "/intelligence",
  "/dependencies",
  "/simulations",
  "/optimization",
  "/scenario-comparison",
  "/operations",
  "/workflows",
  "/approvals",
  "/data-sources",
  "/settings",
  "/data",
];

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const cookie = req.cookies.get("access_token") || req.cookies.get("xray_session");
  const header = req.headers.get("authorization") || "";
  const hasAuth = Boolean(cookie || header.startsWith("Bearer "));

  if (pathname === "/") {
    const url = req.nextUrl.clone();
    url.pathname = hasAuth ? "/dashboard" : "/login";
    return NextResponse.redirect(url);
  }

  if (!PROTECTED.some(p => pathname === p || pathname.startsWith(p + "/"))) {
    return NextResponse.next();
  }

  if (!hasAuth) {
    const url = req.nextUrl.clone();
    url.pathname = "/login";
    url.searchParams.set("next", pathname + (req.nextUrl.search || ""));
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  matcher: [
    "/",
    "/dashboard/:path*",
    "/analytics/:path*",
    "/reports/:path*",
    "/data-explorer/:path*",
    "/workspace/:path*",
    "/intelligence/:path*",
    "/dependencies/:path*",
    "/simulations/:path*",
    "/optimization/:path*",
    "/scenario-comparison/:path*",
    "/operations/:path*",
    "/workflows/:path*",
    "/approvals/:path*",
    "/data-sources/:path*",
    "/settings/:path*",
    "/data/:path*",
  ],
};
