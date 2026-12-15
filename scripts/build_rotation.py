import io, json, os, re, sys
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import yfinance as yf
import requests

NIFTY500_CSV = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"
HEADERS = {"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36","Accept":"text/csv,*/*"}
OUT = "data/rotation.json"

def theme_for(name, industry):
    s=(str(name)+" "+str(industry)).lower()
    rules=[
      ("Aerospace & Defence",r"defen[cs]e|aerospace|missile|drone"),
      ("Railways & Mobility",r"railway|railroads|wagon|locomotive|metro rail"),
      ("Power & Renewables",r"power generation|renewable|solar|wind energy|electric utilities|transmission|green energy"),
      ("EV & Batteries",r"electric vehicle|battery|lithium|auto.?ancill|automobile"),
      ("Electronics & EMS",r"electronics|electrical equipment|semiconductor|consumer electronics"),
      ("Capital Goods & Manufacturing",r"industrial products|industrial manufacturing|capital goods|engineering|machinery"),
      ("Infrastructure & Construction",r"construction|infrastructure|cement|building materials"),
      ("Chemicals & Specialty Materials",r"chemical|fertilizer|petrochemical|fluorochemical"),
      ("Pharma & Healthcare",r"pharma|pharmaceutical|healthcare|hospital|diagnostic|biotechnology"),
      ("IT & Digital",r"software|information technology|it services|internet|digital"),
      ("Banks",r"bank"),
      ("NBFCs & Financials",r"finance|financial services|non banking|asset management|insurance|capital markets"),
      ("Consumer & Retail",r"fmcg|consumer|retail|food products|personal care"),
      ("Metals & Mining",r"metal|mining|steel|aluminium|copper"),
      ("Oil, Gas & Energy",r"oil|gas|petroleum|refiner"),
      ("Textiles & Apparel",r"textile|apparel|garment"),
      ("Sugar & Ethanol",r"sugar|ethanol|distiller"),
      ("Real Estate",r"real estate|property"),
      ("Telecom",r"telecom"),
      ("Logistics & Shipping",r"logistics|shipping|port|transport"),
      ("Hotels & Tourism",r"hotel|tourism|travel"),
    ]
    return [label for label,pat in rules if re.search(pat,s)] or ["Diversified & Other"]

def download_universe():
    r=requests.get(NIFTY500_CSV,headers=HEADERS,timeout=30); r.raise_for_status()
    df=pd.read_csv(io.BytesIO(r.content)); df.columns=[c.strip() for c in df.columns]
    symcol=next((c for c in df.columns if c.lower()=="symbol"),None)
    indcol=next((c for c in df.columns if "industry" in c.lower()),None)
    if not symcol or not indcol: raise RuntimeError("Nifty 500 constituent file schema changed; refusing to publish incomplete data.")
    namecol=next((c for c in df.columns if "company" in c.lower()),symcol)
    df=df[[symcol,indcol,namecol]].dropna(subset=[symcol,indcol]).drop_duplicates(subset=[symcol])
    df.columns=["Symbol","Sector","Company"]
    df["Ticker"]=df.Symbol.astype(str).str.strip()+".NS"
    return df

def fetch_prices(tickers):
    pieces=[]
    for start in range(0,len(tickers),60):
        batch=tickers[start:start+60]
        raw=yf.download(batch,period="8mo",interval="1d",auto_adjust=True,progress=False,threads=True,group_by="ticker")
        if raw.empty: continue
        if isinstance(raw.columns,pd.MultiIndex):
            for t in batch:
                try:
                    close=raw[t]["Close"].dropna()
                    if len(close): pieces.append(close.rename(t))
                except Exception: pass
        elif len(batch)==1:
            close=raw["Close"].dropna()
            if len(close): pieces.append(close.rename(batch[0]))
    if not pieces: raise RuntimeError("Yahoo Finance returned no price history.")
    return pd.concat(pieces,axis=1).sort_index().ffill(limit=2)

def metrics(symbols, prices, benchmark_ret):
    cols=[s for s in symbols if s in prices.columns and prices[s].dropna().shape[0]>=55]
    if not cols: return None
    frame=prices[cols]
    last=frame.dropna(how="all").index[-1]
    # Require a recent close, avoid ranking stale/delisted symbols as current.
    recent=frame.loc[last].dropna().index.tolist()
    if len(recent)<2: return None
    frame=frame[recent]
    close=frame.loc[last]
    ret=lambda n: (close/frame.iloc[-(n+1)]-1)*100 if len(frame)>n else pd.Series(index=close.index,dtype=float)
    r1=(close/frame.iloc[-2]-1)*100 if len(frame)>1 else pd.Series(dtype=float)
    r5=ret(5); r21=ret(21); r63=ret(63)
    ma20=frame.rolling(20).mean().iloc[-1]
    ma50=frame.rolling(50).mean().iloc[-1]
    prev_i=max(0,len(frame)-6)
    prev50=frame.rolling(50).mean().iloc[prev_i] if len(frame)>prev_i else ma50
    b20=(close>ma20).mean()*100
    b50=(close>ma50).mean()*100
    prev_b50=(frame.iloc[prev_i]>prev50).mean()*100
    median1=float(r1.median()); median5=float(r5.median()); median21=float(r21.median()); median63=float(r63.median())
    rs=median21-benchmark_ret
    breadth_delta=float(b50-prev_b50)
    # Transparent score: medium-term relative strength 45%, 1W momentum 25%, breadth 30%.
    score=0.45*rs+0.25*median5+0.30*(b50-50)/5
    return {"stocks":len(recent),"ret_1d":round(median1,2),"ret_1w":round(median5,2),"ret_1m":round(median21,2),"ret_3m":round(median63,2),
      "breadth20":round(float(b20),1),"breadth50":round(float(b50),1),"breadth50_change":round(breadth_delta,1),
      "rs_1m":round(float(rs),2),"score":round(float(score),2)}

def signal(x):
    if x["score"]>=5 and x["breadth50"]>=60 and x["breadth50_change"]>=0: return "Leading"
    if x["score"]>0 and (x["breadth50_change"]>=3 or x["ret_1w"]>0): return "Improving"
    if x["score"]<=-5 and x["breadth50"]<40: return "Lagging"
    if x["score"]<0 and x["breadth50_change"]<=-3: return "Weakening"
    return "Mixed"

def main():
    uni=download_universe()
    prices=fetch_prices(uni.Ticker.tolist()+["^CRSLDX"])
    prices=prices.dropna(how="all")
    if len(prices)<65: raise RuntimeError("Insufficient history to calculate 3-month returns and 50-DMA.")
    bench=prices["^CRSLDX"].dropna()
    if len(bench)<22: raise RuntimeError("Nifty 500 benchmark data unavailable.")
    bret=float((bench.iloc[-1]/bench.iloc[-22]-1)*100)
    def aggregate(col):
        out=[]
        for group,part in uni.groupby(col):
            x=metrics(part.Ticker.tolist(),prices,bret)
            if not x or x["stocks"]<3: continue
            x.update(name=str(group),signal=signal(x))
            out.append(x)
        return sorted(out,key=lambda z:z["score"],reverse=True)
    sectors=aggregate("Sector")
    themed=uni.copy()
    themed["Theme"]=themed.apply(lambda r:theme_for(r.Company,r.Sector),axis=1)
    themed=themed.explode("Theme")
    themes=aggregate("Theme") if False else []
    for group,part in themed.groupby("Theme"):
        x=metrics(part.Ticker.tolist(),prices,bret)
        if x and x["stocks"]>=3:
            x.update(name=str(group),signal=signal(x)); themes.append(x)
    themes.sort(key=lambda z:z["score"],reverse=True)
    # Broad market breadth from Nifty 500 constituents.
    allx=metrics(uni.Ticker.tolist(),prices,bret)
    payload={"as_of":str(prices.index[-1].date()),"generated_at":datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="minutes"),
      "source":"Nifty 500 constituents + Yahoo Finance EOD prices","market_breadth50":allx["breadth50"] if allx else None,
      "sectors":sectors,"themes":themes,
      "note":"Automated end-of-day snapshot. Constituents from the Nifty Indices Nifty 500 CSV; adjusted daily prices via Yahoo Finance (unofficial, may be delayed, incomplete or rate-limited). Industry names are used as sector groups; themes are heuristic overlapping baskets derived from company/industry text. Returns are median constituent returns. Rotation score = 45% 1M relative strength vs Nifty 500 + 25% 1W return + 30% normalized 50-DMA breadth. Breadth change compares the latest session with five sessions earlier. Not investment advice."}
    os.makedirs("data",exist_ok=True)
    with open(OUT,"w") as f: json.dump(payload,f,separators=(",",":"))
    print(f"Published {len(sectors)} sectors and {len(themes)} themes for {payload['as_of']}")

if __name__=="__main__": main()
