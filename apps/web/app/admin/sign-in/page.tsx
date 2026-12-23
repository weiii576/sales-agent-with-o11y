import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { Loading } from "@/components/admin/parts";
import { DevelopmentSignInMark } from "@/components/admin/signed-in-as";
import { Button } from "@/components/ui/button";
import { signIn, signOut } from "@/lib/admin/auth";
import { DEVELOPMENT_PROVIDER, SIGN_IN_PATH } from "@/lib/admin/auth-config";
import { currentAccess } from "@/lib/admin/session";
import { authSettings } from "@/lib/admin/settings";

export const metadata: Metadata = {
  title: "登入後台｜極光數位客服示範",
  robots: { index: false, follow: false },
};

async function signInWithGithub() {
  "use server";
  await signIn("github", { redirectTo: "/admin" });
}

async function signInForDevelopment() {
  "use server";
  await signIn(DEVELOPMENT_PROVIDER, { redirectTo: "/admin" });
}

async function signOutOfAdmin() {
  "use server";
  await signOut({ redirectTo: SIGN_IN_PATH });
}

const ERROR_COPY: Readonly<Record<string, string>> = {
  AccessDenied: "這個 GitHub 帳號不在後台的允許名單內。帳號名稱與數字 id 都要相符。",
  Configuration: "登入設定有問題，請檢查伺服器的環境變數。",
};

async function SignInOptions({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[] }>;
}) {
  const access = await currentAccess();
  if (access.kind === "admin") redirect("/admin");
  const { error } = await searchParams;
  const settings = authSettings();
  if (settings.allowlist.kind === "malformed") {
    return (
      <div role="alert" className="space-y-2 rounded-md border border-destructive/50 px-3 py-2 text-sm leading-6">
        <p>允許名單的設定有錯，所以現在沒有人可以登入後台。</p>
        <p className="font-mono text-xs break-words">{settings.allowlist.problem}</p>
        <p className="text-muted-foreground">
          修正方式寫在 README 的「後台」一節。改完之後要重新啟動網頁。
        </p>
      </div>
    );
  }
  const denied = access.kind === "forbidden" ? "AccessDenied" : error;
  return (
    <div className="space-y-4">
      {typeof denied === "string" ? (
        <p role="alert" className="rounded-md border border-destructive/50 px-3 py-2 text-sm">
          {ERROR_COPY[denied] ?? "登入沒有完成，請再試一次。"}
        </p>
      ) : null}
      {access.kind === "forbidden" ? (
        <form action={signOutOfAdmin} className="space-y-2">
          <p className="text-sm text-muted-foreground">
            目前登入的帳號是{" "}
            <span className="font-mono">
              {access.login}:{access.githubId}
            </span>
            。
          </p>
          <Button type="submit" variant="outline" className="w-full">
            登出，換一個帳號
          </Button>
        </form>
      ) : null}
      {settings.github ? (
        <form action={signInWithGithub}>
          <Button type="submit" className="w-full">
            用 GitHub 登入
          </Button>
        </form>
      ) : (
        <p className="text-sm leading-6 text-muted-foreground">
          GitHub 登入還沒有設定。設定方式寫在 README 的「後台」一節。
        </p>
      )}
      {settings.developmentLogin ? (
        <form action={signInForDevelopment} className="space-y-2 border-t pt-4">
          <DevelopmentSignInMark />
          <p className="text-sm leading-6 text-muted-foreground">
            這台伺服器設定了 <span className="font-mono">ADMIN_DEV_LOGIN</span>
            ，可以不經 GitHub 直接以{" "}
            <span className="font-mono">{settings.developmentLogin}</span>{" "}
            的身分登入。正式環境不會出現這個選項。
          </p>
          <Button type="submit" variant="outline" className="w-full">
            以 {settings.developmentLogin} 登入（開發用）
          </Button>
        </form>
      ) : null}
    </div>
  );
}

export default function SignInPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string | string[] }>;
}) {
  return (
    <main className="mx-auto flex min-h-full max-w-sm flex-col justify-center gap-6 px-4 py-10">
      <header className="space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">登入後台</h1>
        <p className="text-sm leading-6 text-muted-foreground">
          後台只開放給允許名單內的 GitHub 帳號。聊天頁不需要登入。
        </p>
      </header>
      <Suspense fallback={<Loading />}>
        <SignInOptions searchParams={searchParams} />
      </Suspense>
    </main>
  );
}
