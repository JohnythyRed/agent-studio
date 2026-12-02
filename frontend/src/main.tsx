import { StrictMode, lazy, Suspense } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { ToastProvider } from "./components/ui";
import { buildingSlug } from "./lib/building";
import { I18nProvider } from "./lib/i18n";
import Lobby from "./pages/Lobby";
import { applyTheme, cachedTheme } from "./lib/theme";
import "./styles.css";

// Before the first paint: the theme this device last used.
applyTheme(cachedTheme());

const Alpha = lazy(() => import("./pages/Alpha"));

/** /b/<slug>/… = inside a building, /alpha/… = the alpha area, anything else = log in and pick a building. */
function Root() {
  const path = window.location.pathname;
  if (path === "/alpha" || path.startsWith("/alpha/"))
    return (
      <Suspense fallback={null}>
        <Alpha />
      </Suspense>
    );
  const slug = buildingSlug();
  return slug ? <App slug={slug} /> : <Lobby />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <ToastProvider>
        <Root />
      </ToastProvider>
    </I18nProvider>
  </StrictMode>,
);
