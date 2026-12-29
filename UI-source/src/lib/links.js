// ============================================================
// Links typed into the search, and what the search says of one it could not read.
//
// Twin of the rule: sites/series_link.py is_link. The engine decides; this only tells the
// screen what the text is before it is sent (the resume banner in SearchTab.jsx).
// `sites`: the rows of --site-capabilities (lib/siteCapabilities.js).
//
// Pure; no imports, so a test can load it with node (tests/test_links_js.py).
// ============================================================

const SCHEME = /^https?:\/\/(?=[^/?#])/i;
const BARE = /^(?:[a-z0-9-]+\.)+[a-z]{2,}(?=[/?#:]|$)/i;

export const withScheme = (text) => (SCHEME.test(text.trim()) ? text.trim() : `https://${text.trim()}`);

function known(url, sites) {
  let host;
  try {
    host = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return false;
  }
  return (Array.isArray(sites) ? sites : []).some((s) =>
    (s.domains || []).some((d) => {
      const own = String(d).toLowerCase().replace(/^www\./, "");
      return host === own || (s.novels !== "only" && host.endsWith(`.${own}`)); // novels/sources/registry.py takes whole hosts
    }) || (s.novel_hosts && new RegExp(`^(?:${s.novel_hosts})$`).test(host)));
}

/** An address and no title. Without "https://" only on a site the app knows: "Dr.Stone" is a title. */
export function isLink(text, sites) {
  const t = String(text ?? "").trim();
  if (!t || /\s/.test(t)) return false;
  return SCHEME.test(t) || (BARE.test(t) && known(withScheme(t), sites));
}

// By the kinds of sites/series_link.py. "check" is LinkProblem's own: something can be done.
const PROBLEMS = {
  unknown_site: (name) => `${name} is not a site this app knows. Search by the title instead.`,
  no_series: (name) => `This link leads to no series on ${name}. Paste the link of the series' own page, or search by its title.`,
  slow: (name) => `${name} did not answer. Search again in a moment, or search by the title.`,
  rate_limited: (name) => `${name} is limiting how often it can be asked. Try again later, or search by the title.`,
  blocked: (name) => `${name} refused access, so the link can't be read. Search by the title instead.`,
  busy: (name) => `The browser that ${name} needs is in use by another download or update check. Search again once that finishes.`,
  unsupported: (name) => `Novels from ${name} can't be downloaded yet. Search by the title instead.`,
};

/** Why a pasted link could not be read, for people. error: the payload's link.error. */
export const linkProblem = (error) =>
  (PROBLEMS[error.kind] || ((name) => `The page on ${name} was not understood. The site may have changed. Search by the title instead.`))(error.label || "this site");
