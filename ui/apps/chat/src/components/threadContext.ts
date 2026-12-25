import type { HargentThread } from "@hargent/react";
import { createContext, useContext } from "react";

export const ThreadContext = createContext<HargentThread | null>(null);

export function useThread(): HargentThread {
  const ctx = useContext(ThreadContext);
  if (!ctx) throw new Error("useThread outside ThreadContext");
  return ctx;
}
