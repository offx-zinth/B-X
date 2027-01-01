import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

// Enterprise auth gate: `/` is the public marketing & sandbox landing page; app views remain private.
// Only HttpOnly JWT cookies (`access_token` or `refresh_token`) or Bearer headers satisfy the gate.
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
  "/onboarding",
  "/settings",
  "/data",
];

function isValidUnexpiredJwt(raw?: string): boolean {
  if (!raw) return false;
  const parts = raw.split(".");
  if (parts.length !== 3) return false;
  try {
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
    const payload = JSON.parse(atob(padded));
    if (!payload || typeof payload !== "object" || !payload.sub || !payload.tenant_id) return false;
    if (typeof payload.exp === "number" && payload.exp * 1000 < Date.now() - 5000) return false;
    return true;
  } catch {
    return false;
  }
}

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const access = req.cookies.get("access_token")?.value;
  const refresh = req.cookies.get("refresh_token")?.value;
  const header = req.headers.get("authorization") || "";
  const hasAuth = Boolean(
    isValidUnexpiredJwt(access) ||
    isValidUnexpiredJwt(refresh) ||
    (header.startsWith("Bearer ") && isValidUnexpiredJwt(header.slice(7).trim()))
  );

  if (pathname === "/") {
    if (hasAuth) {
      const url = req.nextUrl.clone();
      url.pathname = "/dashboard";
      return NextResponse.redirect(url);
    }
    return NextResponse.next();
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
    "/onboarding/:path*",
    "/settings/:path*",
    "/data/:path*",
  ],
};
