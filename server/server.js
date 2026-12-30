require("dotenv").config();

const express = require("express");
const axios = require("axios");
const cors = require("cors");
const ti = require("technicalindicators");
const { execFile } = require("child_process");
const path = require("path");
const fs = require("fs");
const crypto = require("crypto");
const { promisify } = require("util");
const execFileAsync = promisify(execFile);
const predictionCache = new Map();
const predictionLogPath = path.join(__dirname, "prediction_log.json");

function readPredictionLog() {
  try {
    const parsed = JSON.parse(fs.readFileSync(predictionLogPath, "utf8"));
    return Array.isArray(parsed) ? parsed : [];
  } catch (_) {
    return [];
  }
}

function writePredictionLog(records) {
  const tempPath = predictionLogPath + ".tmp";
  fs.writeFileSync(tempPath, JSON.stringify(records.slice(-5000), null, 2));
  fs.renameSync(tempPath, predictionLogPath);
}

const app = express();

app.use(cors());
app.use(express.json());

const PORT = process.env.PORT || 4000;

/* ---------------- SYMBOL RESOLVER ---------------- */

async function resolveSymbol(input){

if(!input) return null;

const s = input.trim().toUpperCase();

if(
s.includes(".NS") ||
s.includes(".BO") ||
s.includes("-USD") ||
s.includes("=X")
){
return s;
}

try{
const r = await axios.get(
`https://query1.finance.yahoo.com/v1/finance/search?q=${s}&quotesCount=1`,
{ timeout:10000, headers:{'User-Agent':'Mozilla/5.0'} }
);

if(r.data.quotes?.length){
return r.data.quotes[0].symbol;
}
}catch(err){
console.log("SYMBOL ERROR:",err.message);
}

return s;
}

/* ---------------- QUOTE ---------------- */

async function fetchQuote(symbol){

try{
const r = await axios.get(
`https://query1.finance.yahoo.com/v8/finance/chart/${symbol}?range=5d&interval=5m`,
{ timeout:10000, headers:{'User-Agent':'Mozilla/5.0'} }
);

const result = r.data?.chart?.result?.[0];
if(!result) return null;

const quote = result.indicators?.quote?.[0];
if(!quote) return null;

const closes = (quote.close || []).filter(v=>v!==null);
if(!closes.length) return null;

const price = closes[closes.length-1];
const prev = result.meta?.previousClose || price;

return{
symbol,
current:price,
change:price-prev,
changePct:((price-prev)/prev)*100
};

}catch(err){
console.log("QUOTE ERROR:",err.message);
return null;
}
}

/* ---------------- QUOTE API ---------------- */

app.get("/api/quote/:symbol", async(req,res)=>{
try{
const resolved = await resolveSymbol(req.params.symbol);
const data = await fetchQuote(resolved);

if(!data) return res.status(500).json({error:"Quote failed"});

res.json(data);

}catch(err){
res.status(500).json({error:"Quote failed"});
}
});

/* ---------------- PREDICTION HISTORY / OUTCOME TRACKING ---------------- */

app.get("/api/predictions/history", (req, res) => {
  const limit = Math.min(200, Math.max(1, Number(req.query.limit) || 50));
  const records = readPredictionLog().slice(-limit).reverse();
  res.json({ count: records.length, records });
});

app.post("/api/predictions/settle", async (req, res) => {
  try {
    const python = process.env.PYTHON_BIN || (process.platform === "win32" ? "python" : "python3");
    const script = path.join(__dirname, "prediction_tracker.py");
    const { stdout } = await execFileAsync(python, [script, predictionLogPath], {
      timeout: 180000, maxBuffer: 4 * 1024 * 1024,
      env: { ...process.env, PYTHONUNBUFFERED: "1" }
    });
    const result = JSON.parse(stdout.trim());
    if (result.error) return res.status(422).json(result);
    res.json(result);
  } catch (err) {
    console.error("PREDICTION SETTLEMENT ERROR:", err.message);
    res.status(502).json({ error: "Could not update prediction outcomes", detail: process.env.NODE_ENV === "development" ? err.message : undefined });
  }
});

/* ---------------- MULTI-HORIZON ML PREDICTION ENGINE ---------------- */

app.post("/api/predict", async (req, res) => {
  try {
    const requested = String(req.body?.symbol || "").trim();
    if (!requested) return res.status(400).json({ error: "A market symbol is required" });
    const resolved = await resolveSymbol(requested);
    const cached = predictionCache.get(resolved);
    if (cached && Date.now() - cached.createdAt < 15 * 60 * 1000) {
      return res.json({ ...cached.data, cached: true });
    }
    const python = process.env.PYTHON_BIN || (process.platform === "win32" ? "python" : "python3");
    const script = path.join(__dirname, "ml_predictor.py");
    const { stdout } = await execFileAsync(python, [script, resolved], {
      timeout: 240000,
      maxBuffer: 8 * 1024 * 1024,
      env: { ...process.env, PYTHONUNBUFFERED: "1" }
    });
    const data = JSON.parse(stdout.trim());
    if (data.error) return res.status(422).json({ error: data.error });
    data.quote = await fetchQuote(resolved);
    const record = {
      id: crypto.randomUUID(),
      symbol: resolved,
      createdAt: new Date().toISOString(),
      asOf: data.asOf,
      basePrice: Number(data.current),
      system: data.system,
      horizons: (data.horizons || []).map(item => ({
        horizonDays: item.horizonDays,
        signal: item.signal,
        probabilityUp: item.probabilityUp,
        expectedReturnPct: item.expectedReturnPct,
        forecastPrice: item.forecastPrice,
        outcomeStatus: "pending"
      }))
    };
    const records = readPredictionLog();
    records.push(record);
    writePredictionLog(records);
    data.predictionId = record.id;
    predictionCache.set(resolved, { createdAt: Date.now(), data });
    return res.json(data);
  } catch (err) {
    console.error("ML PREDICTION ERROR:", err.message);
    const timeout = err.killed || err.code === "ETIMEDOUT";
    return res.status(timeout ? 504 : 502).json({
      error: timeout ? "Model training timed out. Please retry." : "ML prediction failed. Check Python ML dependencies and market data availability.",
      detail: process.env.NODE_ENV === "development" ? err.message : undefined
    });
  }
});

/* ---------------- START ---------------- */

app.listen(PORT,()=>{
console.log("Server running on "+PORT);
});