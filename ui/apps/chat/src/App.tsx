import { HargentApiError } from "@hargent/react";
import { useCallback, useEffect, useState } from "react";
import { client } from "./client";
import { Chat } from "./components/Chat";
import { Login, Setup } from "./components/Auth";

type Screen = "loading" | "setup" | "login" | "chat";

export function App() {
  const [screen, setScreen] = useState<Screen>("loading");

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

  if (screen === "loading") return <div className="grid h-full place-items-center text-zinc-400">Loading…</div>;
  if (screen === "setup") return <Setup onDone={refresh} />;
  if (screen === "login") return <Login onDone={refresh} />;
  return <Chat onSignOut={refresh} />;
}
