import { describe, expect, it } from "vitest";

import type { AuthSettings } from "./access";
import { accessOfSession, readAllowlist, readAuthSettings, resolveAccess } from "./access";
import { authConfig, DEVELOPMENT_PROVIDER } from "./auth-config";
import { gateDecision } from "./gate";

const GITHUB = { AUTH_GITHUB_ID: "client-id", AUTH_GITHUB_SECRET: "client-secret" };
const OWNER = { login: "weiii576", githubId: 4242 };
const OWNER_ENTRY = "weiii576:4242";

function settingsOf(env: Record<string, string>, nodeEnv?: string): AuthSettings {
  return readAuthSettings(env, nodeEnv);
}

function providerIds(settings: AuthSettings): string[] {
  return authConfig(settings).providers.map((provider) => {
    const resolved = typeof provider === "function" ? provider() : provider;
    return String(resolved.options?.id ?? resolved.id);
  });
}

function githubSession(login: string, githubId: number) {
  return { identity: { login, githubId, provider: "github" } };
}

describe("the allowlist in ADMIN_GITHUB_USERS", () => {
  it("reads login:id pairs, whatever the spacing", () => {
    expect(readAllowlist({ ADMIN_GITHUB_USERS: " weiii576:4242 , octocat:583231 " })).toEqual({
      kind: "valid",
      users: [OWNER, { login: "octocat", githubId: 583231 }],
    });
  });

  it("allows nobody when it is unset or blank", () => {
    expect(readAllowlist({})).toEqual({ kind: "valid", users: [] });
    expect(readAllowlist({ ADMIN_GITHUB_USERS: "  " })).toEqual({ kind: "valid", users: [] });
  });

  it.each([
    ["a login without an id", "weiii576"],
    ["an id without a login", "4242"],
    ["an id that is not a number", "weiii576:abc"],
    ["an id of zero", "weiii576:0"],
    ["a negative id", "weiii576:-4242"],
    ["a login GitHub would not accept", "not a login:4242"],
    ["an empty entry", "weiii576:4242,"],
    ["a placeholder", "unset"],
    ["one bad entry after a good one", "weiii576:4242,octocat"],
    ["a third field", "weiii576:4242:admin"],
    ["the same login with two ids", "weiii576:4242,Weiii576:4243"],
    ["the same id under two logins", "weiii576:4242,renamed:4242"],
  ])("is malformed as a whole for %s", (_case, value) => {
    const settings = settingsOf({ ...GITHUB, ADMIN_GITHUB_USERS: value }, "production");
    expect(settings.allowlist.kind).toBe("malformed");
    expect(settings.github).toBeNull();
    expect(providerIds(settings)).toEqual([]);
    expect(accessOfSession(settings, githubSession("weiii576", 4242))).toEqual({
      kind: "anonymous",
    });
  });

  it("names the entry that is wrong without repeating its value", () => {
    const allowlist = readAllowlist({ ADMIN_GITHUB_USERS: "weiii576:4242,octocat" });
    expect(allowlist).toEqual({
      kind: "malformed",
      problem: expect.stringContaining("Entry 2 of ADMIN_GITHUB_USERS"),
    });
    expect(JSON.stringify(allowlist)).not.toContain("octocat");
  });

  it("refuses the old login-only setting instead of reading it", () => {
    const settings = settingsOf(
      { ...GITHUB, ADMIN_GITHUB_LOGINS: "weiii576", ADMIN_GITHUB_USERS: OWNER_ENTRY },
      "production",
    );
    expect(settings.allowlist).toEqual({
      kind: "malformed",
      problem: expect.stringContaining("ADMIN_GITHUB_LOGINS is no longer read"),
    });
    expect(accessOfSession(settings, githubSession("weiii576", 4242))).toEqual({
      kind: "anonymous",
    });
  });
});

describe("the GitHub provider", () => {
  it("is off until both the id and the secret are set", () => {
    expect(settingsOf({ AUTH_GITHUB_ID: "client-id" }).github).toBeNull();
    expect(settingsOf(GITHUB).github).toEqual({
      clientId: "client-id",
      clientSecret: "client-secret",
    });
  });
});

describe("the development sign-in", () => {
  const env = { ...GITHUB, ADMIN_GITHUB_USERS: OWNER_ENTRY, ADMIN_DEV_LOGIN: "weiii576" };

  it("is on under a development server for an allowlisted login", () => {
    const settings = settingsOf(env, "development");
    expect(settings.developmentLogin).toBe("weiii576");
    expect(providerIds(settings)).toEqual(["github", DEVELOPMENT_PROVIDER]);
  });

  it.each([
    ["unset", undefined],
    ["empty", ""],
    ["test", "test"],
    ["staging", "staging"],
    ["Production", "Production"],
    ["production", "production"],
    ["Development", "Development"],
  ])("is off when NODE_ENV is %s", (_label, nodeEnv) => {
    const settings = settingsOf(env, nodeEnv);
    expect(settings.developmentLogin).toBeNull();
    expect(providerIds(settings)).toEqual(["github"]);
    expect(
      resolveAccess(settings, { login: "weiii576", provider: "development" }),
    ).toEqual({ kind: "anonymous" });
    expect(
      authConfig(settings).callbacks?.signIn?.({
        user: { id: "1" },
        account: { provider: DEVELOPMENT_PROVIDER, providerAccountId: "1", type: "credentials" },
      }),
    ).toBe(false);
  });

  it("ignores a NODE_ENV entry in the environment record it is handed", () => {
    expect(settingsOf({ ...env, NODE_ENV: "development" }, "staging").developmentLogin).toBeNull();
  });

  it("is off when ADMIN_DEV_LOGIN is unset or not a GitHub login", () => {
    expect(
      settingsOf({ ...GITHUB, ADMIN_GITHUB_USERS: OWNER_ENTRY }, "development").developmentLogin,
    ).toBeNull();
    expect(
      settingsOf({ ...env, ADMIN_DEV_LOGIN: "not a login" }, "development").developmentLogin,
    ).toBeNull();
  });

  it("is off for a login that is not on the allowlist", () => {
    const settings = settingsOf({ ...env, ADMIN_DEV_LOGIN: "stranger" }, "development");
    expect(settings.developmentLogin).toBeNull();
    expect(providerIds(settings)).toEqual(["github"]);
    expect(
      resolveAccess(settings, { login: "stranger", provider: "development" }),
    ).toEqual({ kind: "anonymous" });
  });

  it("is off when the allowlist is malformed", () => {
    const settings = settingsOf({ ...env, ADMIN_GITHUB_USERS: "weiii576" }, "development");
    expect(settings.developmentLogin).toBeNull();
    expect(providerIds(settings)).toEqual([]);
  });

  it("marks its session so the UI can label it", () => {
    expect(
      resolveAccess(settingsOf(env, "development"), {
        login: "weiii576",
        provider: "development",
      }),
    ).toEqual({ kind: "admin", login: "weiii576", development: true });
  });
});

describe("who may use the admin console", () => {
  const settings = settingsOf({ ...GITHUB, ADMIN_GITHUB_USERS: OWNER_ENTRY }, "production");

  it("treats a visitor without a session as anonymous", () => {
    expect(resolveAccess(settings, null)).toEqual({ kind: "anonymous" });
    expect(accessOfSession(settings, null)).toEqual({ kind: "anonymous" });
    expect(accessOfSession(settings, { user: { name: "weiii576" } })).toEqual({
      kind: "anonymous",
    });
  });

  it("treats a session issued before ids were recorded as signed out", () => {
    expect(
      accessOfSession(settings, { identity: { login: "weiii576", provider: "github" } }),
    ).toEqual({ kind: "anonymous" });
  });

  it("lets the allowlisted login with the allowlisted id in, whatever its letter case", () => {
    expect(accessOfSession(settings, githubSession("Weiii576", 4242))).toEqual({
      kind: "admin",
      login: "Weiii576",
      development: false,
    });
  });

  it("refuses the allowlisted login when its id is someone else's", () => {
    expect(accessOfSession(settings, githubSession("weiii576", 999))).toEqual({
      kind: "forbidden",
      login: "weiii576",
      githubId: 999,
    });
  });

  it("refuses the allowlisted id after its login was renamed", () => {
    expect(accessOfSession(settings, githubSession("renamed", 4242))).toEqual({
      kind: "forbidden",
      login: "renamed",
      githubId: 4242,
    });
  });

  it("refuses a pair assembled from two different allowlist entries", () => {
    const two = settingsOf({ ...GITHUB, ADMIN_GITHUB_USERS: "weiii576:4242,octocat:583231" });
    expect(accessOfSession(two, githubSession("weiii576", 583231)).kind).toBe("forbidden");
  });

  it("refuses everyone when the allowlist is empty", () => {
    expect(accessOfSession(settingsOf(GITHUB), githubSession("weiii576", 4242))).toEqual({
      kind: "forbidden",
      login: "weiii576",
      githubId: 4242,
    });
  });
});

describe("GitHub sign-in", () => {
  const settings = settingsOf({ ...GITHUB, ADMIN_GITHUB_USERS: OWNER_ENTRY }, "production");
  const callbacks = authConfig(settings).callbacks;
  const account = { provider: "github", providerAccountId: "4242", type: "oauth" } as const;

  function signIn(profile: Record<string, unknown>) {
    return callbacks?.signIn?.({ user: { id: "1" }, account, profile });
  }

  it("issues a session only when GitHub reports the allowlisted login and id together", () => {
    expect(signIn({ login: "weiii576", id: 4242 })).toBe(true);
    expect(signIn({ login: "weiii576", id: 999 })).toBe(false);
    expect(signIn({ login: "stranger", id: 4242 })).toBe(false);
    expect(signIn({ login: "weiii576" })).toBe(false);
    expect(signIn({ login: "weiii576", id: "4242" })).toBe(false);
    expect(signIn({})).toBe(false);
  });

  it("carries the GitHub id from the profile into the session", async () => {
    const profile: Record<string, unknown> = { login: "weiii576", id: 4242 };
    const token = await callbacks?.jwt?.({ token: {}, user: { id: "1" }, account, profile });
    const session = await callbacks?.session?.({
      session: { user: { id: "1" }, expires: "2027-01-01T00:00:00Z" },
      token: token ?? {},
    } as never);
    expect(accessOfSession(settings, session)).toEqual({
      kind: "admin",
      login: "weiii576",
      development: false,
    });
  });
});

describe("the gate in front of /admin", () => {
  it("sends an anonymous page request to the sign-in page", () => {
    expect(gateDecision({ kind: "anonymous" }, "GET")).toEqual({
      kind: "redirect",
      path: "/admin/sign-in",
    });
  });

  it("refuses an anonymous state-changing request outright", () => {
    expect(gateDecision({ kind: "anonymous" }, "POST")).toEqual({ kind: "refuse", status: 401 });
  });

  it("refuses a signed-in login that is not allowed", () => {
    const stranger = { kind: "forbidden", login: "stranger", githubId: 7 } as const;
    expect(gateDecision(stranger, "GET")).toEqual({
      kind: "redirect",
      path: "/admin/sign-in?error=AccessDenied",
    });
    expect(gateDecision(stranger, "POST")).toEqual({ kind: "refuse", status: 403 });
  });

  it("lets an admin through", () => {
    const admin = { kind: "admin", login: "weiii576", development: false } as const;
    expect(gateDecision(admin, "GET")).toEqual({ kind: "pass" });
    expect(gateDecision(admin, "POST")).toEqual({ kind: "pass" });
  });
});
