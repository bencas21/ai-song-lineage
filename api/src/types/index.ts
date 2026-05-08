export interface Node {
  id: number;
  slug: string;
  title: string;
  artist: string | null;
  year: number | null;
  album: string | null;
  kind: "song" | "album" | "artist" | "instrument";
  description: string | null;
  metadata: Record<string, unknown> | null;
  genres: string[] | null;
  notes: string | null;
  media_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface Element {
  id: number;
  slug: string;
  name: string;
  category:
    | "rhythm"
    | "melody"
    | "harmony"
    | "timbre"
    | "production"
    | "vocal"
    | "arrangement"
    | "lyric_motif"
    | "instrument"
    | "sample";
  description: string | null;
  // embedding column omitted — 12KB per row, useless to the frontend
  created_at: string;
}

export interface LineageEdge {
  id: number;
  from_node_id: number;
  from_element_id: number | null;
  to_node_id: number;
  to_element_id: number | null;
  edge_type:
    | "sampled"
    | "interpolated"
    | "covered"
    | "technique_descent"
    | "influenced_by"
    | "first_used_on"
    | "popularized_by"
    | "stylistic_homage"
    | "parallel_evolution";
  confidence: "low" | "medium" | "high" | "contextual";
  is_contested: boolean;
  rationale: string | null;
  submission_id: number | null;
  created_at: string;
}

export interface EdgeSource {
  id: number;
  edge_id: number;
  url: string;
  source_type:
    | "interview"
    | "academic"
    | "journalism"
    | "documentary"
    | "liner_notes"
    | "wikipedia"
    | "fan_wiki"
    | "forum"
    | "video"
    | "other";
  quote: string | null;
  author: string | null;
  publication: string | null;
  published_year: number | null;
  validator_status:
    | "unverified"
    | "verified"
    | "partial"
    | "claim_not_found"
    | "url_dead"
    | "paywalled";
  validator_notes: string | null;
  validated_at: string | null;
  created_at: string;
}

export interface Submission {
  id: number;
  song_title: string;
  song_artist: string;
  song_year_hint: number | null;
  submitter: string | null;
  status:
    | "queued"
    | "decomposing"
    | "researching"
    | "validating"
    | "integrating"
    | "reviewing"
    | "awaiting_human"
    | "auto_approved"
    | "applied"
    | "rejected"
    | "failed";
  cost_usd_total: string;
  error_message: string | null;
  failed_stage: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}
