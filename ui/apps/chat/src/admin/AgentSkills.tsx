import { X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { admin, type Skill, type SkillRef } from "./api";
import { type Choice, SearchPicker } from "./Pickers";
import { Badge, Toggle } from "./ui";

/** The skills of an agent: each one read when needed, or always applied. */
export function AgentSkills({
  value,
  onChange,
  disabled,
  exclude = [],
}: {
  value: SkillRef[];
  onChange: (v: SkillRef[]) => void;
  disabled?: boolean;
  /** Skills not offered (the agent has them already). */
  exclude?: string[];
}) {
  const [skills, setSkills] = useState<Record<string, Skill>>({});
  useEffect(() => {
    admin.skills().then((list) => setSkills(Object.fromEntries(list.map((s) => [s.name, s]))), () => {});
  }, []);
  const search = useCallback(
    async (q: string): Promise<Choice[]> =>
      Object.values(skills)
        .filter((s) => !exclude.includes(s.name))
        .filter((s) => s.name.includes(q.toLowerCase()) || s.description.toLowerCase().includes(q.toLowerCase()))
        .map((s) => ({ id: s.name, label: s.name, detail: s.description })),
    [skills, exclude.join()],
  );
  const set = (name: string, patch: Partial<SkillRef>) => onChange(value.map((r) => (r.name === name ? { ...r, ...patch } : r)));

  return (
    <div className="space-y-3">
      {value.length > 0 && (
        <div className="divide-y divide-zinc-200 rounded-xl border border-zinc-200">
          {value.map((ref) => {
            const skill = skills[ref.name];
            return (
              <div key={ref.name} className="flex items-start gap-3 px-3 py-2">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-sm font-medium">
                    <span className="truncate">{ref.name}</span>
                    {skill && !skill.enabled && <Badge tone="amber">Disabled</Badge>}
                    {Object.keys(skills).length > 0 && !skill && <Badge tone="red">Missing</Badge>}
                  </div>
                  {skill && <p className="truncate text-xs text-zinc-500">{skill.description}</p>}
                </div>
                <Toggle label="Always apply" checked={ref.always_apply} disabled={disabled} onChange={(always_apply) => set(ref.name, { always_apply })} />
                {!disabled && (
                  <button
                    className="rounded p-1 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
                    aria-label={`Remove ${ref.name}`}
                    onClick={() => onChange(value.filter((r) => r.name !== ref.name))}
                  >
                    <X className="size-4" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
      {value.length === 0 && disabled && <p className="text-sm text-zinc-500">No skills.</p>}
      {!disabled && (
      <SearchPicker
        label=""
        placeholder="Add a skill"
        chips={false}
        chosen={value.map((r) => ({ id: r.name, label: r.name }))}
        search={search}
        disabled={disabled}
        onAdd={(c) => onChange([...value, { name: c.id, always_apply: false }])}
        onRemove={(name) => onChange(value.filter((r) => r.name !== name))}
      />
      )}
    </div>
  );
}
