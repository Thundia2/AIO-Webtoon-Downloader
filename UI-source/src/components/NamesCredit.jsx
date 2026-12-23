// Which title database knew the series of a search: names = the payload's `names` (novels) or
// `comic_names` (aio_search_cli.py _names_payload). The credit is a condition of MangaBaka's licence
// (CC BY-NC-SA).
import React from "react";

const SOURCES = { mangabaka: "MangaBaka (CC BY-NC-SA)", anilist: "AniList" };
const HOMES = { mangabaka: "https://mangabaka.org", anilist: "https://anilist.co" };
const LINK = "underline decoration-dotted underline-offset-2 hover:text-foreground";

/** The same for many searches at once, without a series to link to (sync/FindSourcesSheet.jsx). */
export function NameSources({ sources }) {
  if (!sources?.length) return null;
  return (
    <p className="text-[10px] text-muted-foreground">
      Other names from{" "}
      {sources.map((s, i) => (
        <React.Fragment key={s}>
          {i > 0 && ", "}
          <a href={HOMES[s]} target="_blank" rel="noopener noreferrer" className={LINK}>{SOURCES[s] || s}</a>
        </React.Fragment>
      ))}
    </p>
  );
}

export default function NamesCredit({ names }) {
  const work = names?.works?.[0];
  if (!work) return null;
  return (
    <p className="text-[10px] text-muted-foreground">
      Other names{names.via ? `, through "${names.via.title}",` : ""} from{" "}
      <a href={work.url} target="_blank" rel="noopener noreferrer" className={LINK}>
        {names.sources.map((s) => SOURCES[s] || s).join(", ")}
      </a>
    </p>
  );
}
