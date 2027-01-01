import { Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";
import { admin, type FoundSkill, type Skill, type SkillDetail, type SkillSource } from "./api";
import { AddButton, Badge, danger, ErrorText, Field, input, List, message, Modal, PageHeader, primary, Row, secondary, Section, select, Tabs, Toggle } from "./ui";

const TEMPLATE = `---
name: my-skill
description: What the skill does and when to use it.
---
# My skill

Steps the agent follows.
`;

const SOURCE_LABEL: Record<SkillSource, string> = {
  editor: "Editor",
  upload: "Zip upload",
  git: "Git",
  yaml: "hargent.yaml",
  code: "Code",
  plugin: "Plugin",
};

function SkillBadges({ skill }: { skill: Skill }) {
  return (
    <>
      {skill.source !== "editor" && <Badge>{SOURCE_LABEL[skill.source]}</Badge>}
      {!skill.enabled && <Badge tone="amber">Disabled</Badge>}
      {!skill.model_invocable && <Badge>Chosen by users only</Badge>}
    </>
  );
}

export function SkillList() {
  const [skills, setSkills] = useState<Skill[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [zipFile, setZipFile] = useState<{ file: File; found: FoundSkill[] } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const zip = useRef<HTMLInputElement>(null);
  const reload = () => admin.skills().then(setSkills, (e) => setError(message(e)));
  useEffect(() => {
    void reload();
  }, []);
  const added = (list: SkillDetail[]) => {
    setNotice(`Added ${list.map((s) => s.name).join(", ")}.`);
    void reload();
  };
  const upload = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    setNotice(null);
    try {
      setZipFile({ file, found: await admin.previewZip(file) });
    } catch (e) {
      setError(message(e));
    } finally {
      if (zip.current) zip.current.value = "";
    }
  };
  return (
    <>
      <PageHeader
        title="Skills"
        action={
          <div className="flex items-center gap-2">
            <input ref={zip} type="file" accept=".zip,application/zip" className="hidden" aria-label="Zip file" onChange={(e) => upload(e.target.files?.[0])} />
            <button className={`${secondary} flex items-center gap-1`} onClick={() => zip.current?.click()}>
              <Upload className="size-4" /> Upload zip
            </button>
            <button className={secondary} onClick={() => setImporting(true)}>
              Import from Git
            </button>
            <AddButton label="New skill" to="/settings/skills/new" />
          </div>
        }
      >
        <p className="mt-1 text-sm text-zinc-500">Instructions and files agents read when a task calls for them.</p>
      </PageHeader>
      {zipFile && (
        <Modal title={`Import from ${zipFile.file.name}`} onClose={() => setZipFile(null)} wide>
          <ChooseSkills
            found={zipFile.found}
            onCancel={() => setZipFile(null)}
            onImport={async (names) => {
              added(await admin.uploadSkills(zipFile.file, names));
              setZipFile(null);
            }}
          />
        </Modal>
      )}
      {importing && (
        <GitImport
          onClose={() => setImporting(false)}
          onDone={(list) => {
            setImporting(false);
            added(list);
          }}
        />
      )}
      {notice && <p className="mb-3 text-sm text-emerald-700" role="status">{notice}</p>}
      <ErrorText error={error} />
      {skills && (
        <List empty="No skills yet.">
          {skills.map((s) => (
            <Row
              key={s.name}
              onClick={() => go(`/settings/skills/${encodeURIComponent(s.name)}`)}
              title={s.name}
              badges={<SkillBadges skill={s} />}
              meta={[s.description, s.used_by.length ? `used by ${s.used_by.length} agent${s.used_by.length === 1 ? "" : "s"}` : "not used"].join(" · ")}
            />
          ))}
        </List>
      )}
    </>
  );
}

function GitImport({ onClose, onDone }: { onClose: () => void; onDone: (skills: SkillDetail[]) => void }) {
  const [form, setForm] = useState({ repo: "", ref: "", path: "", token: "" });
  const [preview, setPreview] = useState<{ sha: string; skills: FoundSkill[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<typeof form>) => {
    setForm({ ...form, ...patch });
    setPreview(null); // another source: find its skills again
  };
  const source = { ...form, token: form.token || null };
  const find = async () => {
    setBusy(true);
    setError(null);
    try {
      setPreview(await admin.previewGit(source));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Import from Git" onClose={onClose} wide>
      <div className="space-y-3">
        <Field label="Repository" hint="https://… URL">
          <input className={input} autoFocus value={form.repo} onChange={(e) => set({ repo: e.target.value })} placeholder="https://github.com/org/skills.git" />
        </Field>
        <Field label="Ref" hint="Branch, tag or commit. Empty: the default branch.">
          <input className={input} value={form.ref} onChange={(e) => set({ ref: e.target.value })} placeholder="main" />
        </Field>
        <Field label="Path" hint="A skill folder, or a folder whose sub-folders are skills. Empty: the repository root.">
          <input className={input} value={form.path} onChange={(e) => set({ path: e.target.value })} placeholder="skills" />
        </Field>
        <Field label="Access token" hint="For a private repository. Stored encrypted, used by Sync.">
          <input className={input} type="password" autoComplete="off" value={form.token} onChange={(e) => set({ token: e.target.value })} />
        </Field>
        <ErrorText error={error} />
        {preview ? (
          <ChooseSkills
            found={preview.skills}
            note={`Commit ${preview.sha.slice(0, 7)}`}
            onCancel={onClose}
            onImport={async (names) => onDone(await admin.importSkills({ ...source, skills: names, sha: preview.sha }))}
          />
        ) : (
          <div className="flex justify-end gap-2">
            <button className={secondary} onClick={onClose}>
              Cancel
            </button>
            <button className={primary} disabled={busy || !form.repo.trim()} onClick={find}>
              {busy ? "Looking…" : "Find skills"}
            </button>
          </div>
        )}
      </div>
    </Modal>
  );
}

/** The skills found in a zip file or a repository, to check those to import. A skill whose name is taken,
 * or that is invalid, cannot be checked. */
function ChooseSkills(props: { found: FoundSkill[]; note?: string; onCancel: () => void; onImport: (names: string[]) => Promise<void> }) {
  const importable = props.found.filter((f) => !f.exists && !f.error).map((f) => f.name);
  const [chosen, setChosen] = useState<string[]>(importable);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await props.onImport(chosen);
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };
  const count = chosen.length;
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-sm">
        <span className="text-zinc-500">
          {props.found.length} skill{props.found.length === 1 ? "" : "s"} found{props.note ? ` · ${props.note}` : ""}
        </span>
        {importable.length > 1 && (
          <span className="flex gap-3">
            <button className="text-zinc-600 hover:underline" onClick={() => setChosen(importable)}>
              Select all
            </button>
            <button className="text-zinc-600 hover:underline" onClick={() => setChosen([])}>
              None
            </button>
          </span>
        )}
      </div>
      <ul className="max-h-80 divide-y divide-zinc-100 overflow-y-auto rounded-xl border border-zinc-200" aria-label="Skills found">
        {props.found.map((f) => {
          const blocked = f.exists || !!f.error;
          return (
            <li key={`${f.path}:${f.name}`}>
              <label className={`flex items-start gap-3 px-3 py-2 ${blocked ? "opacity-70" : "cursor-pointer hover:bg-zinc-50"}`}>
                <input
                  type="checkbox"
                  className="mt-1"
                  disabled={blocked}
                  checked={chosen.includes(f.name) && !blocked}
                  onChange={(e) => setChosen(e.target.checked ? [...chosen, f.name] : chosen.filter((n) => n !== f.name))}
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2 text-sm font-medium">
                    {f.name}
                    {f.exists && <Badge>Exists</Badge>}
                    {f.error && <Badge tone="amber">Invalid</Badge>}
                  </span>
                  <span className="block truncate text-xs text-zinc-500" title={f.description}>
                    {f.description || "No description"}
                  </span>
                  {f.error && <span className="block text-xs text-amber-700">{f.error}</span>}
                  {f.path && <span className="block font-mono text-xs text-zinc-400">{f.path}</span>}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      <ErrorText error={error} />
      <div className="flex justify-end gap-2">
        <button className={secondary} onClick={props.onCancel}>
          Cancel
        </button>
        <button className={primary} disabled={busy || count === 0} onClick={run}>
          {busy ? "Importing…" : `Import ${count} skill${count === 1 ? "" : "s"}`}
        </button>
      </div>
    </div>
  );
}

export function SkillPage({ name }: { name?: string }) {
  return name ? <SkillDetails name={name} /> : <NewSkill />;
}

function NewSkill() {
  const [text, setText] = useState(TEMPLATE);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const skill = await admin.saveSkill({ "SKILL.md": text });
      go(`/settings/skills/${encodeURIComponent(skill.name)}`);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <PageHeader title="New skill" back="/settings/skills">
        <p className="mt-1 text-sm text-zinc-500">
          The frontmatter needs a <code>name</code> (lowercase letters, digits and -) and a <code>description</code>, which tells agents when to use
          the skill. Add other files once it is created.
        </p>
      </PageHeader>
      <textarea className={`${input} min-h-96 font-mono text-xs`} aria-label="SKILL.md" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
      <ErrorText error={error} />
      <button className={`${primary} mt-3`} disabled={busy} onClick={create}>
        Create skill
      </button>
    </>
  );
}

const TABS = [
  { id: "skill", label: "SKILL.md" },
  { id: "files", label: "Files" },
  { id: "source", label: "Source" },
  { id: "used", label: "Used by" },
] as const;
type Tab = (typeof TABS)[number]["id"];

function SkillDetails({ name }: { name: string }) {
  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [tab, setTab] = useState<Tab>("skill");
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => admin.skill(name).then(setSkill, (e) => setError(message(e))), [name]);
  useEffect(() => {
    void reload();
  }, [reload]);

  if (!skill) return <ErrorText error={error} />;
  const act = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <>
      <PageHeader title={skill.name} back="/settings/skills">
        <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-zinc-500">
          <span>{skill.description}</span>
          <SkillBadges skill={skill} />
          <span>· version {skill.version}</span>
        </div>
      </PageHeader>
      {!skill.editable && <ReadOnly skill={skill} />}
      {skill.stored && (
        <div className="mb-4 flex items-center justify-between gap-3">
          <Toggle
            label="Enabled"
            hint="A disabled skill is not given to agents."
            checked={skill.enabled}
            onChange={(enabled) => act(async () => setSkill(await admin.setSkillEnabled(name, enabled)))}
          />
          {skill.source !== "plugin" && (
            <button
              className={danger}
              onClick={async () =>
                (await confirmAction({ title: `Delete skill '${name}'?`, action: "Delete" })) &&
                act(async () => {
                  await admin.deleteSkill(name);
                  go("/settings/skills");
                })
              }
            >
              Delete
            </button>
          )}
        </div>
      )}
      <ErrorText error={error} />
      <Tabs tabs={TABS} value={tab} onChange={setTab} />
      {tab === "skill" && <FileEditor skill={skill} path="SKILL.md" onSaved={setSkill} />}
      {tab === "files" && <Files skill={skill} onSaved={setSkill} />}
      {tab === "source" && <Source skill={skill} onSynced={setSkill} />}
      {tab === "used" && (
        <List empty="No agent uses this skill.">
          {skill.used_by.map((agent) => (
            <Row key={agent} title={agent} onClick={() => go(`/settings/agents/${encodeURIComponent(agent)}`)} />
          ))}
        </List>
      )}
    </>
  );
}

function ReadOnly({ skill }: { skill: Skill }) {
  const why =
    skill.source === "git"
      ? "It follows its Git repository: use Sync on the Source tab to update it."
      : skill.source === "plugin"
        ? "It comes from a plugin and changes with it."
        : `It is read from ${skill.source === "code" ? "a folder set in code" : "a folder set in hargent.yaml"}.`;
  return <p className="mb-4 rounded-lg bg-zinc-100 px-3 py-2 text-sm text-zinc-600">Read-only here. {why}</p>;
}

/** One text file of the skill: shown, and editable when the skill is. */
function FileEditor({ skill, path, onSaved }: { skill: SkillDetail; path: string; onSaved: (s: SkillDetail) => void }) {
  const [text, setText] = useState<string | null>(null);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const info = skill.files.find((f) => f.path === path);

  useEffect(() => {
    setText(null);
    if (info?.is_binary) return;
    admin.skillFile(skill.name, path).then(
      (t) => {
        setText(t);
        setSaved(t);
      },
      (e) => setError(message(e)),
    );
  }, [skill.name, skill.version, path, info?.is_binary]);

  if (info?.is_binary) return <p className="text-sm text-zinc-500">Binary file, {info.size.toLocaleString()} bytes.</p>;
  if (text === null) return <ErrorText error={error} />;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await admin.saveSkill({ [path]: text }, skill.name));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <textarea
        className={`${input} min-h-96 font-mono text-xs`}
        aria-label={path}
        spellCheck={false}
        readOnly={!skill.editable}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <ErrorText error={error} />
      {skill.editable && (
        <button className={`${primary} mt-3`} disabled={busy || text === saved} onClick={save}>
          Save
        </button>
      )}
    </div>
  );
}

function Files({ skill, onSaved }: { skill: SkillDetail; onSaved: (s: SkillDetail) => void }) {
  const others = skill.files.filter((f) => f.path !== "SKILL.md");
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);

  const act = async (action: () => Promise<SkillDetail>) => {
    setError(null);
    try {
      onSaved(await action());
      return true;
    } catch (e) {
      setError(message(e));
      return false;
    }
  };

  if (open) {
    return (
      <div>
        <button className={`${secondary} mb-3`} onClick={() => setOpen(null)}>
          All files
        </button>
        <p className="mb-2 font-mono text-sm">{open}</p>
        <FileEditor skill={skill} path={open} onSaved={onSaved} />
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <List empty="Only SKILL.md.">
        {others.map((f) => (
          <Row
            key={f.path}
            title={<span className="font-mono">{f.path}</span>}
            meta={`${f.size.toLocaleString()} bytes${f.is_binary ? " · binary" : ""}`}
            onClick={() => setOpen(f.path)}
            actions={
              skill.editable && (
                <button
                  className={danger}
                  onClick={async (e) => {
                    e.stopPropagation();
                    if (await confirmAction({ title: `Delete ${f.path}?`, action: "Delete" }))
                      void act(() => admin.saveSkill({}, skill.name, [f.path]));
                  }}
                >
                  Delete
                </button>
              )
            }
          />
        ))}
      </List>
      <ErrorText error={error} />
      {skill.editable &&
        (adding ? (
          <Section title="New file">
            <Field label="Path" hint="Relative to the skill folder, e.g. templates/notes.md">
              <input className={input} autoFocus value={path} onChange={(e) => setPath(e.target.value)} />
            </Field>
            <div className="flex gap-2">
              <button
                className={primary}
                disabled={!path.trim()}
                onClick={async () => {
                  if (await act(() => admin.saveSkill({ [path.trim()]: "" }, skill.name))) {
                    setAdding(false);
                    setOpen(path.trim());
                    setPath("");
                  }
                }}
              >
                Add
              </button>
              <button className={secondary} onClick={() => setAdding(false)}>
                Cancel
              </button>
            </div>
          </Section>
        ) : (
          <button className={secondary} onClick={() => setAdding(true)}>
            Add file
          </button>
        ))}
    </div>
  );
}

function Source({ skill, onSynced }: { skill: SkillDetail; onSynced: (s: SkillDetail) => void }) {
  const ref = skill.source_ref;
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const sync = async () => {
    setBusy(true);
    setError(null);
    setStatus(null);
    try {
      const { skill: next, changed } = await admin.syncSkill(skill.name);
      onSynced(next);
      setStatus(changed ? `Updated: version ${next.version}.` : "Already up to date.");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section title={SOURCE_LABEL[skill.source]}>
      {ref ? (
        <>
        <dl className="grid grid-cols-[8rem_1fr] gap-y-1 text-sm">
          <dt className="text-zinc-500">Repository</dt>
          <dd className="break-all">{ref.repo}</dd>
          <dt className="text-zinc-500">Ref</dt>
          <dd>{ref.ref || "default branch"}</dd>
          <dt className="text-zinc-500">Path</dt>
          <dd>{ref.path || "/"}</dd>
          <dt className="text-zinc-500">Commit</dt>
          <dd className="font-mono text-xs">{ref.sha.slice(0, 12)}</dd>
          {skill.last_synced_at && (
            <>
              <dt className="text-zinc-500">Last sync</dt>
              <dd>{new Date(skill.last_synced_at).toLocaleString()}</dd>
            </>
          )}
        </dl>
        {skill.last_sync_error && <ErrorText error={`The last automatic sync failed: ${skill.last_sync_error}`} />}
        {skill.stored && (
          <div className="flex items-center gap-3">
            <button className={secondary} disabled={busy} onClick={sync}>
              {busy ? "Syncing…" : "Sync"}
            </button>
            {status && <span className="text-sm text-zinc-600" role="status">{status}</span>}
          </div>
        )}
        {skill.stored && (
          <Field label="Sync automatically" hint="Fetch the ref again on a schedule; a failed sync keeps the skill as it is.">
            <select
              className={`${select} max-w-48`}
              value={skill.sync_interval ?? ""}
              disabled={busy}
              onChange={async (e) => {
                setError(null);
                try {
                  const value = e.target.value === "" ? null : (e.target.value as "hourly" | "daily");
                  onSynced(await admin.setSkillSyncInterval(skill.name, value));
                } catch (err) {
                  setError(message(err));
                }
              }}
            >
              <option value="">Off</option>
              <option value="hourly">Every hour</option>
              <option value="daily">Every day</option>
            </select>
          </Field>
        )}
        <ErrorText error={error} />
        </>
      ) : (
        <p className="text-sm text-zinc-600">
          {skill.source === "editor" && "Written in the editor."}
          {skill.source === "upload" && "Uploaded as a zip file."}
          {skill.source === "plugin" && "Installed with a plugin."}
          {(skill.source === "code" || skill.source === "yaml") && "Read at start from a folder in skill_folders."}
        </p>
      )}
    </Section>
  );
}
