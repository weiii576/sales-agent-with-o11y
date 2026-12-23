import { z } from "zod";

export const githubLoginSchema = z
  .string()
  .trim()
  .regex(/^[A-Za-z0-9-]{1,39}$/);

export const identitySchema = z.object({
  login: githubLoginSchema,
  provider: z.enum(["github", "development"]),
});
export type Identity = z.infer<typeof identitySchema>;

export type AuthSettings = {
  allowedLogins: ReadonlySet<string>;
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
  | { kind: "forbidden"; login: string }
  | AdminAccess;

type Environment = Readonly<Record<string, string | undefined>>;

function loginOrNull(value: string | undefined): string | null {
  const parsed = githubLoginSchema.safeParse(value ?? "");
  return parsed.success ? parsed.data : null;
}

export function readAuthSettings(env: Environment): AuthSettings {
  const clientId = env.AUTH_GITHUB_ID?.trim();
  const clientSecret = env.AUTH_GITHUB_SECRET?.trim();
  return {
    allowedLogins: new Set(
      (env.ADMIN_GITHUB_LOGINS ?? "")
        .split(",")
        .map((login) => loginOrNull(login)?.toLowerCase())
        .filter((login) => login !== undefined),
    ),
    github: clientId && clientSecret ? { clientId, clientSecret } : null,
    developmentLogin:
      env.NODE_ENV === "production" ? null : loginOrNull(env.ADMIN_DEV_LOGIN),
  };
}

export function isAllowedGithubLogin(
  settings: AuthSettings,
  login: string,
): boolean {
  return settings.allowedLogins.has(login.toLowerCase());
}

export function resolveAccess(
  settings: AuthSettings,
  identity: Identity | null,
): Access {
  if (identity === null) return { kind: "anonymous" };
  if (identity.provider === "development") {
    return settings.developmentLogin === identity.login
      ? { kind: "admin", login: identity.login, development: true }
      : { kind: "anonymous" };
  }
  return isAllowedGithubLogin(settings, identity.login)
    ? { kind: "admin", login: identity.login, development: false }
    : { kind: "forbidden", login: identity.login };
}

const sessionSchema = z.object({ identity: identitySchema });

export function accessOfSession(settings: AuthSettings, session: unknown): Access {
  const parsed = sessionSchema.safeParse(session);
  return resolveAccess(settings, parsed.success ? parsed.data.identity : null);
}
