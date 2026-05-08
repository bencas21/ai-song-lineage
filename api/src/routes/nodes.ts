import { Router } from 'express';
import { pool } from '../db/client';
import { Node, Element, LineageEdge } from '../types';

const router = Router();

router.get('/:id', async (req, res) => {
  try {
    const { id } = req.params;

    const nodeResult = await pool.query<Node>(
      'SELECT id, slug, title, artist, year, album, kind, description, genres, notes, media_url, created_at, updated_at FROM nodes WHERE id = $1',
      [id]
    );

    if (nodeResult.rows.length === 0) {
      res.status(404).json({ error: 'Node not found' });
      return;
    }

    const elementsResult = await pool.query<Element>(
      'SELECT e.id, e.slug, e.name, e.category, e.description, e.created_at FROM elements e JOIN node_elements ne ON ne.element_id = e.id WHERE ne.node_id = $1',
      [id]
    );

    const edgesResult = await pool.query<LineageEdge>(
      `SELECT id, from_node_id, from_element_id, to_node_id, to_element_id,
              edge_type, confidence, is_contested, rationale, submission_id, created_at
       FROM lineage_edges
       WHERE from_node_id = $1 OR to_node_id = $1`,
      [id]
    );

    res.json({
      ...nodeResult.rows[0],
      elements: elementsResult.rows,
      edges: edgesResult.rows,
    });
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: 'Database error' });
  }
});

export default router;
