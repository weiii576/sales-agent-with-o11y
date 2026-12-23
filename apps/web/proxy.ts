import { NextResponse } from "next/server";

import { accessOfSession } from "@/lib/admin/access";
import { auth } from "@/lib/admin/auth";
import { gateDecision } from "@/lib/admin/gate";
import { authSettings } from "@/lib/admin/settings";

export const proxy = auth((request) => {
  const access = accessOfSession(authSettings(), request.auth);
  const decision = gateDecision(access, request.method);
  switch (decision.kind) {
    case "pass":
      return NextResponse.next();
    case "redirect":
      return NextResponse.redirect(new URL(decision.path, request.nextUrl));
    case "refuse":
      return new NextResponse(null, { status: decision.status });
  }
});

export const config = {
  matcher: ["/admin", "/admin/((?!sign-in$|auth/).*)"],
};
