// App-wide data that most pages need: the provider/tool/strategy catalogue,
// agents and credentials. Pages call `reload*()` after they change something.
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, type Agent, type Credential, type Meta } from "./api";

type Data = {
  meta: Meta | null;
  agents: Agent[];
  credentials: Credential[];
  reloadAgents: () => Promise<void>;
  reloadCredentials: () => Promise<void>;
};

const Ctx = createContext<Data | null>(null);

/** `lite`: only the catalogue (the simple chat – end users may not read agents or keys). */
export function DataProvider({ children, lite = false }: { children: ReactNode; lite?: boolean }) {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [credentials, setCredentials] = useState<Credential[]>([]);

  const reloadAgents = useCallback(async () => setAgents(await api.agents.list()), []);
  const reloadCredentials = useCallback(async () => setCredentials(await api.credentials.list()), []);

  useEffect(() => {
    api.meta().then(setMeta).catch(() => {});
    if (lite) return;
    reloadAgents().catch(() => {});
    reloadCredentials().catch(() => {});
  }, [lite, reloadAgents, reloadCredentials]);

  return (
    <Ctx.Provider value={{ meta, agents, credentials, reloadAgents, reloadCredentials }}>{children}</Ctx.Provider>
  );
}

export function useData(): Data {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useData outside DataProvider");
  return ctx;
}
