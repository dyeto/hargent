import { useEffect, useState } from "react";
import { go } from "../lib/router";
import { admin, type McpServer, type McpToolInfo } from "./api";
import {
  AddButton,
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
      <PageHeader title="MCP servers" action={<AddButton label="Add server" to="/admin/mcp-servers/new" />}>
        <p className="mt-1 text-sm text-zinc-500">Tools for agents; each tool is named server__tool.</p>
      </PageHeader>
      <ErrorText error={error} />
      {servers && (
        <List empty="No MCP servers yet.">
          {servers.map((s) => (
            <Row
              key={s.name}
              onClick={() => go(`/admin/mcp-servers/${encodeURIComponent(s.name)}`)}
              title={s.title || s.name}
              badges={<SourceBadge source={s.source} />}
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
      setApproval(s.approval);
      admin.serverTools(s.name).then(setTools, (e) => setError(message(e)));
    }, (e) => setError(message(e)));
  }, [name]);

  const readOnly = current ? !current.editable : false;
  const body = () => ({
    ...form,
    headers: Object.fromEntries(headers.filter(([k]) => k.trim())),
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
      <PageHeader title={name ? current?.title || name : "New MCP server"} back="/admin/mcp-servers" />
      {current && <ReadOnlyNotice source={current.source} />}
      <div className="space-y-4">
        <Section title="Connection">
          <Field label="Name" hint="Prefix of the tool names (name__tool); cannot change later">
            <input className={input} value={form.name} onChange={set("name")} disabled={!!name} placeholder="tickets" />
          </Field>
          <Field label="Title">
            <input className={input} value={form.title} onChange={set("title")} disabled={readOnly} />
          </Field>
          <Field label="Description">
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
          <Field label="Headers" hint={current && Object.keys(current.headers).length ? "Stored values are masked; leave them to keep them." : undefined}>
            <Pairs values={headers} onChange={setHeaders} keyPlaceholder="Authorization" valuePlaceholder="Bearer …" disabled={readOnly} />
          </Field>
          {!readOnly && (
            <div className="flex items-center gap-2">
              <button
                className={secondary}
                disabled={busy || !form.name || !form.url}
                onClick={() => run(async () => setTools(await admin.testServer(body())))}
              >
                Test & discover
              </button>
              {tools && <span className="text-sm text-emerald-700">Connected: {tools.length} tools</span>}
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
            <p className="text-xs text-zinc-500">Test the connection to see the tools.</p>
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
                go("/admin/mcp-servers");
              })}
            >
              Save
            </button>
            {name && (
              <button
                className={danger}
                disabled={busy}
                onClick={() => confirm(`Delete MCP server '${name}'?`) && run(async () => {
                  await admin.deleteServer(name);
                  go("/admin/mcp-servers");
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
