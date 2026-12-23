import { Button } from "@/components/ui/button";
import { signOut } from "@/lib/admin/auth";
import { SIGN_IN_PATH } from "@/lib/admin/auth-config";
import { currentAccess } from "@/lib/admin/session";

async function signOutOfAdmin() {
  "use server";
  await signOut({ redirectTo: SIGN_IN_PATH });
}

export function DevelopmentSignInMark() {
  return (
    <span className="inline-flex h-6 items-center rounded-md border border-attention/60 px-2 text-xs font-medium whitespace-nowrap text-attention">
      開發用登入，未經 GitHub
    </span>
  );
}

export async function SignedInAs() {
  const access = await currentAccess();
  if (access.kind !== "admin") return null;
  return (
    <div className="ml-auto flex flex-wrap items-center justify-end gap-2 sm:order-last">
      {access.development ? <DevelopmentSignInMark /> : null}
      <span className="font-mono text-xs text-muted-foreground">{access.login}</span>
      <form action={signOutOfAdmin}>
        <Button type="submit" size="xs" variant="outline">
          登出
        </Button>
      </form>
    </div>
  );
}
