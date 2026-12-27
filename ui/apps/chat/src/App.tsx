import { HargentApiError } from "@hargent/react";
import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { client } from "./client";
import { Chat } from "./components/Chat";
import { Login, Setup } from "./components/Auth";
import { usePath } from "./lib/router";

type Screen = "loading" | "setup" | "login" | "chat";

// Settings load on first visit: most users never open them.
const Admin = lazy(() => import("./admin/Admin").then((m) => ({ default: m.Admin })));
const loading = <div className="grid h-full place-items-center text-zinc-400">Loading…</div>;

export function App() {
  const [screen, setScreen] = useState<Screen>("loading");
  const path = usePath();

  const refresh = useCallback(async () => {
    const methods = await client.authMethods();
    if (methods.setup_required) return setScreen("setup");
    try {
      await client.me();
      setScreen("chat");
    } catch (err) {
      if (err instanceof HargentApiError && err.status === 401) setScreen("login");
      else throw err;
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  if (screen === "loading") return loading;
  if (screen === "setup") return <Setup onDone={refresh} />;
  if (screen === "login") return <Login onDone={refresh} />;
  if (path === "/admin" || path.startsWith("/admin/"))
    return (
      <Suspense fallback={loading}>
        <Admin path={path} />
      </Suspense>
    );
  return <Chat onSignOut={refresh} />;
}
