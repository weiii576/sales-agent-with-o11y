import { Suspense } from "react";

import { CaseTable } from "@/components/admin/case-table";
import { LoadFailure, Loading, PageHeading } from "@/components/admin/parts";
import { adminApi, requireAdmin } from "@/lib/admin/session";

async function Cases() {
  const admin = await requireAdmin();
  const cases = await adminApi().cases(admin);
  if (!cases.ok) return <LoadFailure failure={cases.failure} />;
  return <CaseTable cases={cases.data.cases} now={new Date().toISOString()} />;
}

export default function CasesPage() {
  return (
    <>
      <PageHeading
        title="案例"
        description="每個被審核者確認答錯的對話是一個案例。失敗類型在「待審核」頁判定，這裡呈現修正的進度。"
      />
      <Suspense fallback={<Loading />}>
        <Cases />
      </Suspense>
    </>
  );
}
