import { NextRequest, NextResponse } from "next/server";

/**
 * Cashfree Subscriptions return_url handler.
 * Cashfree redirects back via form POST (or GET) after mandate authorization.
 * Converting that callback into a 303 See Other GET to /settings?tab=billing
 * ensures SameSite=Lax auth cookies are sent and the Settings page auto-verifies.
 */
async function handleReturn(req: NextRequest) {
  let subId =
    req.nextUrl.searchParams.get("cf_sub_id") ||
    req.nextUrl.searchParams.get("cf_subscriptionId") ||
    req.nextUrl.searchParams.get("subscription_id") ||
    "";

  if (!subId && req.method === "POST") {
    try {
      const ct = req.headers.get("content-type") || "";
      if (ct.includes("application/json")) {
        const body = await req.json();
        subId = String(body.cf_subscriptionId || body.subscription_id || body.cf_sub_id || "");
      } else {
        const form = await req.formData();
        subId = String(
          form.get("cf_subscriptionId") ||
            form.get("subscription_id") ||
            form.get("cf_sub_id") ||
            "",
        );
      }
    } catch {
      // Fall back to redirecting cleanly to billing tab
    }
  }

  const dest = new URL("/settings", req.nextUrl.origin);
  dest.searchParams.set("tab", "billing");
  if (subId) {
    dest.searchParams.set("cf_sub_id", subId);
  }
  return NextResponse.redirect(dest, 303);
}

export async function GET(req: NextRequest) {
  return handleReturn(req);
}

export async function POST(req: NextRequest) {
  return handleReturn(req);
}
