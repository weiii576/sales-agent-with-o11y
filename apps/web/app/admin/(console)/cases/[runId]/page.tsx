import { notFound } from "next/navigation";
import { Suspense } from "react";
import { z } from "zod";

import { CaseDetailView } from "@/components/admin/case-detail";
import { LoadFailure, Loading } from "@/components/admin/parts";
import { readLinkHosts } from "@/lib/admin/links";
import { adminApi, requireAdmin } from "@/lib/admin/session";

type Params = Promise<{ runId: string }>;

async function Case({ params }: { params: Params }) {
  const admin = await requireAdmin();
  const runId = z.uuid().safeParse((await params).runId);
  if (!runId.success) notFound();
  const detail = await adminApi().caseDetail(admin, runId.data);
  if (detail.ok) {
    return (
      <CaseDetailView
        detail={detail.data}
        now={new Date().toISOString()}
        linkHosts={readLinkHosts(process.env)}
      />
    );
  }
  if (detail.failure === "not_found") notFound();
  return <LoadFailure failure={detail.failure} />;
}

export default function CasePage({ params }: { params: Params }) {
  return (
    <Suspense fallback={<Loading />}>
      <Case params={params} />
    </Suspense>
  );
}
