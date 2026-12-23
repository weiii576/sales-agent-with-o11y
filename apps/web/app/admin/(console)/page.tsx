import { Suspense } from "react";

import { OverviewPanel } from "@/components/admin/overview";
import { LoadFailure, Loading, PageHeading } from "@/components/admin/parts";
import { readLinkHosts } from "@/lib/admin/links";
import { adminApi, requireAdmin } from "@/lib/admin/session";

async function Overview() {
  const admin = await requireAdmin();
  const api = adminApi();
  const [overview, cases] = await Promise.all([api.overview(admin), api.cases(admin)]);
  if (!overview.ok) return <LoadFailure failure={overview.failure} />;
  if (!cases.ok) return <LoadFailure failure={cases.failure} />;
  return (
    <OverviewPanel
      overview={overview.data}
      cases={cases.data.cases}
      linkHosts={readLinkHosts(process.env)}
    />
  );
}

export default function OverviewPage() {
  return (
    <>
      <PageHeading
        title="總覽"
        description="答錯的案例從被發現到修好的進度。每個數字都寫明是從幾個案例算出來的。"
      />
      <Suspense fallback={<Loading />}>
        <Overview />
      </Suspense>
    </>
  );
}
