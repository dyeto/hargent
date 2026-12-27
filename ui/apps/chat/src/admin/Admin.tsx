import { ArrowLeft, Bot, Cpu, Gauge, Plug, Users as UsersIcon } from "lucide-react";
import { useEffect } from "react";
import { go } from "../lib/router";
import { AgentForm, AgentList } from "./Agents";
import { McpServerForm, McpServerList } from "./McpServers";
import { ProviderForm, ProviderList } from "./Models";
import { Usage } from "./Usage";
import { Users } from "./Users";

const SECTIONS = [
  { path: "/admin/agents", label: "Agents", icon: Bot },
  { path: "/admin/mcp-servers", label: "MCP servers", icon: Plug },
  { path: "/admin/models", label: "Models", icon: Cpu },
  { path: "/admin/users", label: "Users", icon: UsersIcon },
  { path: "/admin/usage", label: "Usage", icon: Gauge },
];

/** Admin console: `/admin/<section>`, `/admin/<section>/new`, `/admin/<section>/<name>`. */
export function Admin({ path }: { path: string }) {
  const [, , section, item] = path.split("/").map(decodeURIComponent);

  useEffect(() => {
    if (!section) go("/admin/agents");
  }, [section]);

  const content = () => {
    const name = item === "new" ? undefined : item;
    switch (section) {
      case "agents":
        return item ? <AgentForm key={item} name={name} /> : <AgentList />;
      case "mcp-servers":
        return item ? <McpServerForm key={item} name={name} /> : <McpServerList />;
      case "models":
        return item ? <ProviderForm key={item} name={name} /> : <ProviderList />;
      case "users":
        return <Users />;
      case "usage":
        return <Usage />;
      default:
        return null;
    }
  };

  return (
    <div className="flex h-full">
      <aside className="flex w-56 shrink-0 flex-col bg-zinc-50" aria-label="Settings sections">
        <div className="px-5 py-3 font-semibold">Settings</div>
        <nav className="flex-1 space-y-0.5 px-3">
          {SECTIONS.map((s) => (
            <button
              key={s.path}
              className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-zinc-200 ${
                path.startsWith(s.path) ? "bg-zinc-200 font-medium" : ""
              }`}
              onClick={() => go(s.path)}
            >
              <s.icon className="size-4" /> {s.label}
            </button>
          ))}
        </nav>
        <div className="border-t border-zinc-200 p-3">
          <button className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-zinc-200" onClick={() => go("/")}>
            <ArrowLeft className="size-4" /> Back to chat
          </button>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-6 py-8">{content()}</div>
      </main>
    </div>
  );
}
