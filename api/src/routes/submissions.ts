import { Router } from 'express';
import { pool } from '../db/client';
import { Submission } from '../types';

const router = Router();

router.post('/', async (req, res) => {
  const { song_title, song_artist, song_year_hint, submitter } = req.body;

  if (typeof song_title !== 'string' || song_title.trim() === '') {
    res.status(400).json({ error: 'song_title is required' });
    return;
  }
  if (typeof song_artist !== 'string' || song_artist.trim() === '') {
    res.status(400).json({ error: 'song_artist is required' });
    return;
  }

  try {
    const result = await pool.query<Submission>(
      `INSERT INTO submissions (song_title, song_artist, song_year_hint, submitter)
       VALUES ($1, $2, $3, $4)
       RETURNING id, song_title, song_artist, song_year_hint, submitter, status, created_at`,
      [song_title.trim(), song_artist.trim(), song_year_hint ?? null, submitter ?? null]
    );
    res.status(201).json(result.rows[0]);
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: 'Database error' });
  }
});

router.get('/:id', async (req, res) => {
  try {
    const { id } = req.params;

    const result = await pool.query<Submission>(
      `SELECT id, song_title, song_artist, song_year_hint, submitter,
              status, cost_usd_total, error_message, failed_stage,
              created_at, started_at, completed_at
       FROM submissions WHERE id = $1`,
      [id]
    );

    if (result.rows.length === 0) {
      res.status(404).json({ error: 'Submission not found' });
      return;
    }

    res.json(result.rows[0]);
  } catch (err) {
    console.error(err);
    res.status(500).json({ error: 'Database error' });
  }
});

export default router;
