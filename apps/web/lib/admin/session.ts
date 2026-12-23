import "server-only";

import { io } from "next/cache";
import { redirect } from "next/navigation";

import type { Access, AdminAccess } from "./access";
import { accessOfSession } from "./access";
import { createAdminApi } from "./api";
import type { AdminApi } from "./api";
import { auth } from "./auth";
import { ACCESS_DENIED_PATH, SIGN_IN_PATH } from "./auth-config";
import { authSettings } from "./settings";

export async function currentAccess(): Promise<Access> {
  await io();
  return accessOfSession(authSettings(), await auth());
}

export async function requireAdmin(): Promise<AdminAccess> {
  const access = await currentAccess();
  if (access.kind === "anonymous") redirect(SIGN_IN_PATH);
  if (access.kind === "forbidden") redirect(ACCESS_DENIED_PATH);
  return access;
}

export function adminApi(): AdminApi {
  return createAdminApi({
    origin: process.env.API_ORIGIN ?? "http://localhost:8000",
    token: process.env.ADMIN_SERVICE_TOKEN,
    fetch,
  });
}
