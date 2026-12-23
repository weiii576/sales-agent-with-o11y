import Link from "next/link";

import { EmptyState, FOCUS_RING } from "@/components/admin/parts";

export default function AdminNotFound() {
  return (
    <EmptyState title="找不到這一頁">
      這個案例可能不存在，或是網址不完整。回到{" "}
      <Link href="/admin/cases" className={`underline underline-offset-4 ${FOCUS_RING}`}>
        所有案例
      </Link>
      。
    </EmptyState>
  );
}
