const express = require('express');
const cors = require('cors');
require('dotenv').config();

const creditsRouter = require('./routes/credits');

const app = express();
const PORT = process.env.PORT || 3001;

const allowedOrigins = (process.env.CORS_ORIGINS || '')
  .split(',').map((origin) => origin.trim()).filter(Boolean);
app.use(cors({
  origin(origin, callback) {
    if (!origin || allowedOrigins.length === 0 || allowedOrigins.includes(origin)) {
      return callback(null, true);
    }
    return callback(null, false);
  },
}));
app.use(express.json());

app.use('/api/credits', creditsRouter);

const blockchain = require('./services/blockchain');

app.get('/health', (req, res) => {
  res.status(200).json({
    status: 'UP',
    blockchain: blockchain.BLOCKCHAIN_READY,
    timestamp: new Date(),
  });
});

const HOST = process.env.HOST || '0.0.0.0';

app.listen(PORT, HOST, () => {
  console.log(`CarbonX blockchain backend running on http://${HOST}:${PORT}`);
});

