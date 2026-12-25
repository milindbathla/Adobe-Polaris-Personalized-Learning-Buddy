// The one js-yaml function the web adapter uses (src/server/backend/settings.ts). @types/js-yaml is not installed:
// it was not in the offline npm cache, and nothing else of the package is needed.
declare module "js-yaml" {
  export function load(text: string): unknown;
}
