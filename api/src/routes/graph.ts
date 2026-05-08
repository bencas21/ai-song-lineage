import { Router } from 'express';
import { pool } from '../db/client';
import { Node, LineageEdge } from '../types';

const router = Router();

router.get('/', async (req, res) => {
  try {
    const nodesResult = await pool.query<Node>(
      'SELECT id, slug, title, artist, year, album, kind, description, genres, notes, media_url, created_at, updated_at FROM nodes ORDER BY year NULLS LAST, title'
    );
    const edgesResult = await pool.query<LineageEdge>(
      'SELECT id, from_node_id, from_element_id, to_node_id, to_element_id, edge_type, confidence, is_contested, rationale, submission_id, created_at FROM lineage_edges'
    );
    res.json({
      nodes: nodesResult.rows,
      edges: edgesResult.rows,
    });
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: 'Database error' });
  }
});

export default router;
