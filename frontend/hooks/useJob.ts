"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/services/api";
import type { Execution, JobStarted } from "@/types";

/** Starts a background automation job and polls its execution record until it finishes. */
export function useJob(onDone?: (ex: Execution) => void) {
  const [execution, setExecution] = useState<Execution | null>(null);
  const [running, setRunning] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);

  const poll = useCallback(async (id: string) => {
    try {
      const ex = await api.execution(id);
      setExecution(ex);
      if (ex.execution_status === "running") {
        timer.current = setTimeout(() => poll(id), 1500);
      } else {
        setRunning(false);
        doneRef.current?.(ex);
      }
    } catch {
      timer.current = setTimeout(() => poll(id), 3000);
    }
  }, []);

  const start = useCallback(
    async (starter: () => Promise<JobStarted>) => {
      setRunning(true);
      setExecution(null);
      try {
        const job = await starter();
        poll(job.execution_id);
        return job;
      } catch (e) {
        setRunning(false);
        throw e;
      }
    },
    [poll],
  );

  return { execution, running, start, reset: () => setExecution(null) };
}
