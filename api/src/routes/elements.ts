import { Router } from 'express';
import { pool } from '../db/client';
import { Element, LineageEdge } from '../types';

const router = Router();

router.get('/:id', async (req, res) => {
  try {
    const { id } = req.params;

    const elementResult = await pool.query<Element>(
      'SELECT id, slug, name, category, description, created_at FROM elements WHERE id = $1',
      [id]
    );

    if (elementResult.rows.length === 0) {
      res.status(404).json({ error: 'Element not found' });
      return;
    }

    const edgesResult = await pool.query<LineageEdge>(
      `SELECT id, from_node_id, from_element_id, to_node_id, to_element_id,
              edge_type, confidence, is_contested, rationale, submission_id, created_at
       FROM lineage_edges
       WHERE from_element_id = $1 OR to_element_id = $1`,
      [id]
    );

    res.json({
      ...elementResult.rows[0],
      edges: edgesResult.rows,
    });
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: 'Database error' });
  }
});

export default router;
