import { useCallback, useEffect, useState } from "react";
import { go } from "../lib/router";
import { admin, type Skill, type SkillDetail, type SkillSource } from "./api";
import { AddButton, Badge, danger, ErrorText, Field, input, List, message, PageHeader, primary, Row, secondary, Section, Tabs, Toggle } from "./ui";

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
  useEffect(() => {
    admin.skills().then(setSkills, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <PageHeader title="Skills" action={<AddButton label="New skill" to="/settings/skills/new" />}>
        <p className="mt-1 text-sm text-zinc-500">Instructions and files agents read when a task calls for them.</p>
      </PageHeader>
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

/** A new skill (`name` absent) or an existing one. */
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
              onClick={() =>
                confirm(`Delete skill '${name}'?`) &&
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
      {tab === "source" && <Source skill={skill} />}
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
                  onClick={(e) => {
                    e.stopPropagation();
                    if (confirm(`Delete ${f.path}?`)) void act(() => admin.saveSkill({}, skill.name, [f.path]));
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

function Source({ skill }: { skill: SkillDetail }) {
  const ref = skill.source_ref;
  return (
    <Section title={SOURCE_LABEL[skill.source]}>
      {ref ? (
        <dl className="grid grid-cols-[8rem_1fr] gap-y-1 text-sm">
          <dt className="text-zinc-500">Repository</dt>
          <dd className="break-all">{ref.repo}</dd>
          <dt className="text-zinc-500">Ref</dt>
          <dd>{ref.ref || "default branch"}</dd>
          <dt className="text-zinc-500">Path</dt>
          <dd>{ref.path || "/"}</dd>
          <dt className="text-zinc-500">Commit</dt>
          <dd className="font-mono text-xs">{ref.sha.slice(0, 12)}</dd>
        </dl>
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
