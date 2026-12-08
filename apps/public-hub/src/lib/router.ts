// Hash routing: #/new, #/access, #/download, #/docs, #/status, #/pricing, #/packages, #/platform,
// #/platform/keys, #/platform/usage, #/platform/ecosystem, #/signin (back from Google sign-in), #/dev (developer sign-in with a hardware key) and #/ui (component showcase). Static hosting (Plesk httpdocs) needs no rewrite
// rules for this, and the server never redirects, so there is nothing to loop.
// Anything else (empty, #features, #pricing ...) is the overview page, and plain anchors keep
// scrolling as before.

import { useEffect, useState } from "react";

export type Route =
  | "home"
  | "new"
  | "access"
  | "download"
  | "docs"
  | "status"
  | "pricing" // the Pricing section of the home page, so it can be linked from any page
  | "packages" // monthly packages and the signed-in person's tokens (Google sign-in lands here)
  | "platform"
  | "platform/keys"
  | "platform/usage"
  | "platform/ecosystem"
  | "signin"
  | "dev"
  | "ui";

const ROUTES: Record<string, Route> = {
  "/new": "new",
  "/access": "access",
  "/download": "download",
  "/docs": "docs",
  "/status": "status",
  "/pricing": "pricing",
  "/packages": "packages",
  "/platform": "platform",
  "/platform/keys": "platform/keys",
  "/platform/usage": "platform/usage",
  "/platform/ecosystem": "platform/ecosystem",
  "/signin": "signin",
  "/dev": "dev",
  "/ui": "ui",
};

/** Routes that render the home page (pricing scrolls to its section). */
export const isHomeRoute = (route: Route): boolean => route === "home" || route === "pricing";
/** Routes of the developer console, which has its own layout. */
export const isPlatformRoute = (route: Route): boolean => route.startsWith("platform");

export function parseRoute(hash: string): Route {
  if (!hash.startsWith("#/")) return "home";
  const path = hash
    .slice(1)
    .split(/[?#]/)[0]
    .replace(/\/{2,}/g, "/")
    .replace(/\/+$/, "")
    .toLowerCase();
  return Object.hasOwn(ROUTES, path) ? ROUTES[path] : "home";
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
