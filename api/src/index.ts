import express from 'express';
import dotenv from 'dotenv';
import graphRouter from './routes/graph';
import nodesRouter from './routes/nodes';
import elementsRouter from './routes/elements';
import submissionsRouter from './routes/submissions';

dotenv.config();

const app = express();
const port = process.env.PORT ?? 3001;

app.use(express.json());
app.use('/api/graph', graphRouter);
app.use('/api/nodes', nodesRouter);
app.use('/api/elements', elementsRouter);
app.use('/api/submissions', submissionsRouter);

app.get('/health', (req, res) => {
    res.json({ status: 'ok' });
});

app.listen(port, () => {
    console.log(`Server running on port ${port}`);
});
