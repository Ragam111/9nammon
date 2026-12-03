/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_SUBSCRIPTION_API_URL?: string;
  readonly VITE_CORE_APP_URL?: string;
  readonly VITE_CORE_API_URL?: string;
  readonly VITE_RELEASE_REPO?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
