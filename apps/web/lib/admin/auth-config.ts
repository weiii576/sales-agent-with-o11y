import type { NextAuthConfig } from "next-auth";
import Credentials from "next-auth/providers/credentials";
import GitHub from "next-auth/providers/github";
import { z } from "zod";

import type { AuthSettings } from "./access";
import { isAllowedGithubUser } from "./access";

export const AUTH_BASE_PATH = "/admin/auth";
export const SIGN_IN_PATH = "/admin/sign-in";
export const ACCESS_DENIED_PATH = `${SIGN_IN_PATH}?error=AccessDenied`;
export const DEVELOPMENT_PROVIDER = "development";
const SESSION_SECONDS = 8 * 60 * 60;

const githubProfileSchema = z
  .object({ login: z.string().min(1), id: z.number().int().positive() })
  .transform((profile) => ({ login: profile.login, githubId: profile.id }));

function providers(settings: AuthSettings): NextAuthConfig["providers"] {
  const enabled: NextAuthConfig["providers"] = [];
  if (settings.github !== null) {
    enabled.push(GitHub(settings.github));
  }
  const developmentLogin = settings.developmentLogin;
  if (developmentLogin !== null) {
    enabled.push(
      Credentials({
        id: DEVELOPMENT_PROVIDER,
        name: "development",
        credentials: {},
        authorize: () => ({
          id: `${DEVELOPMENT_PROVIDER}:${developmentLogin}`,
          name: developmentLogin,
        }),
      }),
    );
  }
  return enabled;
}

export function authConfig(settings: AuthSettings): NextAuthConfig {
  return {
    basePath: AUTH_BASE_PATH,
    session: { strategy: "jwt", maxAge: SESSION_SECONDS },
    pages: { signIn: SIGN_IN_PATH, error: SIGN_IN_PATH },
    providers: providers(settings),
    callbacks: {
      signIn({ account, profile }) {
        if (account?.provider === DEVELOPMENT_PROVIDER) {
          return settings.developmentLogin !== null;
        }
        const github = githubProfileSchema.safeParse(profile);
        return (
          account?.provider === "github" &&
          github.success &&
          isAllowedGithubUser(settings, github.data)
        );
      },
      jwt({ token, account, profile }) {
        if (account?.provider === DEVELOPMENT_PROVIDER) {
          token.login = settings.developmentLogin;
          token.githubId = undefined;
          token.provider = DEVELOPMENT_PROVIDER;
        } else if (account?.provider === "github") {
          const github = githubProfileSchema.parse(profile);
          token.login = github.login;
          token.githubId = github.githubId;
          token.provider = "github";
        }
        return token;
      },
      session({ session, token }) {
        return {
          ...session,
          identity: { login: token.login, githubId: token.githubId, provider: token.provider },
        };
      },
    },
  };
}
