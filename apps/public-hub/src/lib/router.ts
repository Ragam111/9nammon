// Hash routing: #/new, #/access, #/download. Static hosting (Plesk httpdocs) needs no rewrite
// rules for this, and the server never redirects, so there is nothing to loop.
// Anything else (empty, #features, #pricing ...) is the overview page, and plain anchors keep
// scrolling as before.

import { useEffect, useState } from "react";

export type Route = "home" | "new" | "access" | "download";

const ROUTES: Record<string, Route> = { "/new": "new", "/access": "access", "/download": "download" };

export function parseRoute(hash: string): Route {
  if (!hash.startsWith("#/")) return "home";
  const path = hash.slice(1).split(/[?#]/)[0].replace(/\/+$/, "");
  return ROUTES[path] ?? "home";
}

export function href(route: Route): string {
  return route === "home" ? "#/" : `#/${route}`;
}

export function navigate(route: Route): void {
  const target = href(route);
  if (globalThis.location && globalThis.location.hash !== target) globalThis.location.hash = target;
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseRoute(globalThis.location?.hash ?? ""));
  useEffect(() => {
    const onChange = () => setRoute(parseRoute(globalThis.location.hash));
    globalThis.addEventListener("hashchange", onChange);
    return () => globalThis.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
