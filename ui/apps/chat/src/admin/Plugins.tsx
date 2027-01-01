import { useCallback, useEffect, useState } from "react";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";
import { admin, type Plugin, type PluginChanges, type PluginOffer } from "./api";
import { Badge, danger, ErrorText, Field, input, List, message, PageHeader, primary, Row, secondary, Section, Tabs, Toggle } from "./ui";

const TABS = [
  { id: "catalog", label: "Catalog" },
  { id: "installed", label: "Installed" },
] as const;
type Tab = (typeof TABS)[number]["id"];

/** Settings → Plugins: install from the catalogs, then update, disable or uninstall. A plugin adds MCP servers
 * and skills, which admins give to agents like any other. */
export function Plugins({ name }: { name?: string }) {
  const [tab, setTab] = useState<Tab>("installed");
  if (name) return <PluginPage name={name} />;
  return (
    <>
      <PageHeader title="Plugins">
        <p className="mt-1 text-sm text-zinc-500">MCP servers and skills bundled under a name and a version. Installing adds them; give them to agents in each agent's Tools and Skills tabs.</p>
      </PageHeader>
      <Tabs tabs={TABS} value={tab} onChange={setTab} />
      <div className="mt-4">{tab === "catalog" ? <Catalog onInstalled={() => setTab("installed")} /> : <Installed />}</div>
    </>
  );
}

function Catalog({ onInstalled }: { onInstalled: () => void }) {
  const [offers, setOffers] = useState<PluginOffer[] | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  useEffect(() => {
    admin.pluginCatalog().then(
      (c) => {
        setOffers(c.plugins);
        setProblems(c.errors.map((e) => `${e.catalog}${e.plugin ? ` / ${e.plugin}` : ""}: ${e.message}`));
      },
      (e) => setError(message(e)),
    );
  }, []);
  const install = async (name: string) => {
    setBusy(name);
    setError(null);
    try {
      await admin.installPlugin(name);
      onInstalled();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  };
  return (
    <>
      <ErrorText error={error} />
      {offers && (
        <List empty="No catalog offers plugins. Set HARGENT_PLUGIN_CATALOGS or plugins.catalogs in hargent.yaml.">
          {offers.map((p) => (
            <Row
              key={p.name}
              title={p.name}
              badges={
                <>
                  <Badge>{p.version}</Badge>
                  {p.installed && <Badge tone="green">{p.installed === p.version ? "Installed" : `Installed ${p.installed}`}</Badge>}
                  {p.installed && p.installed !== p.version && <Badge tone="amber">Update available: {p.version}</Badge>}
                </>
              }
              meta={[p.description, contents(p.servers, p.skills), p.unused.length ? `not used: ${p.unused.join(", ")}` : ""].filter(Boolean).join(" · ")}
              actions={
                !p.installed ? (
                  <button className={primary} disabled={busy !== null} onClick={() => install(p.name)}>
                    {busy === p.name ? "Installing…" : "Install"}
                  </button>
                ) : (
                  p.installed !== p.version && (
                    <button className={secondary} onClick={() => go(`/settings/plugins/${encodeURIComponent(p.name)}`)}>
                      Open
                    </button>
                  )
                )
              }
            />
          ))}
        </List>
      )}
      {problems.length > 0 && (
        <div className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
          {problems.map((p) => (
            <p key={p}>{p}</p>
          ))}
        </div>
      )}
    </>
  );
}

function contents(servers: string[], skills: string[]) {
  const parts = [];
  if (servers.length) parts.push(`${servers.length} MCP server${servers.length === 1 ? "" : "s"}`);
  if (skills.length) parts.push(`${skills.length} skill${skills.length === 1 ? "" : "s"}`);
  return parts.join(", ");
}

function Installed() {
  const [plugins, setPlugins] = useState<Plugin[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    admin.plugins().then(setPlugins, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <ErrorText error={error} />
      {plugins && (
        <List empty="No plugins installed yet: see the Catalog tab.">
          {plugins.map((p) => {
            const missing = p.servers.some((s) => s.values.some((v) => !v.filled));
            return (
              <Row
                key={p.name}
                onClick={() => go(`/settings/plugins/${encodeURIComponent(p.name)}`)}
                title={p.name}
                badges={
                  <>
                    <Badge>{p.version}</Badge>
                    {!p.enabled && <Badge tone="red">Disabled</Badge>}
                    {missing && <Badge tone="amber">Values to fill in</Badge>}
                    {p.update && <Badge tone="green">Update available</Badge>}
                  </>
                }
                meta={[p.description, contents(p.servers.map((s) => s.name), p.skills.map((s) => s.name))].filter(Boolean).join(" · ")}
              />
            );
          })}
        </List>
      )}
    </>
  );
}

function PluginPage({ name }: { name: string }) {
  const [plugin, setPlugin] = useState<Plugin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = useCallback(() => admin.plugins().then((list) => {
    const p = list.find((x) => x.name === name);
    if (p) setPlugin(p);
    else setError(`Plugin '${name}' is not installed`);
  }, (e) => setError(message(e))), [name]);
  useEffect(() => {
    void reload();
  }, [reload]);

  const act = async (action: () => Promise<Plugin | void>) => {
    setBusy(true);
    setError(null);
    try {
      const next = await action();
      if (next) setPlugin(next);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  if (!plugin) return <ErrorText error={error} />;

  return (
    <>
      <PageHeader title={plugin.name} back="/settings/plugins">
        <p className="mt-1 text-sm text-zinc-500">
          {[plugin.description, `version ${plugin.version}`, plugin.author && `by ${plugin.author}`, `from ${plugin.catalog}`].filter(Boolean).join(" · ")}
        </p>
      </PageHeader>
      <ErrorText error={error} />
      <div className="space-y-4">
        {plugin.update && (
          <Section title={`Update available: version ${plugin.update.version}`}>
            <ChangeList label="MCP servers" changes={plugin.update.changes.servers} />
            <ChangeList label="Skills" changes={plugin.update.changes.skills} />
            <p className="text-xs text-zinc-500">Agents keep the servers and skills they have, in their new version; added ones are given to no agent.</p>
            <div>
              <button className={primary} disabled={busy} onClick={() => act(() => admin.updatePlugin(name))}>
                Update
              </button>
            </div>
          </Section>
        )}
        <Section title="Plugin">
          <Toggle
            label="Enabled"
            hint="A disabled plugin's servers and skills stay but are not available to agents."
            checked={plugin.enabled}
            disabled={busy}
            onChange={(enabled) => act(() => admin.setPluginEnabled(name, enabled))}
          />
        </Section>
        {plugin.servers.length > 0 && (
          <Section title="MCP servers">
            {plugin.servers.map((s) => (
              <ServerValues key={s.name} plugin={plugin.name} server={s} onSaved={setPlugin} />
            ))}
          </Section>
        )}
        {plugin.skills.length > 0 && (
          <Section title="Skills">
            <List empty="">
              {plugin.skills.map((s) => (
                <Row
                  key={s.name}
                  title={s.name}
                  badges={!s.enabled && <Badge tone="amber">Disabled</Badge>}
                  onClick={() => go(`/settings/skills/${encodeURIComponent(s.name)}`)}
                />
              ))}
            </List>
          </Section>
        )}
        {plugin.unused.length > 0 && (
          <Section title="Not used by Hargent">
            <ul className="list-disc pl-5 text-sm text-zinc-600">
              {plugin.unused.map((u) => (
                <li key={u}>{u}</li>
              ))}
            </ul>
          </Section>
        )}
        <div>
          <button
            className={danger}
            disabled={busy}
            onClick={async () =>
              (await confirmAction({
                title: `Uninstall '${name}'?`,
                message: "Its MCP servers, skills and the users' connections to its servers are removed.",
                action: "Uninstall",
              })) &&
              act(async () => {
                await admin.uninstallPlugin(name);
                go("/settings/plugins");
              })
            }
          >
            Uninstall
          </button>
        </div>
      </div>
    </>
  );
}

function ChangeList({ label, changes }: { label: string; changes: PluginChanges }) {
  const rows = (["added", "changed", "removed"] as const).filter((k) => changes[k].length > 0);
  if (rows.length === 0) return null;
  return (
    <div className="text-sm">
      <p className="font-medium text-zinc-700">{label}</p>
      {rows.map((k) => (
        <p key={k} className="text-zinc-600">
          {k[0]!.toUpperCase() + k.slice(1)}: {changes[k].join(", ")}
        </p>
      ))}
    </div>
  );
}

function ServerValues({ plugin, server, onSaved }: { plugin: string; server: Plugin["servers"][number]; onSaved: (p: Plugin) => void }) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await admin.setPluginValues(plugin, values));
      setValues({});
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-2 rounded-lg border border-zinc-200 p-3">
      <div className="flex items-center gap-2 text-sm font-medium">
        <button className="hover:underline" onClick={() => go(`/settings/mcp-servers/${encodeURIComponent(server.name)}`)}>
          {server.name}
        </button>
        {server.enabled ? <Badge tone="green">Enabled</Badge> : <Badge tone="amber">Disabled</Badge>}
      </div>
      {server.values.map((v) => (
        <Field key={v.name} label={v.name} hint={v.filled ? "Filled in: leave empty to keep it." : "Needed before agents can use the server."}>
          <input
            className={input}
            type="password"
            autoComplete="off"
            aria-label={`${server.name} ${v.name}`}
            value={values[v.name] ?? ""}
            placeholder={v.filled ? "••••" : ""}
            onChange={(e) => setValues({ ...values, [v.name]: e.target.value })}
          />
        </Field>
      ))}
      <ErrorText error={error} />
      {server.values.length > 0 && (
        <button className={secondary} disabled={busy || !Object.values(values).some(Boolean)} onClick={save}>
          Save values
        </button>
      )}
    </div>
  );
}
