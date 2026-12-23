import "server-only";

import NextAuth from "next-auth";

import { readAuthSettings } from "./access";
import { authConfig } from "./auth-config";

export const { handlers, auth, signIn, signOut } = NextAuth(
  authConfig(readAuthSettings(process.env)),
);
