import { useEffect, useState } from "react";
import { HargentApiError } from "@hargent/react";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";
import { admin, type McpServer, type McpToolInfo } from "./api";
import {
  AddButton,
  Badge,
  danger,
  ErrorText,
  Field,
  input,
  select,
  List,
  message,
  PageHeader,
  Pairs,
  primary,
  ReadOnlyNotice,
  Row,
  secondary,
  Section,
  SourceBadge,
  ToolTags,
} from "./ui";

export function McpServerList() {
  const [servers, setServers] = useState<McpServer[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    admin.servers().then(setServers, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <PageHeader title="MCP servers" action={<AddButton label="Add server" to="/settings/mcp-servers/new" />}>
        <p className="mt-1 text-sm text-zinc-500">Tools for agents; each tool is named server__tool.</p>
      </PageHeader>
      <ErrorText error={error} />
      {servers && (
        <List empty="No MCP servers yet.">
          {servers.map((s) => (
            <Row
              key={s.name}
              onClick={() => go(`/settings/mcp-servers/${encodeURIComponent(s.name)}`)}
              title={s.title || s.name}
              badges={
                <>
                  <SourceBadge source={s.source} />
                  {!s.enabled && <Badge tone="amber">Disabled</Badge>}
                </>
              }
              meta={`${s.name} · ${s.transport} · ${s.url ?? s.command}`}
            />
          ))}
        </List>
      )}
    </>
  );
}

export function McpServerForm({ name }: { name?: string }) {
  const [current, setCurrent] = useState<McpServer | null>(null);
  const [form, setForm] = useState({ name: "", title: "", description: "", transport: "http", url: "" });
  const [headers, setHeaders] = useState<[string, string][]>([]);
  const [authType, setAuthType] = useState<McpServer["auth_type"]>("none");
  const [oauth, setOauth] = useState({ client_id: "", client_secret: "", scopes: "" });
  const [obo, setObo] = useState({ audience: "", scopes: "" });
  const [apiKey, setApiKey] = useState({ header: "Authorization", scheme: "Bearer", help_url: "" });
  const [note, setNote] = useState<string | null>(null);
  const [approval, setApproval] = useState<string[] | null>(null);
  const [tools, setTools] = useState<McpToolInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!name) return;
    admin.servers().then((list) => {
      const s = list.find((x) => x.name === name);
      if (!s) return setError(`MCP server '${name}' not found`);
      setCurrent(s);
      setForm({ name: s.name, title: s.title, description: s.description, transport: s.transport, url: s.url ?? "" });
      setHeaders(Object.entries(s.headers));
      setAuthType(s.auth_type);
      if (s.oauth) setOauth({ ...s.oauth, scopes: s.oauth.scopes.join(" ") });
      if (s.api_key) setApiKey(s.api_key);
      if (s.obo) setObo({ audience: s.obo.audience, scopes: s.obo.scopes.join(" ") });
      setApproval(s.approval);
      admin.serverTools(s.name).then(setTools, (e) =>
        e instanceof HargentApiError && e.code === "mcp_not_connected" ? setNote(e.message) : setError(message(e)),
      );
    }, (e) => setError(message(e)));
  }, [name]);

  const readOnly = current ? !current.editable : false;
  const body = () => ({
    ...form,
    headers: authType === "none" ? Object.fromEntries(headers.filter(([k]) => k.trim())) : {},
    auth_type: authType,
    ...(authType === "oauth" && { oauth: { ...oauth, scopes: oauth.scopes.split(/[\s,]+/).filter(Boolean) } }),
    ...(authType === "api_key" && { api_key: apiKey }),
    ...(authType === "obo" && { obo: { audience: obo.audience, scopes: obo.scopes.split(/[\s,]+/).filter(Boolean) } }),
    approval,
    timeout_s: current?.timeout_s ?? 30,
  });
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <>
      <PageHeader title={name ? current?.title || name : "New MCP server"} back="/settings/mcp-servers" />
      {current && <ReadOnlyNotice source={current.source} />}
      <div className="space-y-4">
        <Section title="Connection">
          <Field label="Name" hint="Prefix of the tool names (name__tool); cannot change later">
            <input className={input} value={form.name} onChange={set("name")} disabled={!!name} placeholder="tickets" />
          </Field>
          <Field label="Title">
            <input className={input} value={form.title} onChange={set("title")} disabled={readOnly} />
          </Field>
          <Field label="Description" hint="Agents read it to decide when to load this server's tools">
            <input className={input} value={form.description} onChange={set("description")} disabled={readOnly} />
          </Field>
          {current?.transport === "stdio" ? (
            <Field label="Command">
              <input className={input} value={current.command ?? ""} disabled />
            </Field>
          ) : (
            <div className="flex gap-2">
              <Field label="Transport">
                <select className={select} value={form.transport} onChange={set("transport")} disabled={readOnly}>
                  <option value="http">Streamable HTTP</option>
                  <option value="sse">SSE</option>
                </select>
              </Field>
              <div className="flex-1">
                <Field label="URL" hint="https://, or http:// for localhost">
                  <input className={input} value={form.url} onChange={set("url")} disabled={readOnly} placeholder="https://mcp.example.com/mcp" />
                </Field>
              </div>
            </div>
          )}
          {current?.transport !== "stdio" && (
            <Field label="Sign-in">
              <select className={select} value={authType} onChange={(e) => setAuthType(e.target.value as McpServer["auth_type"])} disabled={readOnly}>
                <option value="none">Shared: one connection for everyone</option>
                <option value="oauth">Each user signs in (OAuth)</option>
                <option value="api_key">Each user enters their own API key</option>
                <option value="obo">As the signed-in user (single sign-on)</option>
              </select>
            </Field>
          )}
          {authType === "none" && (
            <Field label="Headers" hint={current && Object.keys(current.headers).length ? "Stored values are masked; leave them to keep them." : undefined}>
              <Pairs values={headers} onChange={setHeaders} keyPlaceholder="Authorization" valuePlaceholder="Bearer …" disabled={readOnly} />
            </Field>
          )}
          {authType === "oauth" && (
            <>
              <div className="flex gap-2">
                <div className="flex-1">
                  <Field label="Client ID" hint="Leave empty if the server lets Hargent register itself">
                    <input className={input} value={oauth.client_id} onChange={(e) => setOauth({ ...oauth, client_id: e.target.value })} disabled={readOnly} />
                  </Field>
                </div>
                <div className="flex-1">
                  <Field label="Client secret" hint={current?.oauth?.client_secret ? "Stored value is masked; leave it to keep it." : "Optional"}>
                    <input className={input} type="password" value={oauth.client_secret} onChange={(e) => setOauth({ ...oauth, client_secret: e.target.value })} disabled={readOnly} />
                  </Field>
                </div>
              </div>
              <Field label="Scopes" hint="Separated by spaces; empty asks for every scope the server advertises">
                <input className={input} value={oauth.scopes} onChange={(e) => setOauth({ ...oauth, scopes: e.target.value })} disabled={readOnly} />
              </Field>
              <p className="text-xs text-zinc-500">
                Redirect URI to register with the provider: <code>{location.origin}/auth/mcp/callback</code>
              </p>
            </>
          )}
          {authType === "obo" && (
            <>
              <p className="text-xs text-zinc-500">
                Hargent exchanges the token the user's identity provider gave at sign-in for one meant for this server (OAuth token exchange).
                Users who sign in with a password cannot use it. Hargent keeps these tokens once a server like this exists:
                users signed in before the first one sign in again with single sign-on.
              </p>
              <div className="flex gap-2">
                <div className="flex-1">
                  <Field label="Audience" hint="The server, as the identity provider names it">
                    <input className={input} value={obo.audience} onChange={(e) => setObo({ ...obo, audience: e.target.value })} disabled={readOnly} placeholder="api://tickets" />
                  </Field>
                </div>
                <div className="flex-1">
                  <Field label="Scopes" hint="Separated by spaces; optional">
                    <input className={input} value={obo.scopes} onChange={(e) => setObo({ ...obo, scopes: e.target.value })} disabled={readOnly} />
                  </Field>
                </div>
              </div>
            </>
          )}
          {authType === "api_key" && (
            <>
              <div className="flex gap-2">
                <div className="flex-1">
                  <Field label="Header">
                    <input className={input} value={apiKey.header} onChange={(e) => setApiKey({ ...apiKey, header: e.target.value })} disabled={readOnly} />
                  </Field>
                </div>
                <div className="flex-1">
                  <Field label="Scheme" hint="Written before the key; empty sends the key alone">
                    <input className={input} value={apiKey.scheme} onChange={(e) => setApiKey({ ...apiKey, scheme: e.target.value })} disabled={readOnly} />
                  </Field>
                </div>
              </div>
              <Field label="Where users get a key" hint="Link shown next to the key field">
                <input className={input} value={apiKey.help_url} onChange={(e) => setApiKey({ ...apiKey, help_url: e.target.value })} disabled={readOnly} placeholder="https://example.com/settings/api-keys" />
              </Field>
            </>
          )}
          {!readOnly && (
            <div className="flex items-center gap-2">
              <button
                className={secondary}
                disabled={busy || !form.name || !form.url}
                onClick={() =>
                  run(async () => {
                    const tested = await admin.testServer(body());
                    setNote(tested.note ?? null);
                    setTools(tested.note ? null : tested.tools);
                  })
                }
              >
                Test & discover
              </button>
              {tools && <span className="text-sm text-emerald-700">Connected: {tools.length} tools</span>}
              {!tools && note && <span className="text-sm text-zinc-600">{note}</span>}
            </div>
          )}
        </Section>

        <Section title="Tools and approval">
          <div className="space-y-1 text-sm">
            <label className="flex items-center gap-2">
              <input type="radio" className="accent-zinc-900" checked={approval === null} disabled={readOnly} onChange={() => setApproval(null)} />
              Default: write and destructive tools ask before running
            </label>
            <label className="flex items-center gap-2">
              <input type="radio" className="accent-zinc-900" checked={approval !== null} disabled={readOnly} onChange={() => setApproval(approval ?? [])} />
              Only the tools checked below ask
            </label>
          </div>
          {tools === null ? (
            <p className="text-xs text-zinc-500">
              {authType === "none" ? "Test the connection to see the tools." : "The tools are listed once a user has connected."}
            </p>
          ) : (
            <div className="divide-y divide-zinc-100 rounded-lg border border-zinc-200">
              {tools.map((t) => (
                <div key={t.name} className="flex items-start gap-3 px-3 py-2">
                  {approval !== null && (
                    <input
                      type="checkbox"
                      aria-label={`${t.name} asks for approval`}
                      className="mt-0.5 size-4 accent-zinc-900"
                      checked={approval.includes(t.name)}
                      disabled={readOnly}
                      onChange={(e) => setApproval(e.target.checked ? [...approval, t.name] : approval.filter((n) => n !== t.name))}
                    />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 text-sm">
                      <span className="font-medium">{t.title || t.name}</span>
                      <code className="text-xs text-zinc-500">{t.name}</code>
                      <ToolTags tags={t.tags} />
                    </div>
                    {t.description && <p className="mt-0.5 line-clamp-2 text-xs text-zinc-500">{t.description}</p>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Section>

        <ErrorText error={error} />
        {!readOnly && (
          <div className="flex justify-between">
            <button
              className={primary}
              disabled={busy || !form.name || !form.url}
              onClick={() => run(async () => {
                await admin.saveServer(body(), name);
                go("/settings/mcp-servers");
              })}
            >
              Save
            </button>
            {name && (
              <button
                className={danger}
                disabled={busy}
                onClick={async () => (await confirmAction({ title: `Delete MCP server '${name}'?`, message: "Users' connections to it are removed.", action: "Delete" })) && run(async () => {
                  await admin.deleteServer(name);
                  go("/settings/mcp-servers");
                })}
              >
                Delete
              </button>
            )}
          </div>
        )}
      </div>
    </>
  );
}
