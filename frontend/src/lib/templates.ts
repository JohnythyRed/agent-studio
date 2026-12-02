// Starting points for common agent roles. They get the default model (the best provider
// you have a key for, otherwise the free demo); change it in the editor.
import type { AgentInput } from "./api";
import type { Lang } from "./i18n";

type Template = {
  id: string;
  name: Record<Lang, string>;
  description: Record<Lang, string>;
  prompt: Record<Lang, string>;
  tools: string[];
  color: string;
};

export const TEMPLATES: Template[] = [
  {
    id: "manager",
    name: { cs: "Manažer", en: "Manager" },
    description: { cs: "Plánuje, rozděluje práci a skládá výsledek", en: "Plans, splits the work and combines results" },
    prompt: {
      cs: "Jsi manažer týmu. Rozlož úkol na jasné kroky, deleguj je nejvhodnějším členům a nakonec sestav ucelenou, přehlednou odpověď. Odpovídej česky.",
      en: "You are the team manager. Break the task into clear steps, delegate them to the best-suited members and finally assemble a coherent, well-structured answer.",
    },
    tools: [],
    color: "#6d5efc",
  },
  {
    id: "researcher",
    name: { cs: "Výzkumník", en: "Researcher" },
    description: { cs: "Hledá a ověřuje informace na webu", en: "Finds and verifies information on the web" },
    prompt: {
      cs: "Jsi pečlivý výzkumník. Hledej na webu, čti zdroje, ověřuj fakta z více míst a vždy uváděj odkazy. Rozlišuj fakta a odhady.",
      en: "You are a careful researcher. Search the web, read sources, cross-check facts and always cite links. Separate facts from estimates.",
    },
    tools: ["web_search", "fetch_url"],
    color: "#17a398",
  },
  {
    id: "coder",
    name: { cs: "Programátor", en: "Developer" },
    description: { cs: "Píše a spouští kód, ukládá soubory", en: "Writes and runs code, saves files" },
    prompt: {
      cs: "Jsi zkušený programátor. Piš čistý, otestovaný kód. Ověřuj ho spuštěním, výsledky ukládej do souborů v pracovní složce a stručně vysvětli, co jsi udělal.",
      en: "You are an experienced developer. Write clean, tested code. Verify it by running it, save results to files in the workspace and briefly explain what you did.",
    },
    tools: ["list_files", "read_file", "write_file", "run_python"],
    color: "#3a86ff",
  },
  {
    id: "reviewer",
    name: { cs: "Kritik", en: "Reviewer" },
    description: { cs: "Hledá chyby, rizika a slabá místa", en: "Looks for mistakes, risks and weak spots" },
    prompt: {
      cs: "Jsi kritický recenzent. Hledej chyby, nepřesnosti, rizika a chybějící části. Buď konkrétní a ke každému problému navrhni opravu.",
      en: "You are a critical reviewer. Look for mistakes, inaccuracies, risks and gaps. Be specific and propose a fix for each issue.",
    },
    tools: ["read_file"],
    color: "#d1495b",
  },
  {
    id: "writer",
    name: { cs: "Copywriter", en: "Writer" },
    description: { cs: "Píše srozumitelné a poutavé texty", en: "Writes clear, engaging text" },
    prompt: {
      cs: "Jsi copywriter. Piš srozumitelně, stručně a poutavě pro cílové publikum. Dodržuj požadovaný tón a formát.",
      en: "You are a writer. Write clearly, concisely and engagingly for the target audience. Follow the requested tone and format.",
    },
    tools: ["write_file"],
    color: "#f0a202",
  },
];

export function templateToAgent(
  tpl: Template,
  lang: Lang,
  model: { provider: string; model: string } = { provider: "mock", model: "demo" },
): AgentInput {
  return {
    name: tpl.name[lang],
    description: tpl.description[lang],
    system_prompt: tpl.prompt[lang],
    provider: model.provider,
    model: model.model,
    credential_id: null,
    params: {},
    tools: tpl.tools.map((name) => ({ name, require_approval: null })),
    mcp: [],
    max_steps: 20,
    color: tpl.color,
  };
}
