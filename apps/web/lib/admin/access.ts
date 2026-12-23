import { z } from "zod";

export const githubLoginSchema = z
  .string()
  .trim()
  .regex(/^[A-Za-z0-9-]{1,39}$/);

const githubIdSchema = z.number().int().positive().max(Number.MAX_SAFE_INTEGER);

export const identitySchema = z.discriminatedUnion("provider", [
  z.object({
    provider: z.literal("github"),
    login: githubLoginSchema,
    githubId: githubIdSchema,
  }),
  z.object({ provider: z.literal("development"), login: githubLoginSchema }),
]);
export type Identity = z.infer<typeof identitySchema>;

export type AllowedUser = { login: string; githubId: number };

export type Allowlist =
  | { kind: "valid"; users: readonly AllowedUser[] }
  | { kind: "malformed"; problem: string };

export type AuthSettings = {
  allowlist: Allowlist;
  github: { clientId: string; clientSecret: string } | null;
  developmentLogin: string | null;
};

export type AdminAccess = {
  kind: "admin";
  login: string;
  development: boolean;
};

export type Access =
  | { kind: "anonymous" }
  | { kind: "forbidden"; login: string; githubId: number }
  | AdminAccess;

type Environment = Readonly<Record<string, string | undefined>>;

const ALLOWLIST_ENTRY = /^([A-Za-z0-9-]{1,39}):([1-9][0-9]{0,14})$/;

export function readAllowlist(env: Environment): Allowlist {
  if ((env.ADMIN_GITHUB_LOGINS ?? "").trim() !== "") {
    return {
      kind: "malformed",
      problem:
        "ADMIN_GITHUB_LOGINS is no longer read. Set ADMIN_GITHUB_USERS to login:id pairs and remove it.",
    };
  }
  const raw = (env.ADMIN_GITHUB_USERS ?? "").trim();
  if (raw === "") return { kind: "valid", users: [] };
  const users: AllowedUser[] = [];
  for (const [index, entry] of raw.split(",").entries()) {
    const match = ALLOWLIST_ENTRY.exec(entry.trim());
    if (match === null) {
      return {
        kind: "malformed",
        problem: `Entry ${index + 1} of ADMIN_GITHUB_USERS is not in the form login:id, where id is the numeric GitHub user id.`,
      };
    }
    const user = { login: match[1], githubId: Number(match[2]) };
    const repeated = users.some(
      (known) =>
        known.githubId === user.githubId ||
        known.login.toLowerCase() === user.login.toLowerCase(),
    );
    if (repeated) {
      return {
        kind: "malformed",
        problem: `Entry ${index + 1} of ADMIN_GITHUB_USERS repeats a login or an id of an earlier entry.`,
      };
    }
    users.push(user);
  }
  return { kind: "valid", users };
}

function allowedUsers(settings: AuthSettings): readonly AllowedUser[] {
  return settings.allowlist.kind === "valid" ? settings.allowlist.users : [];
}

function sameLogin(left: string, right: string): boolean {
  return left.toLowerCase() === right.toLowerCase();
}

export function isAllowedGithubUser(settings: AuthSettings, user: AllowedUser): boolean {
  return allowedUsers(settings).some(
    (allowed) => allowed.githubId === user.githubId && sameLogin(allowed.login, user.login),
  );
}

function developmentLoginOf(
  env: Environment,
  nodeEnv: string | undefined,
  allowlist: Allowlist,
): string | null {
  if (nodeEnv !== "development" || allowlist.kind !== "valid") return null;
  const parsed = githubLoginSchema.safeParse(env.ADMIN_DEV_LOGIN ?? "");
  if (!parsed.success) return null;
  const allowed = allowlist.users.find((user) => sameLogin(user.login, parsed.data));
  return allowed?.login ?? null;
}

export function readAuthSettings(env: Environment, nodeEnv: string | undefined): AuthSettings {
  const clientId = env.AUTH_GITHUB_ID?.trim();
  const clientSecret = env.AUTH_GITHUB_SECRET?.trim();
  const allowlist = readAllowlist(env);
  return {
    allowlist,
    github:
      allowlist.kind === "valid" && clientId && clientSecret
        ? { clientId, clientSecret }
        : null,
    developmentLogin: developmentLoginOf(env, nodeEnv, allowlist),
  };
}

export function resolveAccess(settings: AuthSettings, identity: Identity | null): Access {
  if (identity === null || settings.allowlist.kind === "malformed") {
    return { kind: "anonymous" };
  }
  if (identity.provider === "development") {
    return settings.developmentLogin === identity.login
      ? { kind: "admin", login: identity.login, development: true }
      : { kind: "anonymous" };
  }
  return isAllowedGithubUser(settings, identity)
    ? { kind: "admin", login: identity.login, development: false }
    : { kind: "forbidden", login: identity.login, githubId: identity.githubId };
}

const sessionSchema = z.object({ identity: identitySchema });

export function accessOfSession(settings: AuthSettings, session: unknown): Access {
  const parsed = sessionSchema.safeParse(session);
  return resolveAccess(settings, parsed.success ? parsed.data.identity : null);
}
