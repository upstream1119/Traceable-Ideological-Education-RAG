/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_LOCAL_MODEL?: "1" | "0";
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_RETRIEVE_MODE?: "mock" | "api";
  readonly VITE_TEXTBOOK_FILTERS?: "1" | "0";
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
