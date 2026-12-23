import "server-only";

import NextAuth from "next-auth";

import { authConfig } from "./auth-config";
import { authSettings } from "./settings";

const settings = authSettings();

if (settings.allowlist.kind === "malformed") {
  console.error(`admin sign-in is off for everyone: ${settings.allowlist.problem}`);
}

export const { handlers, auth, signIn, signOut } = NextAuth(authConfig(settings));
