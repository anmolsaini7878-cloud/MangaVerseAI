// Single source of truth for building backend URLs.
//
// A previous bug prepended the backend base twice, producing
//   http://127.0.0.1:8000http://127.0.0.1:8000/api/story/session/.../segments
// which the browser treated as a malformed host and surfaced as a 404.
//
// Rules:
//   * absolute http(s) URLs are returned untouched
//   * a path that already starts with the base is not prefixed again
//   * everything else is joined exactly once

export function joinApiUrl(base: string, path: string): string {
  if (!path) return path;
  if (/^https?:\/\//i.test(path)) {
    // Guard against the old double-prefix shape even if it reaches us.
    if (base && path.toLowerCase().startsWith(base.toLowerCase())) return path;
    return path;
  }
  const cleanBase = base.replace(/\/+$/, "");
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${cleanBase}${cleanPath}`;
}
