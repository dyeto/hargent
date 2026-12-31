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
  if (name === LOAD_TOOLSET) return { title: "Load tools", server: null };
  const server = info?.server ?? (name.includes("__") ? name.split("__")[0]! : null);
  if (info?.title) return { title: info.title, server };
  const bare = server && name.startsWith(`${server}__`) ? name.slice(server.length + 2) : name;
  const words = bare.replace(/[_-]+/g, " ").trim();
  return { title: words.charAt(0).toUpperCase() + words.slice(1), server };
}

export const LOAD_TOOLSET = "load_toolset";

/** What a `load_toolset` call did, from its result: "gmail: 12 tools loaded", "github: page 1 of 4". */
export function toolsetSummary(args: unknown, result: unknown): string | null {
  const toolset = args && typeof args === "object" ? (args as { toolset?: unknown }).toolset : null;
  if (typeof toolset !== "string") return null;
  if (typeof result !== "string") return toolset;
  const loaded = /^Loaded (?:\S+'s )?(\d+) tools?\b/.exec(result);
  if (loaded) return `${toolset}: ${loaded[1]} ${loaded[1] === "1" ? "tool" : "tools"} loaded`;
  const page = /\bPage (\d+)\/(\d+):/.exec(result);
  if (page) return `${toolset}: page ${page[1]} of ${page[2]}`;
  const listed = /^\S+ has (\d+) tools, too many/.exec(result);
  if (listed) return `${toolset}: ${listed[1]} tools listed`;
  if (result.startsWith("Already loaded")) return `${toolset}: already loaded`;
  return toolset;
}

/** The skill whose instructions a `read_file` call reads (`/skills/<name>/SKILL.md`), else null. */
export function skillRead(name: string, args: unknown): string | null {
  if (name !== "read_file" || !args || typeof args !== "object") return null;
  const path = (args as { file_path?: unknown }).file_path;
  const match = typeof path === "string" ? /^\/skills\/([a-z0-9][a-z0-9-]*)\/SKILL\.md$/.exec(path) : null;
  return match ? match[1]! : null;
}
