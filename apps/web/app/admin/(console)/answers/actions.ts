"use server";

import { refresh } from "next/cache";

import type { AnswerActionState } from "@/lib/admin/answer-action";
import { performAnswerAction } from "@/lib/admin/answer-action";
import { adminApi, currentAccess } from "@/lib/admin/session";

export async function changeAnswer(
  _previous: AnswerActionState,
  formData: FormData,
): Promise<AnswerActionState> {
  const state = await performAnswerAction(await currentAccess(), adminApi(), formData);
  refresh();
  return state;
}
