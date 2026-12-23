import { describe, expect, it } from "vitest";

import type { AuthSettings } from "./access";
import { accessOfSession, readAuthSettings, resolveAccess } from "./access";
import { authConfig, DEVELOPMENT_PROVIDER } from "./auth-config";
import { gateDecision } from "./gate";

const GITHUB = { AUTH_GITHUB_ID: "client-id", AUTH_GITHUB_SECRET: "client-secret" };

function settingsOf(env: Record<string, string>): AuthSettings {
  return readAuthSettings(env);
}

function providerIds(settings: AuthSettings): string[] {
  return authConfig(settings).providers.map((provider) => {
    const resolved = typeof provider === "function" ? provider() : provider;
    return String(resolved.options?.id ?? resolved.id);
  });
}

describe("auth settings from the environment", () => {
  it("reads the allowlist without case or spacing differences", () => {
    const settings = settingsOf({ ADMIN_GITHUB_LOGINS: " Weiii576 , octocat,,not a login" });
    expect([...settings.allowedLogins]).toEqual(["weiii576", "octocat"]);
  });

  it("has no GitHub provider until both the id and the secret are set", () => {
    expect(settingsOf({ AUTH_GITHUB_ID: "client-id" }).github).toBeNull();
    expect(settingsOf(GITHUB).github).toEqual({
      clientId: "client-id",
      clientSecret: "client-secret",
    });
  });

  it("enables the development sign-in only when ADMIN_DEV_LOGIN is set", () => {
    expect(settingsOf({ NODE_ENV: "development" }).developmentLogin).toBeNull();
    expect(
      settingsOf({ NODE_ENV: "development", ADMIN_DEV_LOGIN: "weiii576" }).developmentLogin,
    ).toBe("weiii576");
  });

  it("never enables the development sign-in when NODE_ENV is production", () => {
    const settings = settingsOf({
      ...GITHUB,
      NODE_ENV: "production",
      ADMIN_DEV_LOGIN: "weiii576",
      ADMIN_GITHUB_LOGINS: "weiii576",
    });
    expect(settings.developmentLogin).toBeNull();
    expect(providerIds(settings)).toEqual(["github"]);
  });

  it("offers the development provider outside production", () => {
    const settings = settingsOf({ NODE_ENV: "development", ADMIN_DEV_LOGIN: "weiii576" });
    expect(providerIds(settings)).toEqual([DEVELOPMENT_PROVIDER]);
  });

  it("ignores a development login that is not a GitHub login", () => {
    expect(
      settingsOf({ NODE_ENV: "development", ADMIN_DEV_LOGIN: "not a login" }).developmentLogin,
    ).toBeNull();
  });
});

describe("who may use the admin console", () => {
  const settings = settingsOf({ ...GITHUB, ADMIN_GITHUB_LOGINS: "weiii576" });

  it("treats a visitor without a session as anonymous", () => {
    expect(resolveAccess(settings, null)).toEqual({ kind: "anonymous" });
    expect(accessOfSession(settings, null)).toEqual({ kind: "anonymous" });
    expect(accessOfSession(settings, { user: { name: "weiii576" } })).toEqual({
      kind: "anonymous",
    });
  });

  it("refuses a GitHub login that is not on the allowlist", () => {
    expect(
      accessOfSession(settings, { identity: { login: "stranger", provider: "github" } }),
    ).toEqual({ kind: "forbidden", login: "stranger" });
  });

  it("refuses everyone when the allowlist is empty", () => {
    expect(
      resolveAccess(settingsOf(GITHUB), { login: "weiii576", provider: "github" }),
    ).toEqual({ kind: "forbidden", login: "weiii576" });
  });

  it("lets an allowlisted GitHub login in, whatever its letter case", () => {
    expect(
      accessOfSession(settings, { identity: { login: "Weiii576", provider: "github" } }),
    ).toEqual({ kind: "admin", login: "Weiii576", development: false });
  });

  it("marks a development session so the UI can label it", () => {
    const development = settingsOf({ NODE_ENV: "development", ADMIN_DEV_LOGIN: "weiii576" });
    expect(
      resolveAccess(development, { login: "weiii576", provider: "development" }),
    ).toEqual({ kind: "admin", login: "weiii576", development: true });
  });

  it("does not honor a development session in production, even for an allowlisted login", () => {
    const production = settingsOf({
      NODE_ENV: "production",
      ADMIN_DEV_LOGIN: "weiii576",
      ADMIN_GITHUB_LOGINS: "weiii576",
    });
    expect(
      resolveAccess(production, { login: "weiii576", provider: "development" }),
    ).toEqual({ kind: "anonymous" });
  });
});

describe("GitHub sign-in", () => {
  const settings = settingsOf({ ...GITHUB, ADMIN_GITHUB_LOGINS: "weiii576" });
  const callbacks = authConfig(settings).callbacks;

  function signIn(provider: string, profile: Record<string, unknown>) {
    return callbacks?.signIn?.({
      user: { id: "1" },
      account: { provider, providerAccountId: "1", type: "oauth" },
      profile,
    });
  }

  it("issues a session only to an allowlisted login", () => {
    expect(signIn("github", { login: "weiii576" })).toBe(true);
    expect(signIn("github", { login: "stranger" })).toBe(false);
    expect(signIn("github", {})).toBe(false);
  });

  it("refuses the development provider when it is not enabled", () => {
    expect(signIn(DEVELOPMENT_PROVIDER, {})).toBe(false);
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
    const stranger = { kind: "forbidden", login: "stranger" } as const;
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
