import { Pause, Play } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { formatTime } from "../components/Schedules";
import { admin, type AdminSchedule } from "./api";
import { Badge, ErrorText, List, message, PageHeader, Row } from "./ui";

/** Every user's schedules; an admin can pause or resume them. */
export function AdminSchedules() {
  const [schedules, setSchedules] = useState<AdminSchedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => admin.schedules().then(setSchedules, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
  }, [reload]);
  const icon = "rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900";

  return (
    <>
      <PageHeader title="Schedules">
        <p className="mt-1 text-sm text-zinc-500">Tasks users scheduled. Pausing one stops its runs until its owner or an admin resumes it.</p>
      </PageHeader>
      <ErrorText error={error} />
      {schedules && (
        <List empty="No user has a schedule.">
          {schedules.map((s) => (
            <Row
              key={s.id}
              title={s.name}
              badges={
                s.status === "active" ? <Badge tone="green">Active</Badge> : <Badge tone={s.paused_reason ? "amber" : "zinc"}>Paused</Badge>
              }
              meta={`${s.owner.name || s.owner.email} · ${s.agent} · ${s.when} · ${
                s.status === "active" ? `next ${formatTime(s.next_run_at, s.timezone)}` : s.paused_reason || "paused"
              }`}
              actions={
                <button
                  className={icon}
                  aria-label={s.status === "active" ? `Pause ${s.name}` : `Resume ${s.name}`}
                  title={s.status === "active" ? "Pause" : "Resume"}
                  onClick={async () => {
                    try {
                      await admin.setScheduleActive(s.id, s.status !== "active");
                      await reload();
                    } catch (e) {
                      setError(message(e));
                    }
                  }}
                >
                  {s.status === "active" ? <Pause className="size-4" /> : <Play className="size-4" />}
                </button>
              }
            />
          ))}
        </List>
      )}
    </>
  );
}
