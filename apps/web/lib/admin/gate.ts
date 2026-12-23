import type { Access } from "./access";
import { ACCESS_DENIED_PATH, SIGN_IN_PATH } from "./auth-config";

export type GateDecision =
  | { kind: "pass" }
  | { kind: "redirect"; path: string }
  | { kind: "refuse"; status: 401 | 403 };

const REFUSAL = {
  anonymous: { status: 401, path: SIGN_IN_PATH },
  forbidden: { status: 403, path: ACCESS_DENIED_PATH },
} as const;

export function gateDecision(access: Access, method: string): GateDecision {
  if (access.kind === "admin") return { kind: "pass" };
  const refusal = REFUSAL[access.kind];
  return method === "GET" || method === "HEAD"
    ? { kind: "redirect", path: refusal.path }
    : { kind: "refuse", status: refusal.status };
}
