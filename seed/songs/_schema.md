# Seed Node JSON Schema

One file per graph node (song, album, artist, or instrument). Loaded by `backend/scripts/add_seed_song.py`. Idempotent — re-running on the same file is safe (upserts by slug, skips duplicate edges).

## Shape

```json
{
  "node": {
    "slug": "kebab-case-unique-id",
    "title": "Display name",
    "artist": "Artist name (null for artist/instrument nodes)",
    "year": 1982,
    "album": "Optional album name or null",
    "kind": "song",
    "description": "One-sentence standalone description for frontend display.",
    "metadata": {"producer": "Arthur Baker", "label": "Tommy Boy"},
    "genres": ["hip-hop", "electronic"],
    "notes": "Why this node matters in the graph.",
    "media_url": "https://www.youtube.com/watch?v=..."
  },

  "elements": [
    {
      "slug": "kebab-case-unique-id",
      "name": "Specific, searchable name (NOT 'drums')",
      "category": "rhythm",
      "description": "1-2 sentences. Concrete enough for a search query.",
      "role": "central",
      "notes": null
    }
  ],

  "edges": [
    {
      "from_node": "ancestor-slug",
      "from_element": "element-slug-or-null",
      "to_node": "descendant-slug",
      "to_element": "element-slug-or-null",
      "edge_type": "sampled",
      "confidence": "high",
      "is_contested": false,
      "rationale": "Why this edge exists. One sentence.",
      "sources": [
        {
          "url": "https://...",
          "source_type": "wikipedia",
          "quote": "Real quote from the page.",
          "author": null,
          "publication": "Wikipedia",
          "published_year": null
        }
      ]
    }
  ]
}
```

## Node types

| Kind | `title` | `artist` | `year` | `metadata` examples |
|---|---|---|---|---|
| `song` | Song title | Artist/band | Release year | `{"producer": "...", "label": "..."}` |
| `album` | Album title | Artist/band | Release year | `{"track_count": 12, "label": "..."}` |
| `artist` | Artist/producer name | null | null | `{"real_name": "...", "active_years": "2009-present"}` |
| `instrument` | Instrument name | null | Invention year | `{"manufacturer": "Roland", "inventor": "..."}` |

## Edge types

| Edge type | Typical from -> to | Element refs required? |
|---|---|---|
| `sampled` | song -> song | Yes |
| `interpolated` | song -> song | Yes |
| `covered` | song -> song | Yes |
| `technique_descent` | song -> song | Yes |
| `influenced_by` | artist -> artist | No |
| `first_used_on` | instrument -> song/album | No |
| `popularized_by` | instrument -> artist | No |
| `stylistic_homage` | any -> any | Optional |
| `parallel_evolution` | any -> any | Optional |

## Field rules

**node.slug, element.slug:** kebab-case, globally unique. Once created, never change — other seeds reference these slugs in their edges.

**node.kind:** one of `song`, `album`, `artist`, `instrument`.

**node.description:** standalone one-liner about what this node IS. For frontend display (tooltips, cards). Not about why it's in a particular lineage chain.

**node.metadata:** type-specific fields as a JSON object. Not validated — the frontend reads whatever is there.

**node.genres:** optional array of genre strings. Used for frontend filtering, not by pipeline agents.

**node.media_url:** canonical "listen here" link. YouTube by default. Auto-populated by the pipeline for new song nodes.

**element.category:** one of `rhythm`, `melody`, `harmony`, `timbre`, `production`, `vocal`, `arrangement`, `lyric_motif`, `instrument`, `sample`.

**element.role:** `central` (defines the song), `feature` (notable), or `background`.

**edge direction:** edges point **from ancestor (older) to descendant (newer)**.

**edge.from_element / edge.to_element:** nullable for edges between non-song nodes (e.g., `influenced_by` between artists has no element context).

**edge.confidence:** `low | medium | high`.

**edge.sources:** at least one per edge. URL must be real and fetchable.

## Backward compatibility

The loader accepts both `"song"` and `"node"` as the top-level key. Old edge keys (`from_song`/`to_song`) are also accepted alongside the new `from_node`/`to_node`. Old edge types `direct_sample` and `instrument_use` are auto-mapped to `sampled` and `technique_descent`.

## Cross-file references

The loader processes nodes and elements first across all files, then edges, so within a single run on a directory, order doesn't matter.

## Origin nodes

A node with no `edges` array (or `edges: []`) is an origin — nothing traces back further. Any node type can be an origin: instruments (TR-808), artists (DJ Screw), songs (Planet Rock). Origins are referenced as `from_node` (ancestor) targets in other seeds' edges.
