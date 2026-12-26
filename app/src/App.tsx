import { useEffect, useState } from "react";
import { OnboardingWizard } from "./components/OnboardingWizard";
import { Overlay } from "./components/Overlay";
import { SettingsView } from "./components/SettingsView";
import { VisualGuideOverlay } from "./components/VisualGuideOverlay";
import { getSettings } from "./tauri";

type RouteView =
  | "overlay"
  | "visual-guide"
  | "onboarding"
  | "settings"
  | "auto";

function resolveRoute(): RouteView {
  if (typeof window === "undefined") return "auto";
  const hash = window.location.hash.replace(/^#\/?/, "").toLowerCase();
  const params = new URLSearchParams(window.location.search);
  const windowParam = params.get("window")?.toLowerCase();
  const viewParam = params.get("view")?.toLowerCase();
  const target = hash || windowParam || viewParam || "";

  if (target === "visual-guide" || target === "visual_guide" || target === "guide") {
    return "visual-guide";
  }
  if (target === "overlay") return "overlay";
  if (target === "onboarding") return "onboarding";
  if (target === "settings") return "settings";
  return "auto";
}

export function App() {
  const [route, setRoute] = useState<RouteView>(() => resolveRoute());
  const [resolvedMain, setResolvedMain] = useState<"onboarding" | "settings" | null>(
    null,
  );

  useEffect(() => {
    const onHash = () => setRoute(resolveRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    if (route !== "auto") return;
    let active = true;
    void getSettings().then((cfg) => {
      if (!active) return;
      setResolvedMain(cfg.onboarding_completed ? "settings" : "onboarding");
    });
    return () => {
      active = false;
    };
  }, [route]);

  if (route === "overlay") {
    return <Overlay />;
  }

  if (route === "visual-guide") {
    return <VisualGuideOverlay />;
  }

  if (route === "onboarding") {
    return (
      <OnboardingWizard
        onComplete={() => {
          window.location.hash = "#settings";
          setRoute("settings");
        }}
      />
    );
  }

  if (route === "settings") {
    return (
      <SettingsView
        onOpenOnboarding={() => {
          window.location.hash = "#onboarding";
          setRoute("onboarding");
        }}
      />
    );
  }

  if (resolvedMain === "onboarding") {
    return (
      <OnboardingWizard
        onComplete={() => {
          window.location.hash = "#settings";
          setRoute("settings");
        }}
      />
    );
  }

  if (resolvedMain === "settings") {
    return (
      <SettingsView
        onOpenOnboarding={() => {
          window.location.hash = "#onboarding";
          setRoute("onboarding");
        }}
      />
    );
  }

  return (
    <div className="shell shell--center" dir="rtl">
      <div className="muted">در حال آماده‌سازی مانا…</div>
    </div>
  );
}

export default App;
