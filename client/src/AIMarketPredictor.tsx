import {
LineChart,
Line,
XAxis,
YAxis,
Tooltip,
ResponsiveContainer
} from "recharts";

import { useEffect, useState } from "react";
import { trendingStocks } from "./trendingStocks";
import { searchSymbol, stockDB } from "./symbolDatabase";
import "./AIMarketPredictor.css";

const API_BASE = import.meta.env.VITE_API_BASE || "https://tradedeck-ltby.onrender.com";

export default function AIMarketPredictor(){

const [symbol,setSymbol] = useState("");
const [quote,setQuote] = useState<any>(null);
const [prediction,setPrediction] = useState<any>(null);

const [history,setHistory] = useState<{time:string,price:number}[]>([]);

const [suggestions,setSuggestions] = useState<any[]>([]);
const [showSuggestions,setShowSuggestions] = useState(false);

const [loading,setLoading] = useState(false);
const [error,setError] = useState<string | null>(null);
const [predictionHistory,setPredictionHistory] = useState<any[]>([]);
const [settling,setSettling] = useState(false);
const [trackingMessage,setTrackingMessage] = useState("");

async function refreshPredictionHistory(){
  try{
    const response = await fetch(`${API_BASE}/api/predictions/history?limit=30`);
    if(!response.ok) return;
    const data = await response.json();
    setPredictionHistory(Array.isArray(data.records) ? data.records : []);
  }catch{ /* history is an optional dashboard enhancement */ }
}

async function settlePredictionOutcomes(){
  setSettling(true);
  setTrackingMessage("");
  try{
    const response = await fetch(`${API_BASE}/api/predictions/settle`,{method:"POST"});
    const data = await response.json();
    if(!response.ok) throw new Error(data.error || "Outcome refresh failed");
    setTrackingMessage(`Settled ${data.settled ?? 0} horizon outcomes; ${data.pending ?? 0} still pending.`);
    await refreshPredictionHistory();
  }catch(err:any){
    setTrackingMessage(err?.message || "Could not refresh outcomes.");
  }finally{
    setSettling(false);
  }
}

useEffect(()=>{ refreshPredictionHistory(); },[]);


/* SEARCH */

function handleChangeInput(value:string){

setSymbol(value);

const q=value.trim();

if(!q){
setSuggestions(trendingStocks);
setShowSuggestions(true);
return;
}

const found = searchSymbol(q).slice(0,12);

setSuggestions(found);
setShowSuggestions(found.length>0);

}


/* PREDICT */

async function handlePredict(){

if(!symbol) return;

setPrediction(null);
setError(null);
setLoading(true);

let sym = symbol.trim().toUpperCase();

const found = stockDB.find(s=>s.symbol===sym);

if(found){
if(found.exchange==="NSE") sym=sym+".NS";
if(found.exchange==="BSE") sym=sym+".BO";
if(found.exchange==="CRYPTO") sym=sym+"-USD";
}

try{

const quoteRes = await fetch(`${API_BASE}/api/quote/${sym}`);
const quoteData = await quoteRes.json();

if(!quoteRes.ok){
setError("Quote failed");
setLoading(false);
return;
}

setQuote(quoteData);

const predRes = await fetch(`${API_BASE}/api/predict`,{
method:"POST",
headers:{
"Content-Type":"application/json"
},
body:JSON.stringify({symbol:sym})
});

const predData = await predRes.json();

if(!predRes.ok){
setError(predData.error || "Prediction failed");
setLoading(false);
return;
}

setPrediction(predData);
await refreshPredictionHistory();

setHistory(prev=>[
...prev.slice(-29),
{
time:new Date().toLocaleTimeString(),
price:quoteData.current
}
]);

}catch{
setError("Network error");
}finally{
setLoading(false);
}

}


/* FORMAT */

function fmt(v:any){
const num = Number(v);
if(isNaN(num)) return "-";
return num.toLocaleString(undefined,{maximumFractionDigits:2});
}

const isPos = quote && quote.change>=0;


/* UI */

return(

<div className="predictor-root">

<h1 className="predictor-title">
TradeDeck AI Predictor
</h1>


<div className="predictor-search-row">

<input
className="predictor-search-input"
placeholder="Search stocks, crypto, forex..."
value={symbol}
onChange={(e)=>handleChangeInput(e.target.value)}
onFocus={()=>setShowSuggestions(true)}
onBlur={()=>setTimeout(()=>setShowSuggestions(false),200)}
/>

<button
className="predictor-search-button"
onClick={handlePredict}
disabled={loading}
>
{loading ? "Analyzing..." : "Predict"}
</button>

{showSuggestions && suggestions.length>0 && (

<div className="predictor-suggestion-card">

{suggestions.map((s:any,i)=>{

const sym = s.symbol || s;

return(

<div
key={i}
className="predictor-suggestion-item"
onMouseDown={()=>{
setSymbol(sym);
setShowSuggestions(false);
}}
>

<div className="suggestion-symbol">
{sym}
</div>

{s.name && (
<div className="suggestion-company">
{s.name}
</div>
)}

</div>

);

})}

</div>

)}

</div>


{error && (
<div className="predictor-card predictor-error">
{error}
</div>
)}


{quote && (

<div className="predictor-card">

<h2>{quote.symbol}</h2>

<div className="predictor-price">
{fmt(quote.current)}
</div>

<div className={isPos ? "pos":"neg"}>
{isPos ? "▲":"▼"} {fmt(quote.change)}
</div>

</div>

)}


{prediction && (
  <div className="predictor-card predictor-results">
    <div className="predictor-results-heading">
      <div>
        <h3>TradeDeck ML Forecast</h3>
        <p>{prediction.system} · {prediction.dataSource} · As of {String(prediction.asOf || "").slice(0, 10)}</p>
      </div>
      <span className="predictor-live-tag">MODEL OUTPUT</span>
    </div>
    <div className="predictor-meta-grid">
      <div><span>Daily candles</span><b>{prediction.historyRows ?? "—"}</b></div>
      <div><span>Training samples</span><b>{prediction.horizons?.[0]?.trainingSamples ?? "—"}</b></div>
      <div><span>Validation</span><b>Chronological</b></div>
    </div>
    <div className="predictor-horizon-grid">
      {(prediction.horizons || []).map((item:any) => (
        <section className="predictor-horizon-card" key={item.horizonDays}>
          <div className="predictor-horizon-top">
            <h4>{item.horizonDays} trading {item.horizonDays === 1 ? "day" : "days"}</h4>
            <strong className={item.signal === "BUY" ? "risk-low" : item.signal === "SELL" ? "risk-high" : "risk-medium"}>{item.signal}</strong>
          </div>
          <div className="predictor-probability-row">
            <div><span>Probability up</span><b>{item.probabilityUp}%</b></div>
            <div><span>Probability down</span><b>{item.probabilityDown}%</b></div>
          </div>
          <div className="predictor-probability-bar"><i style={{width:`${item.probabilityUp}%`}} /></div>
          <div className="predictor-metric-grid">
            <div><span>Expected return</span><b className={item.expectedReturnPct >= 0 ? "risk-low" : "risk-high"}>{item.expectedReturnPct > 0 ? "+" : ""}{item.expectedReturnPct}%</b></div>
            <div><span>Indicative price</span><b>{fmt(item.forecastPrice)}</b></div>
            <div><span>Holdout accuracy</span><b>{item.validation?.accuracy ?? "—"}%</b></div>
            <div><span>Balanced accuracy</span><b>{item.validation?.balancedAccuracy ?? "—"}%</b></div>
            <div><span>Precision / Recall</span><b>{item.validation?.precision ?? "—"}% / {item.validation?.recall ?? "—"}%</b></div>
            <div><span>Walk-forward accuracy</span><b>{item.walkForwardAccuracy ?? "—"}%</b></div>
            <div><span>F1 score</span><b>{item.validation?.f1 ?? "—"}%</b></div>
            <div><span>Annualized volatility</span><b>{item.annualizedVolatilityPct ?? "—"}%</b></div>
          </div>
          <div className="predictor-v3-panel">
            <h5>Selected ensemble</h5>
            {(item.modelEnsemble || []).map((model:any)=>(
              <div className="predictor-v3-row" key={model.name}>
                <span>{model.name}</span><b>{model.weightPct}%</b>
              </div>
            ))}
            <div className="predictor-v3-row"><span>Calibrated holdout Brier</span><b>{item.validation?.brierScore ?? "—"}</b></div>
            <div className="predictor-v3-row"><span>Walk-forward Brier</span><b>{item.walkForwardBrierScore ?? "—"}</b></div>
          </div>
          {item.backtest && (
            <div className="predictor-v3-panel">
              <h5>Historical backtest</h5>
              <div className="predictor-v3-row"><span>Strategy return</span><b className={item.backtest.strategyReturnPct >= 0 ? "risk-low" : "risk-high"}>{item.backtest.strategyReturnPct}%</b></div>
              <div className="predictor-v3-row"><span>Buy &amp; hold</span><b>{item.backtest.buyHoldBenchmarkReturnPct}%</b></div>
              <div className="predictor-v3-row"><span>Maximum drawdown</span><b className="risk-high">{item.backtest.maxDrawdownPct}%</b></div>
              <div className="predictor-v3-row"><span>Win rate / exposure</span><b>{item.backtest.winRatePct ?? "—"}% / {item.backtest.exposurePct}%</b></div>
              <div className="predictor-v3-row"><span>Trades / Sharpe</span><b>{item.backtest.trades} / {item.backtest.annualizedSharpe ?? "—"}</b></div>
            </div>
          )}
          {item.calibration && <p className="predictor-validation-note">Calibration: {item.calibration.method}. Holdout Brier before/after: {item.calibration.holdoutBrierBefore ?? "—"} / {item.calibration.holdoutBrierAfter ?? "—"}.</p>}
          <p className="predictor-validation-note">Holdout observations: {item.validationSamples}. Metrics are historical test results, not future accuracy.</p>
        </section>
      ))}
    </div>
    <div className="predictor-section predictor-model-comparison">
      <h4>Candidate model comparison</h4>
      <p>Development-only out-of-fold scores used for ensemble selection. Lower Brier score is better; this is not a guarantee of future performance.</p>
      <div className="predictor-comparison-table">
        {(prediction.horizons?.[0]?.modelComparison || []).map((model:any)=>(
          <div className="predictor-comparison-row" key={model.name}>
            <b>{model.name}</b><span>Brier {model.brierScore}</span><span>OOF accuracy {model.walkForwardAccuracy}%</span>
          </div>
        ))}
      </div>
    </div>
    <div className="predictor-section">
      <h4>How this forecast is produced</h4>
      <p>Market-regime, trend, momentum, volatility, range and volume features feed a development-selected ensemble. Platt calibration is fitted on development out-of-fold predictions, then assessed on an untouched chronological holdout.</p>
      <p>Backtests use non-overlapping horizon intervals, long/flat positioning, entry/exit hysteresis and transaction costs on position changes. Results are historical simulations, not expected future returns.</p>
    </div>
    <div className="predictor-warning">
      <h4>Risk and limitations</h4>
      <p>{prediction.disclaimer}</p>
      <p>Market gaps, fees, slippage, liquidity, corporate actions and breaking news can materially change outcomes. This is not a trading instruction.</p>
    </div>
  </div>
)}

<div className="predictor-card predictor-tracking-card">
  <div className="predictor-results-heading">
    <div><h3>Prediction performance tracker</h3><p>Saved forecasts and settled outcomes from this TradeDeck backend.</p></div>
    <button className="predictor-track-button" onClick={settlePredictionOutcomes} disabled={settling}>{settling ? "Refreshing..." : "Refresh outcomes"}</button>
  </div>
  {trackingMessage && <p className="predictor-validation-note">{trackingMessage}</p>}
  {predictionHistory.length === 0 ? <p className="predictor-validation-note">No saved predictions yet. New API forecasts will appear here.</p> : (
    <div className="predictor-history-list">
      {predictionHistory.slice(0,12).map((record:any)=>(
        <div className="predictor-history-item" key={record.id}>
          <div><b>{record.symbol}</b><span>{String(record.createdAt || "").replace("T"," ").slice(0,16)}</span></div>
          <div className="predictor-history-horizons">
            {(record.horizons || []).map((h:any)=>(
              <span key={h.horizonDays} className={h.outcomeStatus === "settled" ? (h.directionCorrect ? "risk-low" : "risk-high") : "risk-medium"}>
                {h.horizonDays}D {h.signal} · {h.outcomeStatus === "settled" ? `${h.actualReturnPct}% actual` : "pending"}
              </span>
            ))}
          </div>
        </div>
      ))}
    </div>
  )}
</div>

<p className="predictor-disclaimer">
Market forecasts are probabilistic research outputs, not guaranteed returns or financial advice.
</p>

</div>

);

}