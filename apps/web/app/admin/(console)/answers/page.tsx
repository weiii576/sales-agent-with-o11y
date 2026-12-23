import { Suspense } from "react";

import { AnswerBoard } from "@/components/admin/answer-board";
import { LoadFailure, Loading, PageHeading } from "@/components/admin/parts";
import { adminApi, requireAdmin } from "@/lib/admin/session";

import { changeAnswer } from "./actions";

async function Answers() {
  const admin = await requireAdmin();
  const answers = await adminApi().answers(admin);
  if (!answers.ok) return <LoadFailure failure={answers.failure} />;
  return (
    <AnswerBoard
      answers={answers.data.answers}
      action={changeAnswer}
      signedInAs={admin.login}
    />
  );
}

export default function AnswersPage() {
  return (
    <>
      <PageHeading
        title="問答"
        description="知識庫沒寫到的問題，由修正流程起草成問答。核准之後才會進 index，顧客才問得到。"
      />
      <Suspense fallback={<Loading />}>
        <Answers />
      </Suspense>
    </>
  );
}
