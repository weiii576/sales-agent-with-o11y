"use server";

import { refresh } from "next/cache";
import { redirect } from "next/navigation";

import type {
  KnowledgeSearchState,
  ReviewActionState,
  SpotCheckState,
} from "@/lib/admin/review-action";
import {
  performKnowledgeSearch,
  performReview,
  performSpotCheck,
} from "@/lib/admin/review-action";
import { adminApi, currentAccess } from "@/lib/admin/session";

export async function submitReview(
  _previous: ReviewActionState,
  formData: FormData,
): Promise<ReviewActionState> {
  const state = await performReview(await currentAccess(), adminApi(), formData);
  if (state.status === "done") refresh();
  return state;
}

export async function searchKnowledge(
  _previous: KnowledgeSearchState,
  formData: FormData,
): Promise<KnowledgeSearchState> {
  return performKnowledgeSearch(await currentAccess(), adminApi(), formData);
}

export async function openSpotCheck(): Promise<SpotCheckState> {
  const state = await performSpotCheck(await currentAccess(), adminApi());
  if (state.status === "found") redirect(`/admin/reviews/${state.runId}`);
  return state;
}
