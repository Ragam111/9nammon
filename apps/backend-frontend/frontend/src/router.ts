// Minimal hash router: #/, #/history, #/settings, #/onboarding, #/showcase. No dependency needed.
import { useEffect, useState } from "react";

export type Route = "landing" | "login" | "workbench" | "enterprise" | "history" | "settings" | "onboarding" | "showcase" | "chat";

const ROUTES: Record<string, Route> = {
  "": "landing", "#/": "landing", "#/landing": "landing", "#/login": "login",
  "#/history": "history", "#/settings": "settings",
  "#/onboarding": "onboarding", "#/showcase": "showcase", "#/chat": "chat", "#/enterprise": "enterprise",
};

export const hrefFor = (route: Route): string => (
  route === "landing" ? "#/" : `#/${route}`
);

export function currentRoute(): Route {
  return ROUTES[window.location.hash] ?? "workbench";
}

export function navigate(route: Route): void {
  window.location.hash = hrefFor(route);
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(currentRoute);
  useEffect(() => {
    const onChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
