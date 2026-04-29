# Seed song JSON schema

One file per song. Loaded by `backend/scripts/add_seed_song.py`. Idempotent — re-running on the same file is safe (upserts by slug, skips duplicate edges).

## Shape

```json
{
  "song": {
    "slug": "kebab-case-unique-id",
    "title": "Display title",
    "artist": "Artist name",
    "year": 1982,
    "album": "Album name (optional, can be null)",
    "kind": "song",
    "notes": "Free-form. Why this song matters in the graph.",
    "media_url": "https://www.youtube.com/watch?v=..."
  },

  "elements": [
    {
      "slug": "kebab-case-unique-id",
      "name": "Specific, searchable name (NOT 'drums' — '808 cowbell pattern in 8th notes')",
      "category": "rhythm",
      "description": "1–2 sentences. Concrete enough that a researcher could form a search query.",
      "role": "central",
      "notes": null
    }
  ],

  "edges": [
    {
      "from_song": "tr-808",
      "from_element": "tr-808-instrument",
      "to_song": "planet-rock",
      "to_element": "planet-rock-808-beat",
      "edge_type": "instrument_use",
      "confidence": "high",
      "is_contested": false,
      "rationale": "Why this edge exists. One sentence.",
      "sources": [
        {
          "url": "https://...",
          "source_type": "interview",
          "quote": "Real quote from the page that supports the claim.",
          "author": "Optional",
          "publication": "Optional",
          "published_year": 2008
        }
      ]
    }
  ]
}
```

## Field rules

**song.slug, element.slug:** kebab-case, globally unique. Once created, never change — other seeds reference these slugs in their edges.

**song.kind:** one of `song`, `instrument`, `album`, `movement`. Use `instrument` for things like the TR-808 — they're nodes in the graph, not songs.

**song.media_url:** canonical "listen here" link. YouTube by default (no login required, universal coverage, supports `?t=120` for time-coded jumps). Use a search URL (`https://www.youtube.com/results?search_query=...`) as a placeholder during seed authoring, then replace with the specific video URL after picking the right one.

**element.category:** one of `rhythm`, `melody`, `harmony`, `timbre`, `production`, `vocal`, `arrangement`, `lyric_motif`, `instrument`, `sample`.

**element.role:** `central` (defines the song), `feature` (notable), or `background`.

**edge.from / edge.to:** edges point **from ancestor (older) to descendant (newer)**. The TR-808 (1980) is `from`, "Planet Rock" (1982) is `to`. The element on each side is the specific element on that song that the edge connects.

**edge.edge_type:** one of:
- `direct_sample` — the actual audio was lifted (e.g., "Funky Drummer" break sampled into a hip-hop track)
- `instrument_use` — the same instrument/tool was used (e.g., TR-808 used in a song)
- `technique_descent` — same production technique (e.g., Auto-Tune-as-effect descending from Cher "Believe")
- `stylistic_homage` — clearly inspired by, not a direct quote
- `parallel_evolution` — independent arrival at similar territory (use sparingly)

**edge.confidence:** `low | medium | high`. High = primary source confirms. Medium = strong circumstantial. Low = plausible but no smoking gun.

**edge.sources:** at least one per edge. URL must be real and fetchable. Quote must actually appear on the page (paraphrase OK if marked).

**source.source_type:** one of `interview`, `academic`, `journalism`, `documentary`, `liner_notes`, `wikipedia`, `fan_wiki`, `forum`, `video`, `other`.

## Cross-file references

If song A's edges reference song B, song B must be loaded first (or in the same batch). The loader processes songs and elements first across all files, then edges, so within a single `add_seed_song.py` run on a directory, order doesn't matter.

## Origin nodes

A song that has no `edges` array (or `edges: []`) is treated as an origin — nothing in the seed corpus traces back further than it. Examples: the TR-808 itself, James Brown "Funky Drummer". Other songs reference these as `to` targets... wait, no — they reference origins as `from` (ancestor) targets. Origins are sources of lineage, not destinations.
