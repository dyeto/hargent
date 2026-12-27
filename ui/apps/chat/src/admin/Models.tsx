import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { go } from "../lib/router";
import { admin, type ModelEntry, type Provider } from "./api";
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
  primary,
  ReadOnlyNotice,
  Row,
  secondary,
  Section,
  SourceBadge,
} from "./ui";

const TYPES = { openai_compatible: "OpenAI-compatible", anthropic: "Anthropic", google: "Google" };

export function ProviderList() {
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    admin.providers().then(setProviders, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <PageHeader title="Models" action={<AddButton label="Add provider" to="/admin/models/new" />}>
        <p className="mt-1 text-sm text-zinc-500">
          Model providers; agents use their models as <code>provider:model</code>.
        </p>
      </PageHeader>
      <ErrorText error={error} />
      {providers && (
        <List empty="No model providers yet.">
          {providers.map((p) => (
            <Row
              key={p.name}
              onClick={() => go(`/admin/models/${encodeURIComponent(p.name)}`)}
              title={p.name}
              badges={<SourceBadge source={p.source} />}
              meta={`${TYPES[p.type]}${p.base_url ? ` · ${p.base_url}` : ""} · ${
                p.models.length ? `${p.models.length} models` : "any model"
              }`}
            />
          ))}
        </List>
      )}
    </>
  );
}

export function ProviderForm({ name }: { name?: string }) {
  const [current, setCurrent] = useState<Provider | null>(null);
  const [form, setForm] = useState({ name: "", type: "openai_compatible" as Provider["type"], base_url: "", api_key: "" });
  const [models, setModels] = useState<ModelEntry[]>([]);
  const [found, setFound] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!name) return;
    admin.providers().then((list) => {
      const p = list.find((x) => x.name === name);
      if (!p) return setError(`Provider '${name}' not found`);
      setCurrent(p);
      setForm({ name: p.name, type: p.type, base_url: p.base_url ?? "", api_key: p.api_key ?? "" });
      setModels(p.models);
    }, (e) => setError(message(e)));
  }, [name]);

  const readOnly = current ? !current.editable : false;
  const body = () => ({
    name: form.name,
    type: form.type,
    base_url: form.base_url || null,
    api_key: form.api_key || null,
    headers: current?.headers ?? {},
    models: models.filter((m) => m.key.trim()),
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
      <PageHeader title={name ?? "New model provider"} back="/admin/models" />
      {current && <ReadOnlyNotice source={current.source} />}
      <div className="space-y-4">
        <Section title="Connection">
          <Field label="Name" hint="Used in model references: name:model">
            <input className={input} value={form.name} onChange={set("name")} disabled={!!name} placeholder="openrouter" />
          </Field>
          <Field label="Type">
            <select className={select} value={form.type} onChange={set("type")} disabled={readOnly}>
              {Object.entries(TYPES).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </Field>
          {form.type !== "google" && (
            <Field label="Base URL" hint={form.type === "openai_compatible" ? "e.g. https://openrouter.ai/api/v1" : "Optional"}>
              <input className={input} value={form.base_url} onChange={set("base_url")} disabled={readOnly} />
            </Field>
          )}
          <Field label="API key" hint={current?.api_key ? "Stored. Leave as is to keep it." : undefined}>
            <input className={input} type="password" value={form.api_key} onChange={set("api_key")} disabled={readOnly} autoComplete="off" />
          </Field>
          {!readOnly && (
            <div className="flex items-center gap-2">
              <button
                className={secondary}
                disabled={busy || !form.name}
                onClick={() => run(async () => setFound(await admin.testProvider(body())))}
              >
                Test
              </button>
              {found && <span className="text-sm text-emerald-700">Connected: {found.length} models available</span>}
            </div>
          )}
        </Section>

        <Section title="Models">
          <p className="text-xs text-zinc-500">
            When the list is set, agents can only use these models, and selectors show their titles. Empty: any model.
          </p>
          {models.map((m, i) => (
            <div key={i} className="flex gap-2">
              <input
                className={input}
                placeholder="Model key, e.g. openai/gpt-4.1-mini"
                value={m.key}
                disabled={readOnly}
                onChange={(e) => setModels(models.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))}
              />
              <input
                className={input}
                placeholder="Title"
                value={m.title}
                disabled={readOnly}
                onChange={(e) => setModels(models.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)))}
              />
              {!readOnly && (
                <button className={danger} onClick={() => setModels(models.filter((_, j) => j !== i))}>
                  Remove
                </button>
              )}
            </div>
          ))}
          {!readOnly && (
            <button className="flex items-center gap-1 text-sm text-zinc-600 hover:text-zinc-900" onClick={() => setModels([...models, { key: "", title: "" }])}>
              <Plus className="size-4" /> Add model
            </button>
          )}
          {found && !readOnly && (
            <div>
              <p className="mb-1 text-xs text-zinc-500">Available at the provider (click to add):</p>
              <div className="flex max-h-48 flex-wrap gap-1 overflow-y-auto">
                {found
                  .filter((id) => !models.some((m) => m.key === id))
                  .map((id) => (
                    <button
                      key={id}
                      className="rounded-full border border-zinc-200 px-2 py-0.5 text-xs hover:bg-zinc-100"
                      onClick={() => setModels([...models, { key: id, title: "" }])}
                    >
                      {id}
                    </button>
                  ))}
              </div>
            </div>
          )}
        </Section>

        <ErrorText error={error} />
        {!readOnly && (
          <div className="flex justify-between">
            <button
              className={primary}
              disabled={busy || !form.name}
              onClick={() => run(async () => {
                await admin.saveProvider(body(), name);
                go("/admin/models");
              })}
            >
              Save
            </button>
            {name && (
              <button
                className={danger}
                disabled={busy}
                onClick={() => confirm(`Delete provider '${name}'?`) && run(async () => {
                  await admin.deleteProvider(name);
                  go("/admin/models");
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
