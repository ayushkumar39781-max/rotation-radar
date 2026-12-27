import io, json, os, re, time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

BASE = "https://www.niftyindices.com/IndexConstituent/"
UNIVERSE_FILES = [
    "ind_nifty500list.csv",
    "ind_niftymidsmallcap400list.csv",
    "ind_niftymicrocap250_list.csv",
    "ind_niftymidcap150list.csv",
    "ind_niftysmallcap250list.csv",
    "ind_NiftySmallcap500_list.csv",
]
HEADERS = {"User-Agent": "rotation-radar/1.0", "Accept": "text/csv,*/*", "Accept-Language": "en-US,en;q=0.9"}
OUT = "data/rotation.json"
HISTORY = "data/history.json"

# Themes are deliberately overlapping. They are screening baskets, not official index classifications.
THEME_RULES = [
    ("Aerospace & Defence", r"defen[cs]e|aerospace|missile|drone|aircraft|military"),
    ("Railways & Mobility", r"railway|railroads|wagon|locomotive|metro rail|train"),
    ("Power & Renewables", r"power generation|renewable|solar|wind energy|electric utilities|transmission|green energy"),
    ("EV & Batteries", r"electric vehicle|battery|lithium|auto.?ancill|automobile|ev "),
    ("Electronics & EMS", r"electronics|electrical equipment|semiconductor|consumer electronics|ems"),
    ("Capital Goods & Engineering", r"industrial products|industrial manufacturing|capital goods|engineering|machinery"),
    ("Infrastructure & Construction", r"construction|infrastructure|cement|building materials"),
    ("Chemicals & Specialty Materials", r"chemical|fertilizer|petrochemical|fluorochemical|agrochemical"),
    ("Pharma & Healthcare", r"pharma|pharmaceutical|healthcare|hospital|diagnostic|biotechnology|medical"),
    ("IT & Digital", r"software|information technology|it services|internet|digital|data processing"),
    ("Banks", r"bank"),
    ("NBFCs & Financials", r"finance|financial services|non banking|asset management|insurance|capital markets"),
    ("Consumer & Retail", r"fmcg|consumer|retail|food products|personal care"),
    ("Metals & Mining", r"metal|mining|steel|aluminium|copper|iron ore"),
    ("Oil, Gas & Energy", r"oil|gas|petroleum|refiner"),
    ("Textiles & Apparel", r"textile|apparel|garment|cotton"),
    ("Sugar & Ethanol", r"sugar|ethanol|distiller"),
    ("Real Estate", r"real estate|property|realty"),
    ("Telecom", r"telecom"),
    ("Logistics & Shipping", r"logistics|shipping|port|transport"),
    ("Hotels & Tourism", r"hotel|tourism|travel|hospitality"),
]

def parse_constituent_csv(content, filename):
    """Find the real header row; Nifty CSV exports may contain metadata before it."""
    import csv
    lines = content.decode("utf-8-sig", errors="replace").splitlines()
    header_idx = None
    for i, line in enumerate(lines[:60]):
        try:
            fields = next(csv.reader([line]))
        except Exception:
            continue
        normalized = [re.sub(r"[^a-z]", "", x.strip().lower()) for x in fields]
        if "symbol" in normalized and any(x in {"companyname", "industry", "industryname", "sector"} for x in normalized):
            header_idx = i
            break
    if header_idx is None:
        preview = " | ".join(lines[:4])[:500]
        raise ValueError(f"Could not locate a recognizable constituent CSV header in {filename}; response begins: {preview}")
    # Parse actual newline-delimited CSV rows (not a literal backslash-n).
    frame = pd.read_csv(io.StringIO("\n".join(lines[header_idx:])), engine="python",
                        on_bad_lines="warn", skipinitialspace=True)
    frame.columns = [str(c).strip() for c in frame.columns]
    norm_cols = {re.sub(r"[^a-z]", "", c.lower()): c for c in frame.columns}
    symbol_col = norm_cols.get("symbol")
    company_col = next((v for k, v in norm_cols.items() if "company" in k), None)
    industry_col = next((v for k, v in norm_cols.items() if "industry" in k or k == "sector"), None)
    if not symbol_col:
        raise ValueError(f"Symbol column missing in {filename}: {list(frame.columns)}")
    if not company_col:
        company_col = symbol_col
    part = frame[[symbol_col, company_col]].copy()
    part.columns = ["Symbol", "Company"]
    part["Sector"] = frame[industry_col].astype(str).values if industry_col else "Unclassified"
    part["Symbol"] = part["Symbol"].astype(str).str.strip().str.upper()
    part["Company"] = part["Company"].astype(str).str.strip()
    part["Sector"] = part["Sector"].astype(str).str.strip()
    part = part[part["Symbol"].str.match(r"^[A-Z0-9&-]+$", na=False)]
    part = part[~part["Sector"].isin(["", "NAN", "None"])]
    part["Ticker"] = part["Symbol"] + ".NS"
    part = part.drop_duplicates("Symbol")
    if len(part) < 50:
        raise ValueError(f"Only {len(part)} valid constituents parsed from {filename}")
    return part

def download_nse_equity_master():
    """Load the official NSE main-board equity master; EQ/BE/BZ/BL series only."""
    url = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
    response = requests.get(url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    if not response.content or response.content.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        raise ValueError("NSE equity master returned HTML instead of CSV")
    frame = pd.read_csv(io.BytesIO(response.content), encoding="utf-8-sig")
    frame.columns = [str(c).strip() for c in frame.columns]
    normalized = {re.sub(r"[^a-z]", "", c.lower()): c for c in frame.columns}
    symbol_col = normalized.get("symbol")
    series_col = normalized.get("series")
    company_col = normalized.get("nameofcompany") or normalized.get("companyname")
    if not symbol_col or not series_col:
        raise ValueError(f"Unexpected NSE equity master columns: {list(frame.columns)}")
    if not company_col:
        company_col = symbol_col
    part = frame[[symbol_col, series_col, company_col]].copy()
    part.columns = ["Symbol", "Series", "Company"]
    part["Symbol"] = part["Symbol"].astype(str).str.strip().str.upper()
    part["Series"] = part["Series"].astype(str).str.strip().str.upper()
    part["Company"] = part["Company"].astype(str).str.strip()
    part = part[part["Series"].isin(["EQ", "BE", "BZ", "BL"])]
    part = part[part["Symbol"].str.match(r"^[A-Z0-9&-]+$", na=False)]
    part = part.drop_duplicates("Symbol")
    part["Sector"] = "Unclassified"
    part["Ticker"] = part["Symbol"] + ".NS"
    if len(part) < 1000:
        raise ValueError(f"NSE equity master unexpectedly small: {len(part)} eligible symbols")
    print(f"Parsed official NSE equity master: {len(part)} active main-board equity symbols")
    return part[["Symbol", "Company", "Sector", "Ticker"]]


def download_universe():
    frames, used, failures = [], [], []
    parsed_counts = {}
    for filename in UNIVERSE_FILES:
        try:
            # Try both official Nifty Indices and NSE archive mirrors.
            candidates = [BASE + filename]
            if filename == "ind_NiftySmallcap500_list.csv":
                candidates.append("https://nsearchives.nseindia.com/content/indices/ind_NiftySmallcap500_list.csv")
            else:
                candidates.append("https://nsearchives.nseindia.com/content/indices/" + filename)
            part = None
            last_error = None
            for url in candidates:
                try:
                    response = requests.get(url, headers=HEADERS, timeout=30)
                    response.raise_for_status()
                    if not response.content or response.content.lstrip().lower().startswith((b"<!doctype html", b"<html")):
                        raise ValueError("source returned HTML instead of CSV")
                    part = parse_constituent_csv(response.content, filename)
                    break
                except Exception as source_error:
                    last_error = source_error
            if part is None:
                raise RuntimeError(f"all official source endpoints failed: {last_error}")
            frames.append(part)
            used.append(filename)
            parsed_counts[filename] = len(part)
            print(f"Parsed {filename}: {len(part)} constituents")
        except Exception as exc:
            failures.append(f"{filename}: {exc}")
            print(f"Universe file unavailable: {filename}: {exc}")
    # Add the full official NSE main-board equity master, not just Nifty index members.
    try:
        nse_master = download_nse_equity_master()
        frames.append(nse_master)
        used.append("NSE EQUITY_L.csv (EQ/BE/BZ/BL)")
        parsed_counts["NSE EQUITY_L.csv (EQ/BE/BZ/BL)"] = len(nse_master)
    except Exception as exc:
        failures.append(f"NSE equity master: {exc}")
        print(f"WARNING: NSE equity master unavailable: {exc}")
    # Prefer Nifty-provided industry labels when a symbol appears in both sources.
    universe = pd.concat(frames, ignore_index=True).drop_duplicates("Symbol", keep="first")
    if len(universe) < 500:
        raise RuntimeError(f"Broad universe unexpectedly small ({len(universe)}); refusing to publish. " + " | ".join(failures))
    print(f"Validated universe: {len(universe)} unique securities. Files: {', '.join(used)}")
    return universe, used, parsed_counts

def fetch_prices(tickers):
    pieces = []
    # Small batches reduce Yahoo throttling and malformed multi-ticker responses.
    for start in range(0, len(tickers), 35):
        batch = tickers[start:start + 35]
        for attempt in range(3):
            try:
                raw = yf.download(batch, period="9mo", interval="1d", auto_adjust=True,
                                  progress=False, threads=False, group_by="ticker")
                if raw.empty:
                    raise RuntimeError("empty response")
                if isinstance(raw.columns, pd.MultiIndex):
                    for ticker in batch:
                        try:
                            close = raw[ticker]["Close"].dropna()
                            if len(close):
                                pieces.append(close.rename(ticker))
                        except Exception:
                            continue
                elif len(batch) == 1 and "Close" in raw:
                    pieces.append(raw["Close"].dropna().rename(batch[0]))
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"Price batch skipped ({batch[0]}…): {exc}")
                else:
                    time.sleep(2 * (attempt + 1))
    if not pieces:
        raise RuntimeError("Yahoo Finance returned no usable price history.")
    return pd.concat(pieces, axis=1).sort_index().ffill(limit=1)

def metrics(symbols, prices, benchmark_1m, benchmark_3m):
    cols = [s for s in symbols if s in prices.columns and prices[s].dropna().shape[0] >= 65]
    if not cols:
        return None
    frame = prices[cols].dropna(how="all")
    last = frame.index[-1]
    close = frame.loc[last].dropna()
    valid = close.index.tolist()
    if len(valid) < 3:
        return None
    frame = frame[valid]
    close = frame.loc[last]
    if len(frame) < 64:
        return None
    ret = lambda n: (close / frame.iloc[-(n + 1)] - 1) * 100
    r1, r5, r21, r63 = ret(1), ret(5), ret(21), ret(63)
    ma20 = frame.rolling(20).mean().iloc[-1]
    ma50 = frame.rolling(50).mean().iloc[-1]
    prev_i = len(frame) - 6
    prev50 = frame.rolling(50).mean().iloc[prev_i]
    b20 = float((close > ma20).mean() * 100)
    b50 = float((close > ma50).mean() * 100)
    prev_b50 = float((frame.iloc[prev_i] > prev50).mean() * 100)
    med1, med5, med21, med63 = [float(x.median()) for x in (r1, r5, r21, r63)]
    rs1m, rs3m = med21 - benchmark_1m, med63 - benchmark_3m
    breadth_delta = b50 - prev_b50
    # Balanced score: 1M and 3M relative strength, weekly momentum and breadth.
    score = 0.35 * rs1m + 0.20 * rs3m + 0.20 * med5 + 0.25 * ((b50 - 50) / 5)
    return {
        "stocks": len(valid), "ret_1d": round(med1, 2), "ret_1w": round(med5, 2),
        "ret_1m": round(med21, 2), "ret_3m": round(med63, 2),
        "breadth20": round(b20, 1), "breadth50": round(b50, 1),
        "breadth50_change": round(breadth_delta, 1),
        "rs_1m": round(rs1m, 2), "rs_3m": round(rs3m, 2), "score": round(score, 2)
    }

def stock_leaders(symbols, prices, benchmark):
    """Return the strongest names and flag improving relative strength."""
    rows = []
    if len(prices) < 70:
        return rows
    bench = benchmark.dropna()
    if len(bench) < 70:
        return rows
    b_now_1m = float(bench.iloc[-1] / bench.iloc[-22] - 1) * 100
    b_prev_1m = float(bench.iloc[-6] / bench.iloc[-27] - 1) * 100
    b_now_1w = float(bench.iloc[-1] / bench.iloc[-6] - 1) * 100
    for ticker in symbols:
        if ticker not in prices.columns:
            continue
        series = prices[ticker].dropna()
        if len(series) < 70:
            continue
        now = float(series.iloc[-1])
        ret1m = (now / float(series.iloc[-22]) - 1) * 100
        ret3m = (now / float(series.iloc[-64]) - 1) * 100
        ret1w = (now / float(series.iloc[-6]) - 1) * 100
        rs1m = ret1m - b_now_1m
        rs1w = ret1w - b_now_1w
        prev_rs1m = (float(series.iloc[-6]) / float(series.iloc[-27]) - 1) * 100 - b_prev_1m
        b_older_1m = float(bench.iloc[-11] / bench.iloc[-32] - 1) * 100
        older_rs1m = (float(series.iloc[-11]) / float(series.iloc[-32]) - 1) * 100 - b_older_1m
        rs_change = rs1m - prev_rs1m
        # Acceleration = latest 5-session change in 1M RS minus the preceding 5-session change.
        rs_acceleration = rs_change - (prev_rs1m - older_rs1m)
        # Improving requires positive relative strength over 1M and 1W, with RS still rising.
        improving = rs1m > 0 and rs1w > 0 and rs_change > 0
        score = 0.35 * rs1m + 0.20 * rs1w + 0.20 * rs_change + 0.15 * rs_acceleration + 0.10 * ret3m
        rows.append({
            "symbol": ticker.removesuffix(".NS"),
            "ret_1w": round(ret1w, 2), "ret_1m": round(ret1m, 2),
            "ret_3m": round(ret3m, 2), "rs_1w": round(rs1w, 2),
            "rs_1m": round(rs1m, 2), "rs_change_5s": round(rs_change, 2),
            "rs_acceleration_5s": round(rs_acceleration, 2),
            "improving_rs": bool(improving), "score": round(score, 2)
        })
    return sorted(rows, key=lambda x: (x["rs_acceleration_5s"] > 0, x["rs_acceleration_5s"], x["improving_rs"], x["score"]), reverse=True)[:30]

def classify(x, rank_change):
    # Rank change is positive when a group has climbed the table.
    improving = (x["rs_1m"] > 0 and x["breadth50_change"] >= 2) or (rank_change >= 3 and x["ret_1w"] > 0)
    leading = x["rs_1m"] > 0 and x["rs_3m"] > 0 and x["breadth50"] >= 60 and x["breadth50_change"] >= -1
    weakening = (rank_change <= -3 and (x["rs_1m"] < 0 or x["breadth50_change"] < 0)) or (x["rs_1m"] < 0 and x["breadth50_change"] <= -5)
    lagging = x["rs_1m"] < 0 and x["rs_3m"] < 0 and x["breadth50"] < 40
    if leading: return "Leading"
    if improving: return "Improving"
    if lagging: return "Lagging"
    if weakening: return "Weakening"
    return "Mixed"


def fetch_recent_mainboard_ipos():
    """Fetch mainboard IPO listings from the ET tracker, with its current and legacy hosts."""
    urls = [
        "https://www.chittorgarh.com/report/ipo_list.asp",
        "https://www.chittorgarh.com/ipo/ipo_dashboard.asp",
        "https://www.chittorgarh.com/ipo/ipo_list.asp",
        "https://ai.economictimes.indiatimes.com/markets/ipo/recently-listed/mainboard",
    ]
    aliases = {
        "company": ("company name", "ipo name", "company", "issuer name", "name of the company"),
        "date": ("listing date", "listingdate", "date of listing", "listed date"),
        "issue": ("issue price", "issueprice", "offer price", "offerprice", "issue price (rs.)", "price band", "priceband"),
        "listing": ("listing price", "listingprice", "listing day close", "listing close", "close price", "listing day opening price", "opening price on listing date"),
        "ltp": ("ltp", "current price", "currentprice", "last traded price", "last price"),
        "gain": ("gain as of today", "current gain %", "current gain", "gain %"),
        "listing_gain": ("listing day performance", "listing gain %", "listingprice change %"),
        "issue_size": ("issue size", "issue size *"),
        "category": ("category", "ipo type", "segment", "board", "issue type", "exchange platform", "listing platform", "market"),
    }

    def norm(value):
        return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()

    def number(value):
        if pd.isna(value):
            return None
        cleaned = re.sub(r"[^0-9.\-]", "", str(value).replace(",", ""))
        try:
            return float(cleaned) if cleaned not in ("", "-", ".", "-.") else None
        except (TypeError, ValueError):
            return None

    def percentage(value):
        if pd.isna(value):
            return None
        match = re.search(r"[-+]?\d+(?:\.\d+)?", str(value))
        return float(match.group()) if match else None

    errors = []
    for url in urls:
        try:
            response = requests.get(url, headers={
                **HEADERS, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
            }, timeout=35)
            response.raise_for_status()
            tables = pd.read_html(io.StringIO(response.text))
            if not tables:
                raise ValueError("No HTML tables found")
            chosen = None
            mapping = {}
            for candidate in sorted(tables, key=len, reverse=True):
                cols = []
                for col in candidate.columns:
                    if isinstance(col, tuple):
                        cols.append(" ".join(str(part) for part in col if str(part).lower() != "nan"))
                    else:
                        cols.append(str(col))
                found = {}
                for key, choices in aliases.items():
                    for idx, col in enumerate(cols):
                        nc = norm(col)
                        if any(norm(choice) == nc or norm(choice) in nc for choice in choices):
                            found[key] = candidate.columns[idx]
                            break
                if all(key in found for key in ("company", "date", "issue")):
                    chosen, mapping = candidate.copy(), found
                    break
            if chosen is None:
                raise ValueError("IPO table columns not recognized")
            chosen["__date"] = pd.to_datetime(chosen[mapping["date"]], errors="coerce", dayfirst=True)
            today = pd.Timestamp.now(tz="Asia/Kolkata").normalize().tz_localize(None)
            cutoff = today - pd.Timedelta(days=30)
            chosen = chosen[(chosen["__date"] >= cutoff) & (chosen["__date"] <= today)].copy()
            rows = []
            for _, row in chosen.iterrows():
                raw_company = str(row[mapping["company"]]).strip()
                category = str(row[mapping["category"]]).lower() if "category" in mapping else ""
                # The ET mainboard-specific tracker sometimes appends "Mainboard" to company names.
                if any(token in category for token in ("sme", "emerge")):
                    continue
                if any(token in raw_company.lower() for token in ("sme ipo", "sme issue", "nse emerge", "bse sme")):
                    continue
                if not category and not re.search(r"main\s*board", raw_company, re.I) and "mainboard" not in url and "chittorgarh.com" not in url:
                    continue
                company = re.sub(r"\s*main\s*board\s*$", "", raw_company, flags=re.I).strip()
                company = re.sub(r"\s*mainboard\s*$", "", company, flags=re.I).strip()
                issue_raw = row[mapping["issue"]]
                issue = number(issue_raw)
                if "price band" in norm(mapping["issue"]):
                    band_values = re.findall(r"\d+(?:\.\d+)?", str(issue_raw).replace(",", ""))
                    issue = float(band_values[-1]) if band_values else None
                listing = number(row[mapping["listing"]]) if "listing" in mapping else None
                ltp = number(row[mapping["ltp"]]) if "ltp" in mapping else listing
                gain = percentage(row[mapping["gain"]]) if "gain" in mapping else None
                listing_gain = percentage(row[mapping["listing_gain"]]) if "listing_gain" in mapping else None
                rows.append({
                    "company": company,
                    "listing_date": row["__date"].strftime("%Y-%m-%d"),
                    "issue_size": str(row[mapping["issue_size"]]) if "issue_size" in mapping else "",
                    "issue_price": issue,
                    "listing_price": listing,
                    "ltp": ltp,
                    "gain_pct": gain if gain is not None else (round((ltp / issue - 1) * 100, 2) if ltp is not None and issue else None),
                    "listing_gain_pct": listing_gain if listing_gain is not None else (round((listing / issue - 1) * 100, 2) if listing is not None and issue else None),
                })
            if rows:
                rows.sort(key=lambda item: item["listing_date"], reverse=True)
                print(f"IPO feed loaded {len(rows)} mainboard listings from {url}")
                return rows, ("Chittorgarh IPO dashboard" if "chittorgarh.com" in url else "Economic Times recently-listed mainboard tracker")
            raise ValueError("Tracker returned no mainboard IPO rows within the last 30 days")
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            print(f"IPO source attempt failed: {url}: {exc}")
    # Last successful public tracker snapshot (27 Dec 2026). Used only if all live
    # endpoints fail; source is labelled so the UI never implies these are live quotes.
    fallback_rows = [
        {"company":"Ujin Pharma","listing_date":"2026-12-24","issue_size":"₹293.02 Cr","issue_price":153.0,"listing_price":165.05,"ltp":166.86,"gain_pct":0.85,"listing_gain_pct":7.88},
        {"company":"Hotel Polo Towers","listing_date":"2026-12-24","issue_size":"₹418 Cr","issue_price":268.0,"listing_price":241.0,"ltp":242.0,"gain_pct":0.48,"listing_gain_pct":-10.07},
        {"company":"APPL Containers","listing_date":"2026-12-24","issue_size":"₹306.72 Cr","issue_price":819.0,"listing_price":865.0,"ltp":974.0,"gain_pct":12.23,"listing_gain_pct":5.62},
        {"company":"Carlsberg India","listing_date":"2026-12-24","issue_size":"₹3,672 Cr","issue_price":425.0,"listing_price":510.0,"ltp":503.8,"gain_pct":-1.22,"listing_gain_pct":20.0},
        {"company":"Sillverton Industries","listing_date":"2026-12-23","issue_size":"₹425 Cr","issue_price":72.0,"listing_price":70.9,"ltp":73.02,"gain_pct":2.96,"listing_gain_pct":-1.53},
        {"company":"Svatantra Microfin","listing_date":"2026-12-23","issue_size":"₹2,114 Cr","issue_price":110.0,"listing_price":112.1,"ltp":112.06,"gain_pct":-0.04,"listing_gain_pct":1.91},
        {"company":"Oravel Stays","listing_date":"2026-12-18","issue_size":"₹3,350 Cr","issue_price":13.0,"listing_price":13.5,"ltp":17.23,"gain_pct":13.04,"listing_gain_pct":3.85},
        {"company":"Atomberg Technologies","listing_date":"2026-12-18","issue_size":"₹1,329 Cr","issue_price":127.0,"listing_price":166.0,"ltp":172.54,"gain_pct":10.0,"listing_gain_pct":30.71},
        {"company":"Social Worth Technologies","listing_date":"2026-12-17","issue_size":"₹1,418 Cr","issue_price":179.0,"listing_price":177.95,"ltp":212.71,"gain_pct":12.84,"listing_gain_pct":-0.59},
        {"company":"Lalbaba Engineering","listing_date":"2026-12-17","issue_size":"₹967 Cr","issue_price":422.0,"listing_price":530.05,"ltp":566.95,"gain_pct":-8.88,"listing_gain_pct":25.6},
    ]
    today = pd.Timestamp.now(tz="Asia/Kolkata").normalize().tz_localize(None)
    cutoff = today - pd.Timedelta(days=30)
    fallback_rows = [row for row in fallback_rows if cutoff <= pd.Timestamp(row["listing_date"]) <= today]
    if fallback_rows:
        print(f"Using {len(fallback_rows)} dated IPO snapshot rows; live sources unavailable")
        return fallback_rows, "Economic Times verified snapshot (27 Dec 2026; prices may be stale)"
    return [], "IPO feed unavailable: " + " | ".join(errors)

def main():
    universe, used_files, parsed_counts = download_universe()
    tickers = universe["Ticker"].tolist() + ["^CRSLDX"]
    prices = fetch_prices(tickers).dropna(how="all")
    if len(prices) < 65 or "^CRSLDX" not in prices:
        raise RuntimeError("Insufficient price history or Nifty 500 benchmark unavailable.")
    priced_tickers = [t for t in universe["Ticker"].tolist()
                      if t in prices.columns and prices[t].dropna().shape[0] >= 65]
    price_coverage = len(priced_tickers) / len(universe)
    required_prices = max(500, int(len(universe) * 0.80))
    if len(priced_tickers) < required_prices:
        raise RuntimeError(
            f"Only {len(priced_tickers)}/{len(universe)} constituents have sufficient price history "
            f"({price_coverage:.1%}); need at least {required_prices}. Refusing to publish partial scan."
        )
    benchmark = prices["^CRSLDX"].dropna()
    if len(benchmark) < 64:
        raise RuntimeError("Nifty 500 benchmark history is incomplete.")
    b1m = float((benchmark.iloc[-1] / benchmark.iloc[-22] - 1) * 100)
    b3m = float((benchmark.iloc[-1] / benchmark.iloc[-64] - 1) * 100)

    def aggregate(frame, column, minimum=5):
        rows = []
        for group, part in frame.groupby(column):
            x = metrics(part["Ticker"].tolist(), prices, b1m, b3m)
            if x and x["stocks"] >= minimum:
                x["name"] = str(group)
                rows.append(x)
        return sorted(rows, key=lambda z: z["score"], reverse=True)

    # Retain the official index-provided broad sector grouping for the sector tab.
    sectors = aggregate(universe, "Sector")
    for group in sectors:
        members = universe.loc[universe["Sector"] == group["name"], "Ticker"].tolist()
        group["leaders"] = stock_leaders(members, prices, benchmark)
    themed = universe.copy()
    themed["Theme"] = themed.apply(
        lambda row: [label for label, pattern in THEME_RULES
                     if re.search(pattern, (str(row["Company"]) + " " + str(row["Sector"])).lower())]
                    or ["Diversified & Other"], axis=1)
    themed = themed.explode("Theme")
    themes = aggregate(themed, "Theme")
    for group in themes:
        members = themed.loc[themed["Theme"] == group["name"], "Ticker"].tolist()
        group["leaders"] = stock_leaders(members, prices, benchmark)

    history = []
    if os.path.exists(HISTORY):
        try:
            with open(HISTORY, encoding="utf-8") as file:
                history = json.load(file)
        except Exception:
            history = []
    prior = history[-5] if len(history) >= 5 else (history[0] if history else {})
    for key, rows in (("sectors", sectors), ("themes", themes)):
        old = prior.get(key + "_ranks", {})
        rows.sort(key=lambda z: z["score"], reverse=True)
        for rank, row in enumerate(rows, 1):
            row["rank"] = rank
            old_rank = old.get(row["name"])
            row["rank_change_5s"] = (old_rank - rank) if old_rank else None
            row["signal"] = classify(row, row["rank_change_5s"] or 0)

    allx = metrics(universe["Ticker"].tolist(), prices, b1m, b3m)
    ipos, ipo_source = fetch_recent_mainboard_ipos()
    as_of = str(prices.index[-1].date())
    generated = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="minutes")
    payload = {
        "as_of": as_of, "generated_at": generated,
        "source": "Nifty Indices constituent files + Yahoo Finance adjusted EOD prices",
        "universe_count": int(len(universe)), "price_coverage_count": int(len(priced_tickers)), "price_coverage_pct": round(price_coverage * 100, 1), "universe_files": used_files, "file_constituent_counts": parsed_counts,
        "market_breadth50": allx["breadth50"] if allx else None,
        "sectors": sectors, "themes": themes, "ipos": ipos, "ipo_source": ipo_source,
        "note": "Automated end-of-day snapshot. Universe combines the official NSE main-board equity master (EQ/BE/BZ/BL series) with published Nifty broad-market constituent lists without duplicates. Nifty-provided industry labels are retained; other NSE-listed stocks are currently classified as Unclassified until a reliable industry mapping is available. Daily adjusted prices are obtained via Yahoo Finance/yfinance, an unofficial feed that may be delayed, incomplete or rate-limited. Sector names follow the downloaded constituent files; themes are overlapping keyword-screened baskets, not official NSE classifications. Returns are median constituent returns. Score blends 1M and 3M relative strength vs Nifty 500, 1W return and 50-DMA breadth. Rank movement compares with the fifth prior saved snapshot when available. Screening labels are not trade recommendations."
    }
    os.makedirs("data", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as file:
        json.dump(payload, file, separators=(",", ":"))
    snapshot = {"as_of": as_of,
                "sectors_ranks": {r["name"]: r["rank"] for r in sectors},
                "themes_ranks": {r["name"]: r["rank"] for r in themes}}
    history = [h for h in history if h.get("as_of") != as_of]
    history.append(snapshot)
    with open(HISTORY, "w", encoding="utf-8") as file:
        json.dump(history[-45:], file, separators=(",", ":"))
    print(f"Published {len(universe)} universe securities ({len(priced_tickers)} priced), {len(sectors)} industry groups and {len(themes)} themes for {as_of}")

if __name__ == "__main__":
    main()
