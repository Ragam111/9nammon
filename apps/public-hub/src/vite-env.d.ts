/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_SUBSCRIPTION_API_URL?: string;
  readonly VITE_CORE_APP_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
