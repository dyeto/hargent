import type { ToolInfo } from "@hargent/react";
import { createContext, useContext } from "react";

/** Tool display info of the open thread's agent, by model-facing name. */
export const ToolsContext = createContext<Record<string, ToolInfo>>({});

export type ToolLabel = { title: string; server: string | null };

/** Readable name: the tool's title, else its name without the server prefix, in sentence case. */
export function useToolLabel(name: string): ToolLabel {
  const info = useContext(ToolsContext)[name];
  return toolLabel(name, info);
}

export function toolLabel(name: string, info?: ToolInfo): ToolLabel {
  const server = info?.server ?? (name.includes("__") ? name.split("__")[0]! : null);
  if (info?.title) return { title: info.title, server };
  const bare = server && name.startsWith(`${server}__`) ? name.slice(server.length + 2) : name;
  const words = bare.replace(/[_-]+/g, " ").trim();
  return { title: words.charAt(0).toUpperCase() + words.slice(1), server };
}
