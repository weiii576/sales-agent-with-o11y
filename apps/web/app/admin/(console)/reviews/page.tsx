import { Suspense } from "react";

import { LoadFailure, Loading, PageHeading } from "@/components/admin/parts";
import { ReviewQueueView } from "@/components/admin/review-queue";
import { adminApi, requireAdmin } from "@/lib/admin/session";

import { openSpotCheck } from "./actions";

async function Reviews() {
  const admin = await requireAdmin();
  const queue = await adminApi().reviews(admin);
  if (!queue.ok) return <LoadFailure failure={queue.failure} />;
  return <ReviewQueueView queue={queue.data} spotCheck={openSpotCheck} />;
}

export default function ReviewsPage() {
  return (
    <>
      <PageHeading
        title="待審核"
        description="被標記的對話在這裡判定有沒有答錯、錯在哪一類。判成答錯就會開案例。"
      />
      <Suspense fallback={<Loading />}>
        <Reviews />
      </Suspense>
    </>
  );
}
