# Deploy research: legal market data for a public site

Researched 2026-12-13/14. Not legal advice. "unverified" = only secondary sources or snippet-level evidence. Vendor prices change; confirm before paying.

**Headline:** the data we use today (Yahoo via yfinance, Finnhub free key) is licensed for personal use. Showing it on a public website is not allowed. SEC EDGAR is fine. Nearly every vendor's free or individual tier also bans public display, so legal price/quote display costs roughly **$150-$350/month at the low end**. Nobody found sells real-time-quality US prices with display rights for under about $150/month.

## 1. Summary table

| Provider | Our use | Public-site verdict | Action |
|---|---|---|---|
| SEC EDGAR (submissions, companyfacts, tickers) | Fundamentals, filings | **OK with conditions.** Public US-government data; must send declared User-Agent, max 10 req/s | Keep. Set real `SEC_USER_AGENT`; throttle |
| Yahoo Finance / yfinance | Daily + intraday prices, descriptions, price targets, EPS history, holders, estimates, FX/indices (markets.py) | **Personal use only.** Unlicensed scraping; yfinance README says personal use; Yahoo API terms bar deriving income and need written permission | **Remove before public launch** (or replace) |
| Finnhub free key | Quotes, news + images, profile/logo, earnings calendar, analyst rec trends | **Personal use only** (pricing page: "License: Personal Use"; ToS: personal plans "can't be used by any business" without written approval). Free = 60 calls/min | Replace, or get written approval/paid licence (unverified price; snippet showed All-In-One $2,500/mo) |
| Stooq CSV (prices.py option) | EOD fallback | **Unclear.** No terms found; fetch returned nothing | Do not use publicly until terms confirmed |
| EODHD (prices.py option) | EOD fallback | **Personal plans only**; displaying data to others = commercial; commercial plan from ~$399-499/mo (snapshots conflict) | Not for public site unless on commercial plan |
| Wikipedia (indexes.py constituents) | S&P 500 / Nasdaq-100 / Dow lists | **OK with conditions** (CC BY-SA attribution). Not checked in detail; unverified | Attribute or switch to own list |
| Logo source (Finnhub logo URLs) | Logos | Personal-use with Finnhub; logos are also trademarks | Replace with Logo.dev (free tier allows commercial with link) |

## 2. Per-provider detail

**SEC EDGAR.** Page says "Current max request rate: 10 requests/second" and requires a User-Agent with company name and contact email. Automated crawling beyond fair access is managed/blocked. The page states no redistribution limits; EDGAR data is free to download. Verdict: OK with conditions. [SEC](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)

**Yahoo.** API terms (legal.yahoo.com, apiforydn): may not "derive income from the use or provision of the Yahoo APIs" without written permission; rate limits at Yahoo's "sole discretion". Yahoo help page: do not redistribute information displayed on Yahoo Finance (via search snippet, unverified wording). yfinance README: Yahoo API "intended for personal use only"; Apache licence covers code, not data. Free site with ads/paid tier is worse. Verdict: personal use only. [Yahoo API terms](https://legal.yahoo.com/us/en/yahoo/terms/product-atos/apiforydn/index.html), [yfinance README](https://raw.githubusercontent.com/ranaroussi/yfinance/main/README.md)

**Finnhub.** ToS: personal plans "strictly for personal use unless explicitly stated otherwise"; no redistribution or sharing access without written approval, derived output covered; 30 calls/s cap on top of plan limits. Pricing page free plan: $0, 60 calls/min, licence "Personal Use". Price-target and ownership endpoints are paid (code comment: 403 on free key). Verdict: personal use only. [ToS](https://finnhub.io/terms-of-service), [Pricing](https://finnhub.io/pricing) (via search snippet)

**Rate limits relevant to a public site:** the real issue is that per-user page views must hit our cache, never the vendor (the code already caches in `company_info`). Free tiers: Finnhub 60/min; Twelve Data Basic 8/min, 800/day; Tiingo free 50/hour, 1,000/day; Alpha Vantage 25/day; EODHD free 20/day; Marketaux free 100/day.

## 3. Exchange and market-data rules

- **Real-time (Nasdaq, NYSE, Cboe).** Public display of real-time data requires the exchange's data agreements, normally via a licensed vendor that reports your usage. Fees are per-user for professionals and cheap per-user for non-professionals; a public site cannot easily verify user status, so it usually needs an enterprise/display licence. Example: Nasdaq Basic factsheet lists $26 professional / $1 non-professional per user and a $100,000 enterprise licence (units unverified). [Nasdaq Basic](https://www.nasdaq.com/solutions/data/equities/nasdaq-basic/factsheet)
- **15-min delayed equities.** Widely treated as free or low-fee to display, but I could not confirm the current Nasdaq/NYSE delayed-data clause (the policy PDF would not parse). A 2025 SEC filing notes firms use delayed data to avoid real-time fees. Treat as "usually free, via a vendor that holds the licence": unverified. [Nasdaq data policies PDF](https://www.nasdaqtrader.com/content/AdministrationSupport/Policy/USEquitiesandOptionsDataPolicies.pdf) (read manually)
- **EOD.** Exchanges generally do not charge for end-of-day data, but vendors' licences still forbid redistribution on personal plans. EOD is a licence problem with the vendor, not the exchange. Unverified for each exchange.
- **Cboe.** No primary source found on free delayed display. Intrinio sells delayed Cboe One with "no display or per-user fees" (vendor claim, unverified).
- **CME futures.** CME's website terms: last-trade snapshots may be published only more than 10 minutes after transmission. Fee lists: Dec 2026 delayed licensee-group fee $16,728, delayed display device $0.40, delayed datafeed $222; Jan 2025 list had "Public Website (Delayed Only)" $471.40 per website (not found in 2026 snippets, so current status unverified). [Dec 2026 fee list](https://www.cmegroup.com/market-data/files/december-2026-market-data-fee-list.pdf). **Futures on a public site cost real money or need a vendor with a CME display licence.**
- **OPRA options.** Sources conflict: Marketdata.app says a $1,500/month redistributor fee applies even to delayed data; Theta Data says no OPRA fees for data older than 15 minutes but vendor registration may be needed; Intrinio says OPRA charges an extra display fee and needs approval first. Databento lists commercial OPRA at $2,000/firm plus distribution and per-user fees. **Options chains on a public site are the most expensive item; defer.** [OPRA FAQ](https://opraplan.com/faqs), [ThetaData](https://thetadata.net/articles/2026-05-29-opra-fee-guide-for-options-market-data)
- **23/5 and overnight (late 2026).** Nasdaq announced 23/5 starting Sun 2026-12-06: night session about 9 PM-4 AM ET, day session 4 AM-8 PM ET, one-hour break 8-9 PM; launch was conditioned on SIP readiness. Nasdaq Trader data news (2026-8) covers TotalView and Nasdaq Basic during the night window. I found no source confirming it actually went live: **unverified**. Other US exchanges targeted the same date (secondary news). Before this, 24/5 trading ran on ATSs, notably Blue Ocean (BOATS). Alpaca resells BOATS and a derived "overnight" feed (8 PM-4 AM ET, historical overnight 15-min delayed); display rights not documented. [Nasdaq FAQ](https://nasdaq.com/docs/nasdaq-global-trading-hours-faqs-for-issuers), [Alpaca 24/5](https://docs.alpaca.markets/docs/245-trading)

## 4. Alternatives by category (public display allowed?)

Key finding: individual/personal tiers at Alpaca, Massive (ex-Polygon), Twelve Data, EODHD, Tiingo, FMP and Alpha Vantage all exclude display to the public. Business tiers are priced for businesses.

| Vendor | Free tier | Free allows public display? | Cheapest plan that does (licence) |
|---|---|---|---|
| **Intrinio** | none | No ("Individual: no redistribution or display") | **Startup $333/mo (quarterly billing; page says 6 mo at $333, 6 at $666, then $999 - verify): "Commercial Use and Display Rights", no exchange fees for EquitiesEdge (real-time Cboe), delayed Cboe One, options edge.** Whether "display" covers a public website is not defined: ask. [pricing](https://intrinio.com/pricing) |
| **Twelve Data** | Basic 8/min, 800/day | **No** ("not licensed for commercial use") | **Venture $149/mo** (annual $124): real-time US stocks, pre/post-market, forex, commodities, fundamentals, ETFs. Add-on "US Equities external distribution" from $2,400/yr (about $200/mo). Futures/options not listed. [business](https://twelvedata.com/pricing-business) |
| **Massive (Polygon)** | free tier not shown | No (individual use only) | Stocks Business $2,499/mo; Full Market Delayed add-on $499/mo; exchange fees extra. Too expensive. [business](https://massive.com/business) |
| **Alpaca** | Basic: IEX only, 30 ws symbols, 200 calls/min; options indicative | **Unclear/unverified.** Public FAQ silent; secondary notes say redistribution needs consent | Algo Trader Plus $99/mo (SIP, OPRA) is a trading-API plan, not a display licence. Read the Market Data MSA ([PDF](https://files.alpaca.markets/disclosures/library/Alpaca+-+Market+Data+-+Master+Services+Agreement.pdf), not read) and ask sales. |
| **Tiingo** | 50/h, 1,000/day, 500 symbols | No ("internal use only") | Commercial $50/mo is still "internal commercial use"; redistribution via sales. [pricing](https://www.tiingo.com/about/pricing) |
| **EODHD** | 20 calls/day, 1y EOD, 15-min delayed live | No | Commercial from ~$399-499/mo (snapshots conflict); display licence via sales. Options add-on $29.99/mo (personal). |
| **FMP** | yes (limited) | **No**: FMP says free public website needs a "Data Display and Licensing Agreement" even with no revenue | Enterprise/display, price not published (third-party listings $14-$139 are for personal plans). [FMP article](https://site.financialmodelingprep.com/insights/platform/can-you-use-fmp-data-in-a-public-app-website-or-client-dashboard) (blocked 403; from search summary) |
| **Alpha Vantage** | 25 req/day | Realtime/delayed US data "for personal use" | $49.99-$249.99/mo personal; commercial not addressed. [premium](https://www.alphavantage.co/premium/) |
| **Databento** | credits for new users | No for third-party data ("not engage in any Redistribution") | Equities Basic dataset free to license for distribution/display (unverified detail); CME/OPRA/Nasdaq Basic commercial = per-firm + per-user + distribution fees. |
| **Marketaux** (news) | 100 req/day, 3 articles/req | Unknown (terms not read) | Basic $29/mo; image rights unverified. |
| **Alpaca News** (Benzinga) | with data plan | Docs say images can be shown in widgets; rights unverified | n/a |
| **Not checked** | Marketstack, Nasdaq Data Link, Brandfetch, Cboe direct | | |

Free sources that do allow public use:

| Need | Source | Terms |
|---|---|---|
| Fundamentals, filings, earnings dates (8-K Item 2.02), reported EPS (XBRL) | SEC EDGAR | Free; 10 req/s; User-Agent |
| Macro (rates, CPI, yields) | FRED API | Allowed; must show "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis"; third-party copyrighted series need owner permission; privacy policy if you collect user data. [FRED terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html) |
| FX majors (daily) | ECB euro reference rates | Published about 16:00 CET, "for information purposes only"; reuse terms on a separate copyright page not read: unverified. EUR base only; daily, not intraday. [ECB](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) |
| News headlines (no images, no full text) | GDELT | "unlimited and unrestricted use ... commercial" with citation and link to GDELT. Publisher images/text remain publisher copyright. [GDELT](https://www.gdeltproject.org/about.html) |
| Logos | Logo.dev | Free: 500k CDN requests/mo, commercial use OK with "Logos provided by Logo.dev" link; paid Startup $50/mo removes attribution. [pricing](https://www.logo.dev/pricing) |
| Company profile text | SEC filings (business description) / own writing | Public domain; Yahoo descriptions not licensed |
| Analyst price targets | **No free licensed source found.** Finnhub's are paid; Yahoo's unlicensed | Drop the feature at launch, or buy from a vendor with display rights (FMP Enterprise, Intrinio: unverified) |
| Earnings estimates | Same as above | Drop; keep reported actual EPS from XBRL |
| Metals/commodities, index futures, options | none free with display rights | CME/OPRA fees above; Twelve Data Venture lists commodities (not futures) |

## 5. Recommended stacks

**(a) Cheapest legal coverage of what we show today**

| Layer | Pick | Cost/mo |
|---|---|---|
| Fundamentals, filings, earnings dates, EPS | SEC EDGAR | $0 |
| Logos | Logo.dev free + footer credit | $0 |
| News | GDELT headlines (no images) or a licensed news plan later | $0 |
| FX/macro | ECB + FRED (with notices) | $0 |
| Prices, quotes, intraday, indices, ETFs, heatmap | Twelve Data Venture ($149; $124 annual) **plus** ask them to confirm website display and whether the $2,400/yr US-equities external-distribution add-on applies (about $200) | **$149-$350** |
| Alternative price source | Intrinio Startup (display rights, no exchange fees, Cboe real-time) | $333 first 6 months, then rises (verify) |
| Analyst targets, estimates | Remove | $0 |
| **Total** | | **about $150-$350/mo** |

Zero-dollar fallback: launch as a fundamentals-and-filings site (EDGAR only), with prices removed or delayed-and-cached only after confirming a vendor licence. Do not ship yfinance or the Finnhub free key publicly.

**(b) Plus planned extended-hours, FX, metals/commodities, futures, options**

- Extended hours: Twelve Data Venture includes pre/post-market (overnight/23-5 coverage not confirmed). Overnight via Alpaca BOATS/overnight feed: display rights unverified.
- FX majors: Twelve Data Venture (real-time forex included) or ECB daily for $0.
- Metals/commodities: Twelve Data Venture "commodities" market data.
- Index futures: CME rules apply; vendor must hold CME display licence, or show a 10-minute-delayed snapshot after buying CME delayed website licence (current price unverified; 2025 list $471.40/website). Defer.
- Options: OPRA fees $1,500-$2,000/mo class plus vendor. **Defer.**
- **Estimated total with FX, commodities, extended hours: $150-$350/mo. Adding futures + options: likely $1,000-$2,500+/mo (Massive Stocks Business alone is $2,499; Intrinio Enterprise from $1,250).** Cost estimates for futures/options are rough.

## 6. Go-public checklist

1. **Not investment advice / data disclaimer** on every price page: educational information only, not a licensed advisor, data may be delayed or inaccurate, no solicitation, paper trading is simulated.
2. **Delay labelling:** state "15-minute delayed" and the source for any quote. Required by most licences.
3. **Attribution** per source: FRED notice (above); Logo.dev link; GDELT citation; SEC as source; vendor name as their licence demands; Wikipedia CC BY-SA if lists are kept.
4. **Privacy policy** (we store emails and credentials): what is collected (email, password hash, Google ID if used, paper-trade data, logs), purpose, retention, processors (host, Cloudflare, Google sign-in), user rights. GDPR (EU/UK visitors): lawful basis, access/erase/export, breach notice, a contact address. CCPA/CPRA applies only above thresholds (revenue about $25M+, or 100,000+ consumers, or 50%+ revenue from selling data), but California-style "do not sell" language is cheap and good practice. FRED terms also require a privacy policy if you collect user data. Thresholds and details from general knowledge, unverified here.
5. **Terms of service:** acceptable use, no warranty, account termination, no reliance on data, limits of liability, governing law.
6. **Cookies:** essential cookies only (session, CSRF, Google sign-in state) need no consent banner under GDPR/ePrivacy; add one if analytics, ads or third-party embeds are added. Ads later = consent banner plus vendor display licences become commercial.
7. **SEC fair access:** real User-Agent with name and contact email in `SEC_USER_AGENT`, at most 10 req/s (aim lower), cache aggressively, never call EDGAR per page view.
8. **Cloudflare/home server:** rate-limit anonymous API routes so visitors can't drive vendor quota; keep vendor keys server-side; don't expose bulk vendor data via public JSON endpoints (redistribution).
9. **Before ads or a paid tier:** re-confirm every licence in writing; "commercial/display" licences are separate from "free site".
10. **Written confirmation:** email the chosen vendor ("public website, free access, later ads, N users") and keep the reply.

## 7. Biggest risks

1. Shipping yfinance/Finnhub free data publicly: terms violation, takedown or ban, and possible legal notice.
2. Vendor "display" licences may not cover anonymous public web access without per-user reporting; get written scope.
3. Futures and options are exchange-fee driven, far outside a free-site budget.
4. 23/5 status and delayed-display rules are unverified; the market-data landscape shifted this month.

## 8. Sources (accessed 2026-12-13/14)

- SEC EDGAR access: https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data
- Yahoo API terms: https://legal.yahoo.com/us/en/yahoo/terms/product-atos/apiforydn/index.html
- yfinance README: https://raw.githubusercontent.com/ranaroussi/yfinance/main/README.md
- Finnhub ToS: https://finnhub.io/terms-of-service ; pricing https://finnhub.io/pricing (search snippet only)
- Twelve Data: https://twelvedata.com/pricing , https://twelvedata.com/pricing-business
- Massive: https://massive.com/pricing , https://massive.com/business
- Alpaca: https://docs.alpaca.markets/docs/about-market-data-api , https://alpaca.markets/disclosures/market-data , https://docs.alpaca.markets/docs/245-trading
- Intrinio: https://intrinio.com/pricing
- Tiingo: https://www.tiingo.com/about/pricing
- EODHD: https://eodhd.com/pricing , https://eodhd.com/financial-apis/commercial-vs-personal-license-use
- Alpha Vantage: https://www.alphavantage.co/premium/
- FMP: https://site.financialmodelingprep.com/insights/platform/can-you-use-fmp-data-in-a-public-app-website-or-client-dashboard
- Databento: https://databento.com/legal/user-agreement , https://databento.com/docs/portal/live-data (search summaries)
- Logo.dev: https://www.logo.dev/pricing
- FRED: https://fred.stlouisfed.org/docs/api/terms_of_use.html
- ECB: https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html
- GDELT: https://www.gdeltproject.org/about.html
- CME fees: https://www.cmegroup.com/market-data/files/december-2026-market-data-fee-list.pdf
- OPRA: https://opraplan.com/faqs ; https://thetadata.net/articles/2026-05-29-opra-fee-guide-for-options-market-data
- Nasdaq Basic: https://www.nasdaq.com/solutions/data/equities/nasdaq-basic/factsheet
- Nasdaq 23/5: https://nasdaq.com/docs/nasdaq-global-trading-hours-faqs-for-issuers ; https://www.nasdaqtrader.com/TraderNews.aspx?id=dn2026-8
- Marketaux: https://marketaux.com/pricing (search snippet)
- Pages that failed or were unreadable: Nasdaq 23-5 page (timeout), NYSE market-data page (no fee text), Stooq (empty), Databento pricing (no content), FMP pricing (403), Nasdaq data-policy PDF (unparsed).
