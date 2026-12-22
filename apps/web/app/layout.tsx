import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { TooltipProvider } from "@/components/ui/tooltip";

import "./globals.css";

export const metadata: Metadata = {
  title: "極光數位 線上客服（作品集示範）",
  description:
    "虛構 3C 商店的銷售客服示範。公司與商品皆為虛構，部分答案刻意寫錯，用來展示錯誤如何被發現與修正。",
};

export const viewport: Viewport = {
  colorScheme: "dark",
  themeColor: "#0a0a0a",
};

export default function RootLayout({
  children,
}: {
  children: ReactNode;
}) {
  return (
    <html lang="zh-Hant-TW" className="dark h-full antialiased">
      <body className="h-full">
        <TooltipProvider>{children}</TooltipProvider>
      </body>
    </html>
  );
}
