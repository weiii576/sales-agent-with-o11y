"use client";

import { useState, useTransition } from "react";

export function useAdminAction<State>(
  action: (state: State, formData: FormData) => Promise<State>,
  idle: State,
  interrupted: State,
): readonly [State, (formData: FormData) => void, boolean] {
  const [state, setState] = useState(idle);
  const [pending, startTransition] = useTransition();
  function run(formData: FormData) {
    startTransition(async () => {
      try {
        setState(await action(state, formData));
      } catch {
        setState(interrupted);
      }
    });
  }
  return [state, run, pending];
}
