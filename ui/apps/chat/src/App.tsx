import { HargentApiError } from "@hargent/react";
import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { ConfirmDialog } from "./admin/ui";
import { client } from "./client";
import { Chat } from "./components/Chat";
import { ChoosePassword, Login, Setup } from "./components/Auth";
import { SharedChat } from "./components/SharedChat";
import { usePath } from "./lib/router";

type Screen = "loading" | "setup" | "login" | "password" | "chat";

// Settings load on first visit: most users never open them.
const Settings = lazy(() => import("./admin/Admin").then((m) => ({ default: m.Settings })));
const loading = <div className="grid h-full place-items-center text-zinc-400">Loading…</div>;

export function App() {
  const path = usePath();
  // A chat shared by link handles its own sign-in (public links need none).
  if (path.startsWith("/s/")) return <SharedChat token={decodeURIComponent(path.slice(3))} />;
  return (
    <>
      <Signed path={path} />
      <ConfirmDialog />
    </>
  );
}

function Signed({ path }: { path: string }) {
  const [screen, setScreen] = useState<Screen>("loading");
  const [isAdmin, setIsAdmin] = useState(false);

  const refresh = useCallback(async () => {
    const methods = await client.authMethods();
    if (methods.setup_required) return setScreen("setup");
    try {
      const me = await client.me();
      setIsAdmin(me.roles.includes("admin"));
      setScreen(me.must_change_password ? "password" : "chat");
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
  if (screen === "password") return <ChoosePassword onDone={refresh} onSignOut={refresh} />;
  if (path === "/settings" || path.startsWith("/settings/"))
    return (
      <Suspense fallback={loading}>
        <Settings path={path} isAdmin={isAdmin} />
      </Suspense>
    );
  return <Chat onSignOut={refresh} />;
}
