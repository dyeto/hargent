import { ArrowLeft, Bot, CircleUser, Clock, Cpu, Gauge, KeyRound, Link2, Package, Plug, Share2, BookOpenText, UsersRound, Users as UsersIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { client } from "../client";
import { go } from "../lib/router";
import { Account } from "./Account";
import { AgentForm, AgentList } from "./Agents";
import { Connections } from "./Connections";
import { McpServerForm, McpServerList } from "./McpServers";
import { Groups } from "./Groups";
import { ProviderForm, ProviderList } from "./Models";
import { SharedLinks } from "./SharedLinks";
import { Plugins } from "./Plugins";
import { AdminSchedules } from "./Schedules";
import { SignIn } from "./SignIn";
import { SkillList, SkillPage } from "./Skills";
import { Usage } from "./Usage";
import { Users } from "./Users";

const SECTIONS = [
  { path: "/settings/account", label: "Account", icon: CircleUser, everyone: true },
  { path: "/settings/connections", label: "Connections", icon: Link2, everyone: true },
  { path: "/settings/shared-links", label: "Shared links", icon: Share2, everyone: true },
  { path: "/settings/agents", label: "Agents", icon: Bot },
  { path: "/settings/skills", label: "Skills", icon: BookOpenText },
  { path: "/settings/mcp-servers", label: "MCP servers", icon: Plug },
  { path: "/settings/plugins", label: "Plugins", icon: Package },
  { path: "/settings/models", label: "Models", icon: Cpu },
  { path: "/settings/users", label: "Users", icon: UsersIcon },
  { path: "/settings/groups", label: "Groups", icon: UsersRound },
  { path: "/settings/schedules", label: "Schedules", icon: Clock },
  { path: "/settings/sign-in", label: "Sign-in", icon: KeyRound },
  { path: "/settings/usage", label: "Usage", icon: Gauge },
];

/** Settings: `/settings/<section>`, `/settings/<section>/new`, `/settings/<section>/<name>`. Everyone has
 * Account, Connections and Shared links; admins also manage agents, skills, MCP servers, plugins, models, users, groups, schedules,
 * sign-in and usage. */
export function Settings({ path, isAdmin }: { path: string; isAdmin: boolean }) {
  const [, , section, item] = path.split("/").map(decodeURIComponent);
  const [schedules, setSchedules] = useState<boolean | null>(null); // schedules are on (null: not known yet)
  useEffect(() => {
    void client.appConfig().then((c) => setSchedules(c.schedules.enabled));
  }, []);
  const sections = SECTIONS.filter((s) => (isAdmin || s.everyone) && (s.path !== "/settings/schedules" || schedules !== false));

  useEffect(() => {
    if (schedules === null && section === "schedules") return;
    if (!sections.some((s) => s.path === `/settings/${section}`)) go(isAdmin ? "/settings/agents" : "/settings/connections");
  }, [section, isAdmin, schedules]);

  const content = () => {
    const name = item === "new" ? undefined : item;
    if (section === "account") return <Account />;
    if (section === "connections") return <Connections />;
    if (section === "shared-links") return <SharedLinks />;
    if (!isAdmin) return null;
    switch (section) {
      case "agents":
        return item ? <AgentForm key={item} name={name} /> : <AgentList />;
      case "skills":
        return item ? <SkillPage key={item} name={name} /> : <SkillList />;
      case "plugins":
        return <Plugins key={item ?? ""} name={name} />;
      case "mcp-servers":
        return item ? <McpServerForm key={item} name={name} /> : <McpServerList />;
      case "models":
        return item ? <ProviderForm key={item} name={name} /> : <ProviderList />;
      case "users":
        return <Users />;
      case "groups":
        return <Groups />;
      case "schedules":
        return <AdminSchedules />;
      case "sign-in":
        return <SignIn />;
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
          {[
            { heading: "Your account", items: sections.filter((s) => s.everyone) },
            { heading: "Administration", items: sections.filter((s) => !s.everyone) },
          ]
            .filter((g) => g.items.length > 0)
            .map((g) => (
              <div key={g.heading} className="pb-3">
                {isAdmin && <h3 className="px-2 pt-1 pb-1 text-xs font-medium text-zinc-500">{g.heading}</h3>}
                {g.items.map((s) => (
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
              </div>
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
