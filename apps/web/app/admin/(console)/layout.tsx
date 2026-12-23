import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Suspense } from "react";

import { AdminNav } from "@/components/admin/nav";
import { SignedInAs } from "@/components/admin/signed-in-as";

export const metadata: Metadata = {
  title: "後台｜極光數位客服示範",
  robots: { index: false, follow: false },
};

export default function AdminLayout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-full">
      <header className="sticky top-0 z-10 border-b bg-background/95 backdrop-blur">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <p className="text-sm font-semibold tracking-tight">修正迴圈後台</p>
          <Suspense fallback={null}>
            <SignedInAs />
          </Suspense>
          <Suspense fallback={null}>
            <AdminNav />
          </Suspense>
        </div>
      </header>
      <main className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:py-8">
        {children}
      </main>
    </div>
  );
}
