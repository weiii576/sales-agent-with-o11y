import { notFound } from "next/navigation";
import { Suspense } from "react";
import { z } from "zod";

import { LoadFailure, Loading } from "@/components/admin/parts";
import { ReviewForm } from "@/components/admin/review-form";
import { ReviewTurnView } from "@/components/admin/review-turn";
import { readLinkHosts } from "@/lib/admin/links";
import { adminApi, requireAdmin } from "@/lib/admin/session";

import { searchKnowledge, submitReview } from "../actions";

type Params = Promise<{ runId: string }>;

async function Turn({ params }: { params: Params }) {
  const admin = await requireAdmin();
  const runId = z.uuid().safeParse((await params).runId);
  if (!runId.success) notFound();
  const turn = await adminApi().reviewTurn(admin, runId.data);
  if (turn.ok) {
    return (
      <ReviewTurnView turn={turn.data} linkHosts={readLinkHosts(process.env)}>
        <ReviewForm
          key={turn.data.run_id}
          runId={turn.data.run_id}
          retrievedDocIds={turn.data.retrieved_doc_ids}
          caseState={turn.data.case_state}
          reviewed={turn.data.reviews.length > 0}
          signedInAs={admin.login}
          submit={submitReview}
          search={searchKnowledge}
        />
      </ReviewTurnView>
    );
  }
  if (turn.failure === "not_found") notFound();
  return <LoadFailure failure={turn.failure} />;
}

export default function ReviewTurnPage({ params }: { params: Params }) {
  return (
    <Suspense fallback={<Loading />}>
      <Turn params={params} />
    </Suspense>
  );
}
